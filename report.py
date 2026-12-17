from __future__ import annotations

import argparse
import csv
import json
import math
import time
from datetime import datetime, time as dtime
from pathlib import Path
from xml.sax.saxutils import escape

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

import workspace_engine as scr

NOON, CLOSE_CHECK, FINAL_CHECK = dtime(12, 0), dtime(15, 15), dtime(15, 30)


def money(x) -> str:
    return f"{x:,.2f}"


def recorded_score(value) -> float | None:
    """Use the original signal ranking; missing or invalid scores stay unavailable."""
    try:
        score = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return score if math.isfinite(score) else None


def session_index(day, start: dtime, end: dtime) -> pd.DatetimeIndex:
    return pd.date_range(pd.Timestamp(datetime.combine(day, start), tz=scr.IST),
                         pd.Timestamp(datetime.combine(day, end), tz=scr.IST),
                         freq=scr.CANDLE, inclusive="left")


def quality_frame(df: pd.DataFrame | None, *, for_replay=False) -> pd.DataFrame | None:
    """Only use ordered, finite, correctly time-zoned price rows."""
    if df is None or df.empty or not isinstance(df.index, pd.DatetimeIndex):
        return None
    columns = ["high", "low", "close", "open", "volume"] if for_replay else ["high", "low", "close"]
    if df.index.tz is None or not set(columns).issubset(df.columns):
        return None
    df = df.tz_convert(scr.IST).sort_index()
    df = df.loc[~df.index.duplicated(keep="last")].copy()
    df[columns] = df[columns].apply(pd.to_numeric, errors="coerce")
    valid = df[columns].apply(lambda c: c.map(math.isfinite)).all(axis=1)
    prices = [key for key in columns if key != "volume"]
    valid &= df["high"].ge(df[["low", "close"]].max(axis=1)) & df["low"].le(df["close"])
    if for_replay:
        valid &= df["open"].between(df["low"], df["high"]) & df["volume"].ge(0)
    return df.loc[valid & df[prices].gt(0).all(axis=1)]


def technical_context(df, day, hhmm: str) -> dict:
    """Reconstruct indicator evidence known at the signal; never substitute current news."""
    if df is None or "volume" not in df.columns:
        return {}
    when = pd.Timestamp(f"{day.isoformat()} {hhmm}", tz=scr.IST)
    prior = scr.completed(df, when)
    opens = session_index(day, dtime(9, 15), scr.OR_END)
    if prior.empty or not opens.isin(prior.index).all():
        return {}
    d = scr.add_indicators(prior)
    last = d.iloc[-1]
    if last.name + scr.CANDLE != when.floor("5min"):
        return {}
    rvol = scr.rel_volume(d, day, last.name.time())
    raw = {"opening_range_high": prior.loc[opens, "high"].max(), "vwap": last["vwap"],
           "adx": last["adx"], "rsi": last["rsi"], "rvol": rvol, "atr": last["atr"],
           "macd_hist": last["macd_hist"], "ema9": last["ema9"], "ema20": last["ema20"],
           "ema50": last["ema50"]}
    out = {k: round(float(v), 5) for k, v in raw.items() if v is not None and math.isfinite(v)}
    if "rvol" in out and "adx" in out:
        out["setup"] = ("RVOL >= 2x" if out["rvol"] >= 2 else "RVOL < 2x") + (
            " / ADX >= 25" if out["adx"] >= 25 else " / ADX < 25")
    return out


def outcome_details(df, day, hhmm: str, stop: float, t1: float, t2: float,
                    *, available_at: pd.Timestamp, opening_range_high=None) -> dict:
    close = pd.Timestamp(datetime.combine(day, FINAL_CHECK), tz=scr.IST)
    available = min(available_at, close)
    start = pd.Timestamp(f"{day.isoformat()} {hhmm}", tz=scr.IST).ceil("5min")
    expected = pd.date_range(start, close, freq=scr.CANDLE, inclusive="left") if start < close else []
    if df is None or not len(expected):
        return {"result": "No data", "status": "missing", "missing_candles": len(expected),
                "false_breakout": None}
    not_yet = expected[expected + scr.CANDLE > available]
    due = expected[expected + scr.CANDLE <= available]
    missing = int((~due.isin(df.index)).sum())
    if missing or len(not_yet):
        detail = "Missing candles" if missing else "Session incomplete"
        return {"result": detail, "status": "missing" if missing else "pending",
                "missing_candles": missing, "false_breakout": None}
    # The existing rule resolves both stop and target in one candle conservatively.
    result = scr.signal_outcome(df.loc[expected], day, hhmm, stop, t1, t2, FINAL_CHECK)
    false_breakout = None
    if opening_range_high is not None:
        false_breakout = False
        for candle in df.loc[expected].itertuples():
            if candle.high >= t1:
                break
            if candle.close <= opening_range_high:
                false_breakout = True
                break
            if candle.low <= stop:
                break
    return {"result": result, "status": "neither" if result == "Open" else "resolved",
            "missing_candles": 0, "false_breakout": false_breakout}


