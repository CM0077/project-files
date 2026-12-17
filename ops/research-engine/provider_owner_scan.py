"""Owner-only Upstox NSE research scanner. No order placement."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from getpass import getpass
import json
from pathlib import Path
import os
from tempfile import NamedTemporaryFile
from time import sleep

import pandas as pd
import extended_review as delivery
import workspace_engine as intra
from session_calendar import session_status
from provider_data import Client, FeedError

COLUMNS = ["open", "high", "low", "close", "volume"]
NIFTY = "NSE_INDEX|Nifty 50"
INDICES = {k:"NSE_INDEX|"+v for k,v in {
    "bank":"Nifty Bank","vix":"India VIX","it":"Nifty IT","auto":"Nifty Auto",
    "pharma":"Nifty Pharma","fmcg":"Nifty FMCG","metal":"Nifty Metal",
    "realty":"Nifty Realty","energy":"Nifty Energy"}.items()}
SOURCE = "Upstox V3 OHLCV"
REGULAR_SHORTLIST = 300
# The private bridge allows 30 seconds per request; leave a small margin.
BRIDGE_RESERVE_SECONDS = 36
ROOT = Path(__file__).resolve().parent


def frame(rows):
    return pd.DataFrame([r[1:] for r in rows], columns=COLUMNS,
        index=pd.to_datetime([r[0] for r in rows], utc=True).tz_convert(intra.IST))


def batch(names, fetch):
    def read(sym):
        try:
            return sym, fetch(sym)
        except FeedError as exc:
            if ("token" in str(exc) or "rate limit" in str(exc)
                    or "budget" in str(exc)):
                raise
            return sym, None
    with ThreadPoolExecutor(max_workers=4) as pool:
        return {sym: bars for sym, bars in pool.map(read, names)
                if bars is not None and not bars.empty}


def index_quote(raw, day, *, candle=False):
    if raw is None or raw.empty:
        return None
    sample=raw[raw.index.date<=day]
    if sample.empty:
        return None
    last=sample.iloc[-1]
    last_time=sample.index[-1]
    earlier=sample[sample.index.date<last_time.date()]
    if earlier.empty:
        return None
    base=float(earlier.close.iloc[-1])
    if base<=0:
        return None
    t=last_time+intra.CANDLE if candle else delivery.session_stamp(last_time.date())
    return {"price":float(last.close),"session_change":100*(float(last.close)/base-1),
            "time":t.isoformat(),"delayed":last_time.date()!=day}


def report_status(result, history, out, mode):
    """Attach isolated Upstox history and outcomes."""
    if result.get("private_pdf"):
        return result
    if mode=="delivery" and result["status"]!="WAIT":
        from provider_owner_report import pdf
        rows=[{"sym":x["sym"],"time":str(x.get("signal_time") or result["time_ist"])[11:19],
               "entry":x.get("enter"),"peak":None,"end_price":None,"score":x.get("score")}
              for x in result.get("signals",[])]
        result["private_pdf"]=pdf("delivery",result["session"],rows)
    return result


def wait(mode, now, reason, **metrics):
    return {"mode": mode, "time_ist": now.isoformat(), "status": "WAIT",
            "data_source": SOURCE, "signals": [], "watches": [], "lookup": [],
            "metrics": {"reason": reason, **metrics}}


def intraday_pass(feed, universe, keys, now, holidays, *, clock=None, news=None):
    day = now.date()
    open_day, reason = session_status(day, holidays)
    if not open_day:
        return wait("intraday", now, reason)
    if not intra.FIRST_SIGNAL <= now.floor("min").time() <= intra.LAST_ENTRY:
        return wait("intraday", now, "Outside the 09:20–14:30 IST entry window.")
    early = now.time() < intra.ORB_FIRST_SIGNAL
    universe = universe[:intra.EARLY_SHORTLIST if early else REGULAR_SHORTLIST]
    allowed = [s for s in universe if s in keys]
    expected_end = now.floor("5min")
    if len(allowed) < len(universe) * intra.MIN_DATA_COVERAGE or not allowed:
        return wait("intraday", now, "Upstox instrument coverage is too low.", universe=len(universe), received=0)

    deadline = expected_end + intra.CANDLE

    def near_boundary():
        return clock is not None and (deadline - clock()).total_seconds() <= BRIDGE_RESERVE_SECONDS

    def fetch(key):
        today = frame(feed.candles(key, "minutes", 5))
        completed = intra.completed_session(today, expected_end)
        if intra.has_session_gaps(completed) or completed.index[-1] + intra.CANDLE != expected_end:
            return None
        history = frame(completed_history(feed, key, day))
        history = history.loc[history.index.date < day]
        if history.empty:
            return None
        return pd.concat([history, completed]).sort_index()

    benchmark = fetch(NIFTY)
    if benchmark is None:
        return wait("intraday", now, "No fresh, complete Nifty 50 candles for this 5-minute boundary.", universe=len(universe), received=0)
    if not early and expected_end.time() < intra.ORB_FIRST_SIGNAL:
        return wait("intraday", now, "Waiting for opening-range confirmation.")
    data = batch(allowed, lambda symbol: fetch(keys[symbol]))
    for sym, raw in list(data.items()):
        pv = raw[["volume"]].copy()
        pv["day"] = raw.index.date
        if intra.rel_volume(pv, day, (expected_end - intra.CANDLE).time()) is None:
            del data[sym]
    metrics = {"universe": len(universe), "received": len(data), "missing": len(universe)-len(data)}
    if len(data) < len(universe) * intra.MIN_DATA_COVERAGE:
        return wait("intraday", now, "Too few fresh matched candles with a usable volume baseline.", **metrics)

    if clock is not None and clock().floor("5min") != expected_end:
        return wait("intraday", clock(), "The scan missed its 5-minute window; no stale signal published.", **metrics)
    bias = intra.market_bias(benchmark, expected_end, None)
    if bias == "UNKNOWN":
        return wait("intraday", now, "Nifty market bias could not be verified.", **metrics)
    results = []
    if bias == "LONG":
        for sym, raw in data.items():
            if row := intra.evaluate(sym, raw, expected_end, {"BUY"}):
                if row.get("side") == "BUY":
                    results.append(row)
    results.sort(key=lambda row: (-row["score"], row["sym"]))
    featured=results
    for row in featured:
        row.setdefault("time_ist",now.isoformat())
        row["checklist"]={k:True for k in ("vwap","ema","rvol","rsi","macd","adx","nifty")}
        row["checklist"]["opening_move" if row.get("setup")==intra.EARLY_SETUP else "orb"]=True
        row["current_price"]=float(data[row["sym"]].close.iloc[-1])
        if row.get("setup")==intra.EARLY_SETUP and "opening_high" in row:
            row.setdefault("breakout",row["opening_high"])
    if not near_boundary():
        add_instrument_news(featured,keys,news)
    movers=[]
    breadth={"up":0,"down":0,"flat":0,"universe":len(data)}
    for sym,bars in data.items():
        matching=intra.completed_session(bars,expected_end)
        before=bars[bars.index.date<day]
        if matching.empty or before.empty or before.close.iloc[-1]<=0:
            continue
        price=float(matching.close.iloc[-1]); delta=100*(price/float(before.close.iloc[-1])-1)
        breadth["up" if delta>0 else "down" if delta<0 else "flat"]+=1
        movers.append({"symbol":sym,"change":delta,"price":price,
                       "turnover":float((matching.close*matching.volume).sum())})
    metrics.update(completion_pct=round(100*len(data)/max(len(universe),1),1),
      gainers=sorted(movers,key=lambda v:-v["change"])[:5],losers=sorted(movers,key=lambda v:v["change"])[:5],
      active=sorted(movers,key=lambda v:-v["turnover"])[:5])
    watches=intra.watch_candidates(data,list(data),expected_end,bias,featured,len(data))
    charts={}
    for symbol in {x.get("sym") or x.get("symbol") for x in featured[:30]+watches}:
        if symbol in data:
            session=intra.completed_session(data[symbol],expected_end)
            charts[symbol]=[{"time":(stamp+intra.CANDLE).isoformat(),"price":float(value)}
                            for stamp,value in session.close.items()]
    indices={}
    if q:=index_quote(benchmark,day,candle=True):
        indices["nifty"]=q
    for label,key in INDICES.items():
        if near_boundary():
            break
        try:
            if q:=index_quote(fetch(key),day,candle=True):
                indices[label]=q
        except FeedError:
            continue
    finished = clock() if clock is not None else now
    if finished.floor("5min") != expected_end:
        return wait("intraday", finished, "The scan missed its 5-minute window; no stale signal published.", **metrics)
    return {"mode": "intraday", "time_ist": now.isoformat(), "status": "BUY" if results else "DO NOT BUY",
            "data_source": SOURCE, "candle_end": expected_end.isoformat(), "signals": featured,
            "watches": watches, "lookup": [], "charts": charts, "indices": indices,"breadth":breadth,"chart_time_basis":"candle_end",
            "metrics": {**metrics, "bias": bias, "buy_count": len(results),
             "watch_count":len(watches),"rejected_count":max(0,len(data)-len(watches)-len(featured)),"phase":"EARLY" if early else "OPENING_RANGE"}}


def add_instrument_news(rows,keys,news):
    if news is None:
        return
    symbols=[(x.get("sym") or x.get("symbol")) for x in rows[:10]]
    chosen={sym:keys[sym] for sym in symbols if sym in keys}
    if not chosen:
        return
    try:
        items=news(list(dict.fromkeys(chosen.values())))
    except FeedError:
        return
    block=items.get("data",{}) if isinstance(items,dict) and items.get("status")=="success" else {}
    if not isinstance(block,dict):
        return
    for x in rows[:10]:
        row = x.get("sym") or x.get("symbol")
        articles=[]
        draft=block.get(chosen.get(row),[])
        for a in (draft if isinstance(draft,list) else [])[:8]:
            if not isinstance(a,dict):
                continue
            from urllib.parse import urlsplit
            link=str(a.get("article_link",""))
            try:
                parsed=urlsplit(link)
            except ValueError:
                continue
            if parsed.scheme!="https" or parsed.hostname!="upstox.com" or not parsed.path.startswith("/news/"):
                continue
            try:
                stamp=pd.to_datetime(a["published_time"],unit="ms",utc=True)
            except (KeyError,ValueError,TypeError,OverflowError):
                continue
            title=str(a.get("heading","")).strip()[:170]
            now=pd.Timestamp.now(tz="UTC")
            if not title or not now-pd.Timedelta(days=7)<=stamp<=now:
                continue
            articles.append({"title":title,"publisher":"Upstox","published":stamp.isoformat(),"link":link})
        if articles:
            x["news"]={"articles":articles[:3]}


def delivery_pass(feed, members, keys, now, holidays, prior=None, news=None):
    day = delivery.latest_session(now, holidays)
    open_day, reason = session_status(day, holidays)
    if not open_day:
        return wait("delivery", now, reason)
    universe = sorted(sym for sym,row in members.items() if row["series"] == "EQ")
    allowed = [s for s in universe if s in keys]
    if not allowed or len(allowed) < len(universe)*delivery.MIN_COVERAGE:
        return wait("delivery", now, "Upstox instrument coverage is too low.", universe=len(universe), received=0)

    def fetch(key):
        return frame(feed.candles(key, "days", 1, day - timedelta(days=540), day))
    benchmark = fetch(NIFTY)
    frames = batch(allowed, lambda sym: fetch(keys[sym]))
    amounts = {}
    for sym, raw in frames.items():
        v = delivery.preceding_turnover(delivery.validate(raw, day), day, holidays)
        if v is not None:
            amounts[sym] = v
    shortlist = sorted((s for s,v in amounts.items() if v >= delivery.MIN_TURNOVER),
                       key=lambda s: (-amounts[s],s))
    names = {sym: row["name"] for sym,row in members.items()}
    result = delivery.scan(universe, shortlist, frames, benchmark, day, holidays, now,
                          liquidity_received=len(amounts), source="Nifty 500 EQ",
                          turnover_by_symbol=amounts, company_names=names)
    result["data_source"] = SOURCE
    if len(members)==500:
        delivery.add_nifty500_lookup_entries(result,members)
    result["indices"]={}
    if q:=index_quote(benchmark,day):
        result["indices"]["nifty"]=q
    for label,key in INDICES.items():
        try:
            if q:=index_quote(fetch(key),day):
                result["indices"][label]=q
        except FeedError:
            continue
    if result["status"]!="WAIT":
        add_instrument_news(result["signals"],keys,news)
        rank=[]
        for sym,data in frames.items():
            bar=delivery.validate(data,day)
            if delivery.has_recent(bar,day,holidays,20):
                traded=float((bar.close*bar.volume).tail(20).mean()/10_000_000)
                if traded>=delivery.MIN_TURNOVER:
                    rank.append((traded,sym))
        result["opening_liquidity_session"]=result["session"]
        result["opening_liquidity_symbols"]=[sym for _,sym in sorted(rank,key=lambda x:(-x[0],x[1]))[:300]]
    if result["status"]!="WAIT" and prior is not None:
        from dashboard import delivery_entry_hit_rate
        history=list(prior.get("dashboard_history",[]))
        seen={(x["symbol"],x["session"]) for x in history}
        for buy in result["signals"]:
            sym=buy["sym"]
            if (sym,result["session"]) not in seen:
                history.append({"symbol":sym,"session":result["session"],"time_ist":buy.get("signal_time",result["time_ist"]),
                    "side":"BUY","entry":buy["enter"],"stop":buy["stop"],"target1":buy["t1"],"target2":buy["t2"],"score":buy["score"]})
        older=prior.get("outcomes",[])
        result["outcomes"]=delivery.compute_outcomes(history,older,frames,day,holidays)
        result["entry_hit_rate"]=delivery_entry_hit_rate(history,result["outcomes"],day.isoformat())
        result["performance"]=delivery.performance(result["outcomes"],day)
        result["events"]=delivery.make_events(prior.get("events",[]),result,result["outcomes"],older)[-200:]
    return result


def closing_pass(feed, keys, now, holidays, prior):
    from provider_owner_report import intraday_outcome,hit_rate,pdf,intraday_performance
    day=now.date()
    active, reason=session_status(day,holidays)
    if not active or now.time()<pd.Timestamp("2000-01-01 15:32").time():
        return wait("intraday",now,reason if not active else "Waiting for the 15:30 Intraday close.")
    daykey=day.isoformat()
    active_signals=[x for x in prior.get("dashboard_history",[]) if x.get("session")==daykey and x.get("side")=="BUY"]
    if not active_signals and prior.get("healthy_scan_session")!=daykey:
        return wait("intraday",now,"No completed Intraday scan is available for a closing report.")
    wanted=sorted({x["symbol"] for x in active_signals if x["symbol"] in keys})
    data=batch(wanted,lambda sym:frame(feed.candles(keys[sym],"minutes",5)))
    outcomes=[intraday_outcome(x,data.get(x["symbol"]),day) for x in active_signals]
    sessions={**prior.get("outcome_sessions",{}),daykey:outcomes}
    sessions=dict(sorted(sessions.items())[-90:])
    result=wait("intraday",now,"Session ended. The independent Upstox closing report is available.")
    result.update(session=daykey,outcome_date=daykey,outcomes=outcomes,outcome_sessions=sessions,entry_hit_rate=hit_rate(sessions),
                  private_pdf=pdf("intraday",daykey,outcomes),performance=intraday_performance(sessions,day))
    return result


def write_private(path, result):
    path = Path(path)
    parent = path.parent
    if not path.is_absolute() or not parent.is_dir() or path.is_symlink():
        raise ValueError("Use an absolute output filename in an existing private directory.")
    root = ROOT.resolve()
    dest = path.resolve()
    if dest == root or root in dest.parents:
        raise ValueError("Output must be outside the repository, never in a Git or Pages tree.")
    for directory in (dest.parent,*dest.parent.parents):
        marker = directory/".git"
        if marker.is_file() or (marker/"HEAD").is_file():
            raise ValueError("Output cannot be saved under a Git checkout.")
    blob = json.dumps(result, default=lambda value: value.item() if hasattr(value,"item") else value.isoformat(),
                      separators=(",", ":"), allow_nan=False)
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=dest.parent, delete=False) as out:
            temp = Path(out.name)
            out.write(blob)
            out.flush()
        temp.replace(dest)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


class SessionHistory:
    """Only cache completed historical input during one unattended session."""
    def __init__(self, feed):
        self.feed, self.data = feed, {}

    def candles(self, key, unit, interval, start=None, end=None):
        if end is None:
            return self.feed.candles(key, unit, interval)
        tag=(key,unit,interval,start,end)
        if tag not in self.data:
            # A valid empty result for this fixed, completed date range means
            # no baseline. Reuse it rather than repeatedly hitting the provider.
            # FeedError isn't cached, so transient failures can be rechecked.
            self.data[tag] = self.feed.candles(key, unit, interval, start, end)
        return self.data[tag]


def completed_history(feed, key, day):
    return feed.candles(key, "minutes", 5, day - timedelta(days=29), day - timedelta(days=1))


def warm_history(client, universe, keys, session, cutoff, clock):
    """Preload fixed previous-session bars only; never preload today's bars."""
    priority = [NIFTY, *INDICES.values(), *(keys[s] for s in universe[:REGULAR_SHORTLIST] if s in keys)]
    stop = False

    def warm(key):
        nonlocal stop
        if stop or clock() >= cutoff:
            return
        try:
            completed_history(client, key, session)
        except FeedError as exc:
            if any(t in str(exc).lower() for t in ("token", "rate limit", "budget", "authorization")):
                stop = True

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(warm, dict.fromkeys(priority)))


