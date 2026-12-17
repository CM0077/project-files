import csv
import json
import math
import re
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo
ROOT = Path(__file__).resolve().parent
IST = ZoneInfo("Asia/Kolkata")
INTRADAY_HIT_THRESHOLD_PCT = 2


def read_json(path, default):
    try:
        result = json.loads(path.read_text(encoding="utf-8"), parse_constant=lambda _: None)
        return result if isinstance(result, type(default)) else default
    except (OSError, ValueError):
        return default


def signal_rows(path):
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("time_ist") and r.get("symbol") and r.get("side")]
    return sorted(rows, key=lambda r: r["time_ist"], reverse=True)


def intraday_entry_hit_rate(reports, buys, now):
    """Count BUY signals that rose strictly more than 2% after entry."""
    seed = read_json(reports / "entry_hit_baseline.json", {}).get("sessions", {})
    sessions = {day: rows for day, rows in seed.items() if isinstance(rows, list)} if isinstance(seed, dict) else {}
    for path in reports.glob("outcomes_*.json"):
        session = path.stem.removeprefix("outcomes_")
        sessions[session] = read_json(path, [])
    logged = {}
    for row in sorted(buys, key=lambda item: item["time_ist"]):
        if row["side"] != "BUY":
            continue
        stamp = row["time_ist"]
        logged.setdefault(stamp[:10], {}).setdefault(row["symbol"].strip().upper(), row)

    def paise_price(value):
        try:
            x = float(value)
        except (ValueError, TypeError, OverflowError):
            return None
        paise = x * 100
        return round(paise) if math.isfinite(paise) and paise >= 1 else None

    def signal_time(value):
        try:
            return time.fromisoformat(str(value)[:8])
        except ValueError:
            return None

    def rate(hits, measured):
        return 100 * hits / measured if measured else None

    hits = measured = unmeasured = session_count = 0
    latest = None
    for day, outcomes in sorted(sessions.items()):
        try:
            session = date.fromisoformat(day)
        except ValueError:
            continue
        if session > now.date() or (session == now.date() and now.hour * 60 + now.minute < 930):
            continue
        lookup = {}
        for row in outcomes:
            if isinstance(row, dict):
                sym = str(row.get("sym", "")).strip().upper()
                key = (sym, signal_time(row.get("time")))
                lookup.setdefault(key, row)
        day_hits = day_measured = 0
        for symbol, signal in logged.get(day, {}).items():
            when = signal_time(signal["time_ist"][11:19])
            row = lookup.get((symbol, when), {})
            peak, entry = paise_price(row.get("peak")), paise_price(signal.get("entry"))
            if when is None or peak is None or entry is None or paise_price(row.get("entry")) != entry:
                continue
            day_measured += 1
            # Integer paise avoids floating-point noise at the exact 2% boundary.
            day_hits += peak * 100 > entry * (100 + INTRADAY_HIT_THRESHOLD_PCT)
        day_unknown = len(logged.get(day, {})) - day_measured
        before = rate(hits, measured)
        hits += day_hits
        measured += day_measured
        unmeasured += day_unknown
        session_count += bool(day_measured)
        after = rate(hits, measured)
        latest = {"session": day, "hits": day_hits, "measured": day_measured, "unmeasured": day_unknown,
                  "rate": rate(day_hits, day_measured),
                  "change_pp": round(after - before, 6) if after is not None and before is not None else None}
    return {"threshold_pct": INTRADAY_HIT_THRESHOLD_PCT, "hits": hits, "measured": measured, "unmeasured": unmeasured,
            "sessions": session_count, "rate": rate(hits, measured), "latest": latest}


def delivery_entry_hit_rate(buys, outcomes, asof):
    """Use complete 20-session windows for the rate; show early hits separately."""
    def key(row):
        return (str(row.get("session") or row.get("time_ist", "")[:10]),
                str(row.get("symbol") or row.get("sym", "")).strip().upper())

    records = {key(row) for row in buys if row.get("side") == "BUY" and key(row)[0] <= asof}
    metrics = {key(row): row.get("price_hit") for row in outcomes if isinstance(row, dict)}
    batches = {}
    pending = early_hits = unmeasured = 0
    for item in records:
        trace = metrics.get(item) or {}
        if trace.get("threshold_pct") != 5 or trace.get("horizon") != 20:
            pending += 1
            continue
        status, end = trace.get("status"), trace.get("maturity_session")
        if not end or end > asof:
            pending += 1
            early_hits += status == "hit"
        elif status in ("hit", "miss"):
            group = batches.setdefault(end, [0, 0])
            group[0] += status == "hit"
            group[1] += 1
        else:
            unmeasured += 1
    latest = None
    hits = measured = 0
    for day, (daily_hits, daily_measured) in sorted(batches.items()):
        before = 100 * hits / measured if measured else None
        hits += daily_hits
        measured += daily_measured
        after = 100 * hits / measured
        latest = {"session": day, "hits": daily_hits, "measured": daily_measured,
                  "change_pp": round(after - before, 6) if before is not None else None}
    return {"threshold_pct": 5, "horizon": 20, "hits": hits, "measured": measured,
            "pending": pending, "early_hits": early_hits, "unmeasured": unmeasured,
            "rate": 100 * hits / measured if measured else None, "latest": latest}