def peak_after_signal(df: pd.DataFrame | None, day, sig_time: dtime, available_at: pd.Timestamp) -> float | None:
    """Require every full post-signal candle before reporting a full-session peak."""
    end = pd.Timestamp(datetime.combine(day, FINAL_CHECK), tz=scr.IST)
    start = pd.Timestamp(datetime.combine(day, sig_time), tz=scr.IST).ceil("5min")
    if df is None or available_at < end or start >= end:
        return None
    expected = pd.date_range(start, end, freq=scr.CANDLE, inclusive="left")
    if not expected.isin(df.index).all():
        return None
    return float(df.loc[expected,"high"].max())


def report_company_names(path: Path | None = None) -> dict[str, str]:
    path = path or Path(__file__).resolve().with_name("directory_index.csv")
    try:
        with path.open(encoding="utf-8-sig", newline="") as file:
            source = csv.reader(file)
            keys = [x.strip().upper() for x in next(source, [])]
            symbol, name = keys.index("SYMBOL"), keys.index("NAME OF COMPANY")
            return {row[symbol].strip().upper():row[name].strip() for row in source
                    if len(row)>max(symbol,name) and row[symbol].strip() and row[name].strip()}
    except (OSError, ValueError, csv.Error):
        return {}


def build_rows(buys: pd.DataFrame, data: dict, day, *, signal_context=None, available_at=None) -> list[dict]:
    rows = []
    signal_context = signal_context or {}
    available_at = available_at if available_at is not None else pd.Timestamp.now(tz=scr.IST)
    for _, r in buys.iterrows():
        sym, hhmm = r["symbol"], str(r["time_ist"])[11:19]
        sig_time = dtime.fromisoformat(hhmm)
        df = quality_frame(data.get(sym))
        entry, stop, t1, t2 = (float(r[k]) for k in ("entry", "stop", "target1", "target2"))
        if not all(math.isfinite(v) for v in (entry, stop, t1, t2)) or not 0 < stop <= entry < t1 <= t2:
            continue
        def point(at: dtime):
            if sig_time > at:
                return {"kind": "after"}
            if pd.Timestamp(datetime.combine(day, at), tz=scr.IST) > available_at:
                return {"kind": "none"}
            hit = scr.price_at(df, day, at)
            if hit is None:
                return {"kind": "none"}
            price, end = hit
            if end < pd.Timestamp(datetime.combine(day, sig_time), tz=scr.IST):
                return {"kind": "none"}
            lag = (datetime.combine(day, at) - end.tz_localize(None).to_pydatetime()).total_seconds() / 60
            return {"kind": "ok", "price": price, "chg": (price / entry - 1) * 100,
                    "asof": f"{end:%H:%M}" if lag > 0 else ""}
        technical = technical_context(df, day, hhmm)
        stored = signal_context.get(sym, {})
        if not isinstance(stored, dict):
            stored = {}
        supplied = stored.get("technical", {})
        if isinstance(supplied, dict):
            for field in ("rvol", "adx", "rsi", "vwap", "opening_range_high"):
                value = supplied.get(field)
                if isinstance(value, (int, float)) and math.isfinite(value):
                    technical[field] = value
        if "rvol" in technical and "adx" in technical:
            technical["setup"] = ("RVOL >= 2x" if technical["rvol"] >= 2 else "RVOL < 2x") + (
                " / ADX >= 25" if technical["adx"] >= 25 else " / ADX < 25")
        entry_setup = stored.get("entry_setup") or r.get("entry_setup")
        if entry_setup == scr.EARLY_SETUP:
            technical.pop("opening_range_high", None)
        headline = stored.get("news_headline") or r.get("news_headline")
        rows.append({
            "sym": sym, "time": hhmm, "score": recorded_score(r.get("score")), "entry": entry, "stop": stop, "t1": t1, "t2": t2,
            "p12": point(NOON), "p315": point(CLOSE_CHECK), "p330": point(FINAL_CHECK),
            "peak": peak_after_signal(df, day, sig_time, available_at),
            "technical": technical, "entry_setup": entry_setup, "news_headline": headline if isinstance(headline, str) and headline.strip() else None,
            **outcome_details(df, day, hhmm, stop, t1, t2, available_at=available_at,
                              opening_range_high=technical.get("opening_range_high")),
        })
    return rows

