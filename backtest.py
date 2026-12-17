"""Replay the unchanged screener using only completed candles at each signal time.

Use a fixed symbol list chosen before the tested session. This is not a historical NSE
membership reconstruction. Historical data is limited, may have gaps and is not a trade simulator.
"""
from __future__ import annotations

import argparse
import csv
import re
from datetime import date, datetime, time
from pathlib import Path

import pandas as pd

import workspace_engine as scr
from performance import build_summary_pdf, summarise, write_json
from report import FINAL_CHECK, build_rows, quality_frame, session_index


def replay(data, symbols, day):
    seen = set()
    rows = []
    for now in pd.date_range(pd.Timestamp(datetime.combine(day, scr.FIRST_SIGNAL), tz=scr.IST),
                             pd.Timestamp(datetime.combine(day, scr.LAST_ENTRY), tz=scr.IST), freq=scr.CANDLE):
        # Explicitly withhold signal-time and later bars from the strategy code.
        at_signal = {symbol: scr.completed(frame, now) for symbol, frame in data.items()
                     if frame is not None and not frame.empty}
        expected = session_index(day, time(9, 15), now.time())
        if "NIFTY" not in at_signal or not expected.isin(at_signal["NIFTY"].index).all():
            continue
        eligible = [symbol for symbol in symbols if symbol in at_signal and
                    expected.isin(at_signal[symbol].index).all()]
        _, signals = scr.scan(at_signal, eligible, now, None, False, len(eligible))
        for s in signals:
            symbol = s["sym"]
            if symbol in seen or s["side"] != "BUY":
                continue
            seen.add(symbol)
            rows.append({"time": str(now), "time_ist": str(now), "symbol": symbol,
                         "entry": s["enter"], "stop": s["stop"],
                         "target1": s["t1"], "target2": s["t2"], "entry_setup":s.get("setup")})
    return rows


def run_session(data, symbols, day):
    required = [*symbols, "NIFTY"]
    missing_symbols = []
    warmup_symbols = []
    for symbol in required:
        frame = data.get(symbol)
        if frame is None or not session_index(day, time(9, 15), FINAL_CHECK).isin(frame.index).all():
            missing_symbols.append(symbol)
        if frame is None or not (frame.index.date < day).any():
            warmup_symbols.append(symbol)
    # Publishing a win rate for only the tickers that happen to load is selection bias.
    if missing_symbols or warmup_symbols:
        return [], {"complete": False, "missing_sessions": missing_symbols, "missing_warmup": warmup_symbols}
    rows = replay(data, symbols, day)
    outcomes = build_rows(pd.DataFrame(rows), data, day)
    return [{**r, "date": day.isoformat()} for r in outcomes], {
        "complete": True, "missing_sessions": [], "missing_warmup": []}


