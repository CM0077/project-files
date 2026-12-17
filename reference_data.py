"""Official NSE cash-market end-of-day research input, independent of either scanner.

Regular EQ series includes ETFs, not only common-stock shares. Pass a known
point-in-time equity roster to summarize() if that distinction matters.
Never feed the session's final bhavcopy into a decision during that session.
"""
import csv
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
import io
import math
import re
from statistics import median
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ORIGIN = "https://archives.nseindia.com/content/cm/"
REQUIRED = {"TradDt", "BizDt", "Sgmt", "Src", "FinInstrmTp", "TckrSymb", "ISIN",
            "SctySrs", "ClsPric", "PrvsClsgPric", "TtlTradgVol", "TtlTrfVal"}
MAX_ZIP_BYTES = 2 * 1024 * 1024
MAX_CSV_BYTES = 12 * 1024 * 1024
MIN_EQ_RECORDS = 500


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _stem(day):
    return f"BhavCopy_NSE_CM_0_0_0_{day:%Y%m%d}_F_0000.csv"


def _fetch(url):
    req = Request(url, headers={"Accept": "application/zip, application/octet-stream"})
    with build_opener(_NoRedirect).open(req, timeout=12) as response:
        return response.read(MAX_ZIP_BYTES + 1)


def _parse(payload, day):
    if not isinstance(payload, bytes) or len(payload) > MAX_ZIP_BYTES:
        raise ValueError("Invalid ZIP size")
    expected = _stem(day)
    wanted_day = day.isoformat()
    rows, symbols, invalid = {}, set(), 0
    with ZipFile(io.BytesIO(payload)) as archive:
        members = archive.infolist()
        if (len(members) != 1 or members[0].filename != expected or members[0].is_dir()
                or members[0].file_size > MAX_CSV_BYTES):
            raise ValueError("Unexpected or oversized NSE archive member")
        with archive.open(members[0]) as entry:
            cr = csv.DictReader(io.TextIOWrapper(entry, encoding="utf-8-sig", newline=""))
            columns = cr.fieldnames or []
            if not REQUIRED <= set(columns) or len(columns) != len(set(columns)):
                raise ValueError("Unexpected NSE bhavcopy format")
            for row in cr:
                if (row["TradDt"] != wanted_day or row["BizDt"] != wanted_day
                        or row["Sgmt"] != "CM" or row["Src"] != "NSE"):
                    raise ValueError("Incorrect session or source in NSE archive")
                if row["SctySrs"] != "EQ" or row["FinInstrmTp"] != "STK":
                    continue
                symbol = (row["TckrSymb"] or "").strip().upper()
                if not symbol or symbol in symbols:
                    raise ValueError("Missing or duplicate EQ ticker in NSE archive")
                symbols.add(symbol)
                try:
                    close = Decimal(row["ClsPric"])
                    prev = Decimal(row["PrvsClsgPric"])
                    turnover = Decimal(row["TtlTrfVal"])
                    volume = int(row["TtlTradgVol"])
                    isin = (row["ISIN"] or "").strip().upper()
                    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin):
                        raise ValueError("Invalid exchange ISIN")
                    if (not all(x.is_finite() for x in (close, prev, turnover)) or
                            not (close > 0 and prev > 0 and turnover > 0 and volume > 0)):
                        raise ValueError("Invalid benchmark row")
                    pct = float((close - prev) / prev * 100)
                    traded = float(turnover)
                    if not (math.isfinite(pct) and math.isfinite(traded)):
                        raise ValueError("Non-finite reported values")
                    rows[symbol] = {"pct": pct, "turnover_inr": traded, "volume": volume, "isin": isin}
                except (ArithmeticError, OverflowError, TypeError, ValueError, InvalidOperation):
                    invalid += 1
    if len(rows) < MIN_EQ_RECORDS or invalid > len(symbols) * 0.05:
        raise ValueError("Insufficient reliable NSE EQ coverage")
    return rows