def build_pdf(rows: list[dict], day, out: Path, run_status: str = "unknown") -> None:
    styles = getSampleStyleSheet()
    label = ParagraphStyle("SummaryTitle", parent=styles["Heading1"], fontName="Helvetica-Bold",
                           fontSize=20, leading=24, textColor=colors.HexColor("#142848"))
    body = ParagraphStyle("SummaryBody", parent=styles["Normal"], fontSize=10, leading=13)
    right = ParagraphStyle("SummaryNumber", parent=body, alignment=2)
    head = ParagraphStyle("SummaryHeader", parent=body, fontName="Helvetica-Bold",
                          fontSize=9, leading=12, textColor=colors.white)
    foot = ParagraphStyle("SummaryNote", parent=body, fontSize=8, leading=11,
                          textColor=colors.HexColor("#53647a"))
    doc = SimpleDocTemplate(str(out), pagesize=landscape(A4), leftMargin=17*mm, rightMargin=17*mm,
                            topMargin=13*mm, bottomMargin=13*mm,
                            title=f"Workspace summary - {day}", author="Project Workspace")
    story = [Paragraph("Intraday BUY Summary", label),
             Paragraph(f"{day:%A, %d %B %Y} · IST", foot), Spacer(1, 5*mm)]
    if not rows:
        story.extend([Paragraph("No Intraday BUY signals were recorded.", body),
                      Paragraph(f"Scanner state: {escape(run_status)}", foot)])
        doc.build(story)
        return

    names = report_company_names()
    def exact(point):
        return point.get("price") if point.get("kind") == "ok" and not point.get("asof") else None
    def cash(value):
        return money(value) if value is not None else "&mdash;"

    headings = ("Stock name", "Signal time", "Signal score", "Initial buy price (Rs)",
                "Highest after signal (Rs)", "3:30 PM price (Rs)")
    table_rows = [[Paragraph(h,head) for h in headings]]
    for r in rows:
        sym = str(r["sym"])
        name = names.get(sym.upper(),sym)
        stock = f"<b>{escape(name)}</b>" + (f'<br/><font color="#53647a" size="8">{escape(sym)}</font>' if name != sym else "")
        end = exact(r["p330"])
        score = recorded_score(r.get("score"))
        table_rows.append([Paragraph(stock,body), Paragraph(escape(r["time"]),body),
                           Paragraph(f"{score:.1f}" if score is not None else "&mdash;",right),
                           Paragraph(cash(r["entry"]),right), Paragraph(cash(r.get("peak")),right),
                           Paragraph(cash(end),right)])
    widths = [29,11,11,16,18,15]
    table = Table(table_rows, colWidths=[doc.width * w/100 for w in widths], repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND",(0,0),(-1,0),colors.HexColor("#203a5d")),
        ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#f1f5fa")]),
        ("LINEBELOW",(0,0),(-1,-1),.35,colors.HexColor("#d8e1eb")),
        ("VALIGN",(0,0),(-1,-1),"MIDDLE"),
        ("LEFTPADDING",(0,0),(-1,-1),8),("RIGHTPADDING",(0,0),(-1,-1),8),
        ("TOPPADDING",(0,0),(-1,-1),7),("BOTTOMPADDING",(0,0),(-1,-1),7),
    ]))
    story += [table, Spacer(1,4*mm), Paragraph(
        "Peak uses full five-minute candles after the signal through 3:30 PM. "
        "Score is the screener’s ranking at signal time, not a percentage. A dash means unavailable. The 3:30 PM Upstox reference is not the official NSE auction close.",
        foot)]
    doc.build(story)