def next_slot(now):
    first=now.normalize()+pd.Timedelta(hours=9,minutes=20,seconds=8)
    close=now.normalize()+pd.Timedelta(hours=14,minutes=30,seconds=8)
    marker=now.floor("5min")+pd.Timedelta(seconds=8)
    if marker<=now:
        marker+=pd.Timedelta(minutes=5)
    marker=max(first,marker)
    return marker if marker<=close else None


def publish_result(job, mode, out, result):
    write_private(out,result)
    if job is not None:
        job.publish(result)
    print("Owner-only",mode,result["status"],result["metrics"].get("received",0),"evaluated",flush=True)


def watch_intraday(job, out, client_factory, universe, holidays, *, clock=None, delay=sleep):
    clock=clock or (lambda: pd.Timestamp.now(tz=intra.IST))
    session=clock().date()
    approved, reason=session_status(session,holidays)
    if not approved:
        publish_result(job,"intraday",out,wait("intraday",clock(),reason))
        return
    client, keys=None, None
    # Opening work otherwise stacks cold history requests into the first
    # half hour. Warm them before an early slot, without delaying that scan.
    started = clock()
    first_slot = next_slot(started)
    if first_slot is not None and first_slot.time() < intra.ORB_FIRST_SIGNAL:
        cutoff = first_slot - pd.Timedelta(seconds=BRIDGE_RESERVE_SECONDS)
        if (cutoff - started).total_seconds() > BRIDGE_RESERVE_SECONDS:
            try:
                direct = client_factory()
                keys = direct.instruments()
                client = SessionHistory(direct)
                warm_history(client, universe, keys, session, cutoff, clock)
            except (FeedError, OSError, ValueError):
                # The normal scan retries initialization as needed and fails
                # closed on auth, transport or coverage failures.
                pass
    while clock().date()==session:
        target=next_slot(clock())
        if target is None:
            break
        delay(max(0.,(target-clock()).total_seconds()))
        if clock().date()!=session or clock().floor("5min")!=target.floor("5min"):
            continue
        try:
            if client is None:
                direct=client_factory()
                keys=direct.instruments()
                client=SessionHistory(direct)
            result=intraday_pass(client,universe,keys,clock(),holidays,clock=clock,news=job.news if job is not None else None)
        except (FeedError,OSError,ValueError) as exc:
            reason=str(exc) if isinstance(exc,FeedError) else "Upstox instruments or candles were unavailable."
            result=wait("intraday",clock(),reason)
        try:
            publish_result(job,"intraday",out,result)
        except FeedError as exc:
            print("Owner-only publication failed; will try at the next 5-minute cycle:",str(exc),flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["intraday","delivery","close"])
    p.add_argument("--out", type=Path, required=True, help="Absolute JSON output path outside every Git checkout")
    p.add_argument("--symbols", help="Optional pilot-only comma-delimited NSE symbols")
    p.add_argument("--cloud-owner", action="store_true", help="Use the encrypted owner-only Cloudflare bridge")
    p.add_argument("--watch", action="store_true", help="Run one market session of 5-minute Intraday checks")
    a = p.parse_args()
    if a.watch and (a.mode!="intraday" or not a.cloud_owner):
        p.error("--watch requires cloud owner Intraday mode")
    now=pd.Timestamp.now(tz=intra.IST)
    holidays=json.loads((ROOT/"calendar_dates.json").read_text())
    requested=sorted({x.strip().upper() for x in (a.symbols or "").split(",") if x.strip()})
    if len(requested)>500:
        p.error("Supply at most 500 symbols")
    job=None
    try:
        if a.cloud_owner:
            from provider_owner_job import OwnerJob
            job=OwnerJob()
            if a.watch:

                try:
                    prior=job.state("delivery")
                except FeedError:
                    prior={}
                previous=delivery.latest_session(now,holidays).isoformat()
                ranked=prior.get("opening_liquidity_symbols",[]) if prior.get("opening_liquidity_session")==previous else []
                watch_intraday(job,a.out,lambda:Client("owner-bridge-placeholder-unused",reader=job.read),
                               requested or ranked or intra.opening_fallback_symbols(),holidays)
                return 0
            feed=Client("owner-bridge-placeholder-unused",reader=job.read)
        else:
            token=os.getenv("UPSTOX_ANALYTICS_TOKEN") or getpass("Upstox Analytics Token (hidden): ").strip()
            feed=Client(token)
        keys=feed.instruments()
        if a.mode=="intraday":
            universe=requested or intra.opening_fallback_symbols()
            result=intraday_pass(feed,universe,keys,now,holidays,clock=lambda: pd.Timestamp.now(tz=intra.IST),news=job.news if job is not None else None)
        elif a.mode=="close":
            if job is None:
                raise FeedError("The closing scan requires private published history.")
            result=closing_pass(feed,keys,now,holidays,job.state("intraday"))
        else:
            members={x:{"name":x,"series":"EQ"} for x in requested} if requested else delivery.fetch_nifty500()
            result=delivery_pass(feed,members,keys,now,holidays,job.state("delivery") if job is not None else None,job.news if job is not None else None)
            result=report_status(result,None,a.out,"delivery")
    except (FeedError,OSError,ValueError) as exc:
        # Do not log raw prices or upstream response bodies from an authenticated request.
        result=wait("intraday" if a.mode=="close" else a.mode,now,str(exc) if isinstance(exc,FeedError) else "Upstox or the index roster is unavailable.")
    write_private(a.out,result)
    if a.cloud_owner:
        if job is None:
            print("Owner-only cloud bridge is not configured.")
            return 3
        try:
            job.publish(result)
        except FeedError as exc:
            print(exc)
            return 3
    print("Owner-only",a.mode,result["status"],result["metrics"].get("received",0),"evaluated")
    return 0 if result["status"]!="WAIT" else 2


if __name__=="__main__":
    raise SystemExit(main())