def load_session(day: date, *, now=None, fetch=None):
    """Return an official EQ snapshot, or None for unavailable/untrusted data.

    available_at is a conservative next-day IST cutoff, not a vendor timestamp.
    as-of joins should require available_at <= the decision timestamp and should
    still distinguish a reconstructed historical snapshot from a frozen vintage.
    """
    if type(day) is not date:
        raise TypeError("Use a calendar date")
    current = datetime.now(timezone.utc) if now is None else now
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("Use a timezone-aware as-of timestamp")
    if day >= current.astimezone(IST).date():
        return None
    available = datetime.combine(day + timedelta(days=1), time.min, tzinfo=IST)
    url = ORIGIN + _stem(day) + ".zip"
    try:
        stocks = _parse((fetch or _fetch)(url), day)
    except (BadZipFile, HTTPError, URLError, OSError, ValueError, RuntimeError, csv.Error, EOFError, ZlibError):
        return None
    return {"day": day.isoformat(), "stocks": stocks, "source": url,
            "available_at": available, "availability_basis": "next_ist_midnight_conservative"}


def summarize(session, symbols=None, *, top=5, corporate_equities_only=False):
    """End-of-day benchmark only: breadth, pct leaders, and turnover leaders."""
    if type(top) is not int or not 1 <= top <= 50:
        raise ValueError("top must be from 1 to 50")
    wanted = None if symbols is None else {s.strip().upper() for s in symbols}
    eligible = {s: x for s, x in session["stocks"].items()
                if not corporate_equities_only or x["isin"].startswith("INE")}
    rows = [(s, x) for s, x in eligible.items() if wanted is None or s in wanted]
    adv = [(s, x) for s, x in rows if x["pct"] > 0]
    dec = [(s, x) for s, x in rows if x["pct"] < 0]
    return {
        "day": session["day"], "scope": ("NSE regular EQ series" if wanted is None else "Requested NSE EQ roster")
        + ("; corporate-ISIN proxy" if corporate_equities_only else ""),
        "count": len(rows), "missing": [] if wanted is None else sorted(wanted - eligible.keys()),
        "advances": len(adv), "declines": len(dec), "unchanged": len(rows) - len(adv) - len(dec),
        "median_pct": median(x["pct"] for _, x in rows) if rows else None,
        "gainers": sorted(adv, key=lambda sx: (-sx[1]["pct"], sx[0]))[:top],
        "losers": sorted(dec, key=lambda sx: (sx[1]["pct"], sx[0]))[:top],
        "most_active": sorted(rows, key=lambda sx: (-sx[1]["turnover_inr"], sx[0]))[:top],
    }


BENCHMARKS = frozenset({"Nifty 50","Nifty 500","Nifty Bank","Nifty IT","Nifty Auto","Nifty Pharma",
                        "Nifty FMCG","Nifty Metal","Nifty Realty","Nifty Energy","Nifty Financial Services"})
def load_indexes(day, *, now=None, fetch=None):
    """Official Nifty benchmark/sector moves. Never use this session's EOD early."""
    current = datetime.now(timezone.utc) if now is None else now
    if type(day) is not date or current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("Use a dated NSE session and timezone-aware as-of time.")
    available=datetime.combine(day+timedelta(days=1),time.min,IST)
    if current<available: return {}
    url=f"https://archives.nseindia.com/content/indices/ind_close_all_{day:%d%m%Y}.csv"
    try:
        data=(fetch or _fetch)(url)
        if len(data)>128_000: return {}
        reader=csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
        if not {"Index Name","Index Date","Change(%)"}<=set(reader.fieldnames or []): return {}
        result={}
        for row in reader:
            name=(row.get("Index Name") or "").strip()
            if name not in BENCHMARKS: continue
            if name in result or row["Index Date"]!=day.strftime("%d-%m-%Y"): return {}
            value=float(row["Change(%)"])
            if not math.isfinite(value) or abs(value)>35: return {}
            result[name]=value
        return result if "Nifty 50" in result else {}
    except (OSError,ValueError,KeyError,TypeError):
        return {}
