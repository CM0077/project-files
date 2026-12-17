"""Read-only Upstox V3 candle reader for isolated, owner-only research."""
from __future__ import annotations

from collections import defaultdict, deque
from datetime import date, datetime, timezone
import gzip
import json
import math
import re
from time import monotonic, sleep
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = "https://api.upstox.com/v3/historical-candle"
MASTER = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
KEY = re.compile(r"(?:NSE_EQ\|[A-Z0-9]{12}|NSE_INDEX\|[A-Za-z0-9 &.-]{1,60})\Z")


class FeedError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download(url, token=None):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        with build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=15) as response:
            data = response.read(32 * 1024 * 1024 + 1)
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise FeedError("Upstox refused the market-data token.") from None
        if exc.code == 429:
            raise FeedError("Upstox rate limit reached; pause before retrying.") from None
        raise FeedError(f"Upstox request failed (HTTP {exc.code}).") from None
    except (TimeoutError, URLError, OSError):
        raise FeedError("Could not reach Upstox.") from None
    if len(data) > 32 * 1024 * 1024:
        raise FeedError("Oversized Upstox response.")
    try:
        return json.loads(gzip.decompress(data) if data.startswith(b"\x1f\x8b") else data)
    except (ValueError, OSError, EOFError):
        raise FeedError("Malformed Upstox response.") from None


class Instruments(dict):
    """EQ keys and current Upstox master tick increments in rupees."""


def equity_map(records):
    if not isinstance(records, list):
        raise FeedError("Invalid Upstox instrument master.")
    candidates = defaultdict(set)
    for row in records:
        if not isinstance(row, dict):
            continue
        key, symbol = row.get("instrument_key"), row.get("trading_symbol")
        if (row.get("segment") == "NSE_EQ" and row.get("instrument_type") == "EQ"
                and isinstance(key, str) and key.startswith("NSE_EQ|") and KEY.fullmatch(key)
                and isinstance(symbol, str) and symbol.strip()):
            candidates[symbol.strip().upper()].add(key)
    keys=Instruments({symbol: next(iter(v)) for symbol,v in candidates.items() if len(v)==1})
    keys.ticks={}
    for row in records:
        if not isinstance(row,dict):
            continue
        sym=str(row.get("trading_symbol","")).strip().upper()
        step=row.get("tick_size")
        if sym in keys and keys[sym]==row.get("instrument_key") and type(step) in (float,int) and step in (1,5,10,50,100,500):
            keys.ticks[sym]=step/100
    expiries=set()
    futures=set()
    for r in records:
        if not isinstance(r,dict) or r.get('segment')!='NSE_FO' or r.get('underlying_key')!='NSE_INDEX|Nifty 50':
            continue
        try:
            expiry=datetime.fromtimestamp(int(r['expiry'])/1000,timezone.utc).date().isoformat()
            if r.get('instrument_type') in ('CE','PE'):
                expiries.add(expiry)
            if r.get('instrument_type')=='FUT' and re.fullmatch(r'NSE_FO[|][0-9]{1,10}',str(r.get('instrument_key'))):
                futures.add((expiry,r['instrument_key']))
        except (TypeError,ValueError,KeyError,OverflowError,OSError):
            continue
    keys.expiries=sorted(expiries)
    keys.futures=sorted(futures)
    return keys


def parse(payload):
    if not isinstance(payload, dict) or payload.get("status") != "success":
        raise FeedError("Upstox did not return a successful candle response.")
    data = payload.get("data")
    rows = data.get("candles") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise FeedError("Upstox candle data is missing.")
    normalized = {}
    conflicts = set()
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        try:
            stamp = datetime.fromisoformat(row[0])
            if stamp.tzinfo is None:
                continue
            stamp = stamp.astimezone(timezone.utc)
            o, h, l, c, v = map(float, row[1:6])
        except (TypeError, ValueError, OverflowError):
            continue
        if not all(math.isfinite(x) for x in (o,h,l,c,v)) or not (0 < l <= min(o,c) <= max(o,c) <= h and v >= 0):
            continue
        values = o,h,l,c,v
        if stamp in normalized and values != normalized[stamp]:
            conflicts.add(stamp)
        normalized[stamp] = values
    return [(stamp, *normalized[stamp]) for stamp in sorted(normalized.keys() - conflicts)]


# Upstox's standing API ceiling is 2,000 requests per rolling 30 minutes.
# Six 270-equity scans plus ten indices consume 1,680 requests at steady state.
CANDLE_WINDOW_SECONDS = 1800
CANDLE_WINDOW_BUDGET = 1900
INTRADAY_SPACING = 0.32


class Client:
    def __init__(self, token, reader=download):
        if not token or not re.fullmatch(r"[A-Za-z0-9_.~+/-]{20,4096}={0,2}", token):
            raise FeedError("A valid read-only Upstox Analytics Token is required.")
        self._token, self._reader, self._last = token, reader, None
        self._recent = deque()
        self._quota_lock = Lock()
        self._paused_until = 0.0
        self._limited_count = 0

    def check_token(self):
        """Use one market-data-only call; never import the owner's account."""
        return self.candles("NSE_INDEX|Nifty 50", "minutes", 5)

    def instruments(self):
        return equity_map(self._reader(MASTER))

    def candles(self, key, unit, interval, start=None, end=None):
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ValueError("Invalid NSE instrument key.")
        if (unit, interval) not in (("minutes", 5), ("days", 1)):
            raise ValueError("Only 5-minute and daily candles are enabled.")
        intraday = start is None and end is None
        if not intraday:
            if type(start) is not date or type(end) is not date or start > end:
                raise ValueError("Invalid historical range.")
            if (end - start).days > (30 if unit == "minutes" else 750):
                raise ValueError("Historical range is too long for this adapter.")
        with self._quota_lock:
            now = monotonic()
            if now < self._paused_until:
                raise FeedError("Upstox rate limit cooldown. Waiting for a later scan.")
            while self._recent and now - self._recent[0] >= CANDLE_WINDOW_SECONDS:
                self._recent.popleft()
            if len(self._recent) >= CANDLE_WINDOW_BUDGET:
                raise FeedError("Owner-only rolling request budget reached.")
            if self._last is not None:
                spacing = INTRADAY_SPACING if unit == "minutes" else 0.16
                sleep(max(0, spacing - (now - self._last)))
            self._last = monotonic()
            self._recent.append(self._last)
        path = ("/intraday" if intraday else "") + "/" + quote(key, safe="") + f"/{unit}/{interval}"
        if not intraday:
            path += f"/{end.isoformat()}/{start.isoformat()}"
        try:
            return parse(self._reader(ROOT + path, self._token))
        except FeedError as exc:
            if "rate limit" in str(exc).lower():
                # Share the pause across workers. Never retry an old candle.
                with self._quota_lock:
                    now = monotonic()
                    if now >= self._paused_until:
                        self._limited_count = min(3, self._limited_count + 1)
                        self._paused_until = now + 240 * 2**(self._limited_count - 1)
            raise

    def completed_scan(self):
        with self._quota_lock:
            if monotonic() >= self._paused_until:
                self._limited_count = 0
