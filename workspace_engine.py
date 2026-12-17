"""Intraday rules for completed Upstox candles."""
from __future__ import annotations
import csv
import re
from pathlib import Path
from datetime import datetime, time as dtime, timedelta
import numpy as np
import pandas as pd

IST = "Asia/Kolkata"

MIN_RVOL = 1.5
ADX_MIN = 20
LONG_RSI = (55, 70)
SHORT_RSI = (30, 45)
T1_R, T2_R = 2.0, 3.0
MAX_RISK_ATR = 1.5
MAX_EXTENSION_ATR = 1.0
OR_END = dtime(9, 30)
FIRST_ENTRY, LAST_ENTRY = dtime(9, 20), dtime(14, 30)
FIRST_SIGNAL = FIRST_ENTRY
ORB_FIRST_SIGNAL = dtime(9, 35)
EARLY_MAX_AGE = 5
EARLY_SHORTLIST = 60
EARLY_SETUP = "EARLY_5M"
ORB_SETUP = "ORB_15M"
SESSION_END = dtime(15, 30)   # cloud run stops here; the PDF report is built right after
CANDLE = pd.Timedelta(minutes=5)
MIN_DATA_COVERAGE = 0.60
MAX_FEED_AGE_MINUTES = 25

def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize OHLCV columns and timestamps to Asia/Kolkata."""
    needed = ["open", "high", "low", "close", "volume"]
    work = df.copy()
    work.columns = [str(c).lower() for c in work.columns]
    work = work[needed].copy()
    idx = pd.to_datetime(work.index)
    work.index = idx.tz_localize(IST) if idx.tz is None else idx.tz_convert(IST)
    for col in needed:
        work[col] = pd.to_numeric(work[col], errors="coerce")
    work = work.dropna(subset=["open", "high", "low", "close"])
    return work[~work.index.duplicated()].sort_index()


def completed(df: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    return df[df.index + CANDLE <= now]


def _wilder(values: pd.Series, period: int, start: int = 1) -> pd.Series:
    """Wilder smoothing with an arithmetic seed, not a first-value EMA seed."""
    out = pd.Series(np.nan, index=values.index, dtype=float)
    end = start + period
    if len(values) >= end and np.isfinite(values.iloc[start:end]).all():
        seeded = values.iloc[end-1:].copy()
        seeded.iloc[0] = values.iloc[start:end].mean()
        out.iloc[end-1:] = seeded.ewm(alpha=1 / period, adjust=False).mean().to_numpy()
    return out


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    c, h, l, v = d["close"], d["high"], d["low"], d["volume"]
    d["day"] = d.index.date
    pv = ((h + l + c) / 3 * v).groupby(d["day"]).cumsum()
    d["vwap"] = pv / v.groupby(d["day"]).cumsum().replace(0, np.nan)
    for n in (9, 20, 50):
        d[f"ema{n}"] = c.ewm(span=n, adjust=False).mean()
    period = 14
    delta = c.diff()
    gains = _wilder(delta.clip(lower=0), period)
    losses = _wilder(-delta.clip(upper=0), period)
    movement = gains + losses
    d["rsi"] = (100 * gains / movement.where(movement.gt(0))).mask(movement.eq(0), 0)
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    d["macd_hist"] = macd - macd.ewm(span=9, adjust=False).mean()
    pc = c.shift()
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    d["atr"] = _wilder(tr, period)
    up_move, dn_move = h.diff(), -l.diff()
    plus_dm = pd.Series(np.where((up_move > dn_move) & (up_move > 0), up_move, 0.0), index=d.index)
    minus_dm = pd.Series(np.where((dn_move > up_move) & (dn_move > 0), dn_move, 0.0), index=d.index)
    def directional_sum(values):
        if len(values) < period:
            return pd.Series(np.nan, index=d.index, dtype=float)
        seeded = values.iloc[period-1:].copy()
        seeded.iloc[0] = values.iloc[1:period].sum() / period
        return seeded.ewm(alpha=1 / period, adjust=False).mean().reindex(d.index)
    plus, minus = directional_sum(plus_dm), directional_sum(minus_dm)
    total = plus + minus
    dx = (100 * (plus - minus).abs() / total.where(total.gt(0))).mask(total.eq(0), 0)
    d["adx"] = _wilder(dx, period, start=period)
    return d


def rel_volume(d: pd.DataFrame, today, upto: dtime) -> float | None:
    """Compare only sessions with all 5-minute volumes through the identical IST bar."""
    start = dtime(9, 15)
    if upto < start or upto > dtime(15, 25) or upto.second or upto.minute % 5:
        return None
    if d.empty or d.index.tz is None:
        return None
    zone = d.index.tz
    totals = {}
    for day, g in d.loc[d["day"] <= today].groupby("day"):
        if not g.index.is_unique:
            continue
        expected = pd.date_range(pd.Timestamp(datetime.combine(day, start), tz=zone),
                                 pd.Timestamp(datetime.combine(day, upto), tz=zone), freq=CANDLE)
        v = g["volume"].reindex(expected)
        if np.isfinite(v).all() and v.ge(0).all() and v.sum() > 0:
            totals[day] = float(v.sum())
    base = [totals[k] for k in sorted(totals) if k < today][-20:]
    if len(base) < 10 or today not in totals:
        return None
    return float(totals[today] / (sum(base) / len(base)))


def tick(x: float) -> float:
    return round(round(x / 0.05) * 0.05, 2)


def market_bias(nifty: pd.DataFrame | None, now: pd.Timestamp, support: float | None) -> str:
    if nifty is None:
        return "UNKNOWN"
    d = add_indicators(completed(nifty, now))
    if d.empty or d[["ema9", "ema20"]].iloc[-1].isna().any():
        return "UNKNOWN"
    last = d.iloc[-1]
    up = last["close"] > last["ema20"] and last["ema9"] > last["ema20"]
    dn = last["close"] < last["ema20"] and last["ema9"] < last["ema20"]
    if support:
        up = up and last["close"] > support
        dn = dn and last["close"] < support
    return "LONG" if up else "SHORT" if dn else "NEUTRAL"


def evaluate(sym: str, raw: pd.DataFrame, now: pd.Timestamp, sides: set[str]) -> dict | None:
    d = add_indicators(completed(raw, now))
    today = now.date()
    t, p = d[d["day"] == today], d[d["day"] < today]
    if p.empty or t.empty:
        return None
    # Skip a symbol if its most recent completed Upstox candle is stale.
    symbol_candle_end = t.index[-1] + CANDLE
    if (now - symbol_candle_end).total_seconds() > MAX_FEED_AGE_MINUTES * 60:
        return None
    last = t.iloc[-1]
    required = ["vwap", "rsi", "macd_hist", "ema9", "ema20", "ema50", "adx", "atr"]
    if not np.isfinite(last[required].to_numpy(dtype=float)).all() or last["atr"] <= 0:
        return None
    yday = p[p["day"] == p["day"].iloc[-1]]
    pdh, pdl = yday["high"].max(), yday["low"].min()
    rv = rel_volume(d, today, last.name.time())
    if rv is None or rv < MIN_RVOL:
        return None
    px, atr = last["close"], last["atr"]
    # 09:20 is opening momentum, not a break of the incomplete 15-minute range.
    if FIRST_SIGNAL <= symbol_candle_end.time() < ORB_FIRST_SIGNAL:
        opening = pd.Timestamp(datetime.combine(today, dtime(9, 15)), tz=IST)
        expected = pd.date_range(opening, last.name, freq=CANDLE)
        if (not expected.isin(t.index).all() or symbol_candle_end != now
                or "BUY" not in sides or "open" not in t.columns):
            return None
        first = t.loc[opening]
        if len(expected) == 1:
            span = last["high"] - last["low"]
            opening_move = (span > 0 and px > last["open"] and
                            (px-last["low"])/span >= .70 and px-last["open"] <= MAX_EXTENSION_ATR*atr)
        else:
            opening_move = px > first["high"] and px-first["high"] <= MAX_EXTENSION_ATR*atr
        risk = max(atr, px-last["low"])
        if (opening_move and px > last["vwap"] and last["ema9"] > last["ema20"] > last["ema50"]
                and last["adx"] > ADX_MIN and LONG_RSI[0] <= last["rsi"] <= LONG_RSI[1]
                and last["macd_hist"] > 0 and risk <= MAX_RISK_ATR*atr
                and (pdh <= px or pdh-px >= T1_R*risk)):
            return {"sym":sym,"side":"BUY","enter":tick(px),"stop":tick(px-risk),
                    "t1":tick(px+T1_R*risk),"t2":tick(px+T2_R*risk),"setup":EARLY_SETUP,
                    "opening_high":float(first["high"]),"score":float(rv*last["adx"]),
                    "rvol":float(rv),"adx":float(last["adx"])}
        return None

    if symbol_candle_end.time() < ORB_FIRST_SIGNAL or len(t) < 4:
        return None
    orb = t[t.index.time < OR_END]
    if len(orb) < 3:
        return None
    or_hi, or_lo = orb["high"].max(), orb["low"].min()

    if "BUY" in sides and px > last["vwap"] and px > or_hi and px - or_hi <= MAX_EXTENSION_ATR * atr \
            and last["ema9"] > last["ema20"] > last["ema50"] and last["adx"] > ADX_MIN \
            and LONG_RSI[0] <= last["rsi"] <= LONG_RSI[1] and last["macd_hist"] > 0:
        risk = max(atr, px - last["low"])
        if risk <= MAX_RISK_ATR * atr and (pdh <= px or pdh - px >= T1_R * risk):
            return {"sym": sym, "side": "BUY", "enter": tick(px), "stop": tick(px - risk),
                    "t1": tick(px + T1_R * risk), "t2": tick(px + T2_R * risk),
                    "setup": ORB_SETUP, "score": float(rv * last["adx"]), "rvol": float(rv), "adx": float(last["adx"])}

    if "SELL" in sides and px < last["vwap"] and px < or_lo and or_lo - px <= MAX_EXTENSION_ATR * atr \
            and last["ema9"] < last["ema20"] < last["ema50"] and last["adx"] > ADX_MIN \
            and SHORT_RSI[0] <= last["rsi"] <= SHORT_RSI[1] and last["macd_hist"] < 0:
        risk = max(atr, last["high"] - px)
        if risk <= MAX_RISK_ATR * atr and (pdl >= px or px - pdl >= T1_R * risk):
            return {"sym": sym, "side": "SELL", "enter": tick(px), "stop": tick(px + risk),
                    "t1": tick(px - T1_R * risk), "t2": tick(px - T2_R * risk),
                    "setup": ORB_SETUP, "score": float(rv * last["adx"]), "rvol": float(rv), "adx": float(last["adx"])}
    return None


def scan(data: dict[str, pd.DataFrame], symbols: list[str], now: pd.Timestamp,
         support: float | None, ignore_market: bool, top: int) -> tuple[str, list[dict]]:
    bias = market_bias(data.get("NIFTY"), now, support)
    sides = {"LONG": {"BUY"}, "SHORT": {"SELL"}}.get(
        bias, {"BUY", "SELL"} if ignore_market else set())
    sigs = []
    early = FIRST_SIGNAL <= now.time() < ORB_FIRST_SIGNAL
    if early:
        # The early phase never bypasses the Nifty trend, even in an experimental local run.
        sides = {"BUY"} if bias == "LONG" else set()
        symbols = symbols[:EARLY_SHORTLIST]
    for sym in symbols:
        if sym in data and sides:
            try:
                candidate = evaluate(sym, data[sym], now, sides)
            except Exception:
                candidate = None
            if candidate:
                sigs.append(candidate)
    sigs.sort(key=lambda s: s["score"], reverse=True)
    return bias, sigs[:top]


def price_at(df, day, at: dtime):
    """Close of the last COMPLETED 5-min candle at or before `at` on `day`.
    Returns (price, candle_end_timestamp) or None when Upstox has no candle by then."""
    if df is None or df.empty:
        return None
    target = pd.Timestamp(datetime.combine(day, at), tz=IST)
    part = df[(df.index.date == day) & (df.index + CANDLE <= target)]
    if part.empty:
        return None
    return float(part["close"].iloc[-1]), part.index[-1] + CANDLE


def signal_outcome(df, day, hhmm: str, stop: float, t1: float, t2: float, upto: dtime) -> str:
    """Walk the 5-min candles after the signal. If one candle touches both stop and a target,
    the stop is assumed to have come first (conservative)."""
    if df is None or df.empty:
        return "No data"
    start = pd.Timestamp(f"{day.isoformat()} {hhmm}", tz=IST).ceil("5min")
    end = pd.Timestamp(datetime.combine(day, upto), tz=IST)
    part = df[(df.index >= start) & (df.index + CANDLE <= end)].sort_index()
    # Do not infer order across a missing bar. It could have contained a stop.
    if part.empty or not part.index.is_unique or not pd.date_range(start, part.index[-1], freq=CANDLE).isin(part.index).all():
        return "No data"
    hit1 = False
    for _, c in part.iterrows():
        if c["low"] <= stop:
            return "T1 hit, then stop" if hit1 else "Stop hit"
        if c["high"] >= t2:
            return "Target 2 hit"
        if c["high"] >= t1:
            hit1 = True
    return "Target 1 hit" if hit1 else "Open"


def opening_fallback_symbols(path=None):
    """Use the bundled verified Nifty 100 list only while the full shortlist is cold."""
    source = path or Path(__file__).resolve().parent / "config" / "reference_members.csv"
    try:
        with source.open(encoding="utf-8-sig", newline="") as f:
            return sorted({row.get("Symbol", "").strip().upper() for row in csv.DictReader(f)
                           if row.get("Series", "").strip().upper() == "EQ"
                           and re.fullmatch(r"[A-Za-z0-9&._-]+",row.get("Symbol","").strip())})
    except (OSError, csv.Error):
        return []


def watch_candidates(data, symbols, now, bias, signals, top):
    """Near-breakout candidates, never actionable BUY signals."""
    if bias != "LONG":
        return []
    excluded = {s["sym"] for s in signals}
    rows = []
    for sym in symbols:
        if sym in excluded or sym not in data:
            continue
        try:
            d = add_indicators(completed(data[sym], now))
            t = d[d["day"] == now.date()]
            if len(t) < 3 or now - (t.index[-1] + CANDLE) > pd.Timedelta(minutes=MAX_FEED_AGE_MINUTES):
                continue
            orb = t[t.index.time < OR_END]
            if len(orb) < 3:
                continue
            last = t.iloc[-1]
            px, high = float(last["close"]), float(orb["high"].max())
            rv = rel_volume(d, now.date(), last.name.time())
            if rv is not None and rv >= MIN_RVOL and px > last["vwap"] and last["ema9"] > last["ema20"] > last["ema50"] and 0 <= high-px <= last["atr"]:
                rows.append({"symbol":sym,"price":px,"breakout":high,"score":float(rv)})
        except Exception:
            continue
    return sorted(rows,key=lambda x:x["score"],reverse=True)[:top]


def completed_session(raw, now):
    done = completed(raw, now)
    return done[done.index.date == now.date()].between_time("09:15", "15:25")


def has_session_gaps(today):
    if today.empty:
        return True
    start = today.index[0].normalize() + pd.Timedelta(hours=9, minutes=15)
    expected = pd.date_range(start, today.index[-1], freq="5min")
    return len(expected.difference(today.index)) > 0


def rank_for_publication(signals, top):
    """Keep the existing featured limit, but retain every qualifying BUY."""
    ranked = sorted(signals, key=lambda signal: (-float(signal["score"]), signal["sym"]))
    featured = ranked[:top]
    extra = [signal for signal in ranked[top:] if signal["side"] == "BUY"]
    return {"featured": featured, "published": featured + extra}


