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
from threading import Lock
from time import sleep

import pandas as pd
import provider_audit as qa
import provider_extra as extra
import provider_insights as insights
import provider_quality as quality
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
REGULAR_SHORTLIST = 270
# The private bridge allows 30 seconds per request; leave a small margin.
BRIDGE_RESERVE_SECONDS = 36
ROOT = Path(__file__).resolve().parent


def frame(rows):
    return pd.DataFrame([r[1:] for r in rows], columns=COLUMNS,
        index=pd.to_datetime([r[0] for r in rows], utc=True).tz_convert(intra.IST))


def feed_blocked(exc):
    return any(t in str(exc).lower() for t in (
        "token", "rate limit", "budget", "authorization", "http 401", "http 403", "http 429"))


def retryable_read(exc):
    return not feed_blocked(exc) and any(t in str(exc).lower() for t in (
        "transport failure", "could not reach upstox", "could not complete read",
        "http 500", "http 502", "http 503", "http 504"))


def batch(names, fetch):
    def read(sym):
        try:
            return sym, fetch(sym)
        except FeedError as exc:
            if feed_blocked(exc):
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
               "entry":x.get("enter"),"stop":x.get("stop"),"t1":x.get("t1"),"t2":x.get("t2"),"score":x.get("score")}
              for x in result.get("signals",[])]
        result["private_pdf"]=pdf("delivery",result["session"],rows,sorted(result.get("outcomes",[]),key=lambda row:(row["session"],row["sym"]),reverse=True)[:100])
    return result


def wait(mode, now, reason, **metrics):
    return {"mode": mode, "time_ist": now.isoformat(), "status": "WAIT",
            "data_source": SOURCE, "signals": [], "watches": [], "lookup": [],
            "metrics": {"reason": reason, **metrics}}


def history_ready(rows, previous, key):
    """Require the last regular close, and all 75 benchmark bars for that date."""
    if not rows or previous is None:
        return False
    end = pd.Timestamp(previous, tz=intra.IST) + pd.Timedelta(hours=15, minutes=25)
    # The feed adapter sorts, validates and de-duplicates timestamps in UTC.
    for i in range(len(rows)-1, -1, -1):
        if rows[i][0] <= end:
            if rows[i][0] != end:
                return False
            if key != NIFTY:
                return True
            return i >= 74 and all(rows[i-j][0] == end - j*intra.CANDLE for j in range(75))
    return False


def intraday_pass(feed, universe, keys, now, holidays, *, clock=None, news=None, retry_delay=None):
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

    deadline = expected_end + pd.Timedelta(seconds=qa.GRACE)
    previous = delivery.latest_session(now, holidays)

    def near_boundary():
        # Reserve publication time and avoid starting optional calls late.
        return clock is not None and (deadline - clock()).total_seconds() <= BRIDGE_RESERVE_SECONDS+15

    missing_history = set()

    def fetch(key):
        today = frame(feed.candles(key, "minutes", 5))
        completed = intra.completed_session(today, expected_end)
        if completed.empty or intra.has_session_gaps(completed) or completed.index[-1] + intra.CANDLE != expected_end:
            return None
        rows = completed_history(feed, key, day)
        if not history_ready(rows, previous, key):
            missing_history.add(key)
            return None
        history = frame(rows)
        history = history.loc[history.index.date < day].between_time("09:15", "15:25")
        return pd.concat([history, completed]).sort_index()

    # Retry the benchmark alone, never a full regular shortlist. A delayed
    # response must still belong to the original five-minute window.
    def can_retry():
        return (retry_delay is not None and clock is not None
                and 0 <= (clock()-expected_end).total_seconds() <= 30)

    try:
        benchmark = fetch(NIFTY)
    except FeedError as exc:
        if not retryable_read(exc) or not can_retry():
            raise
        benchmark = None
    if benchmark is None and can_retry():
        retry_delay(12)
        if not 0 <= (clock()-expected_end).total_seconds() <= 45:
            return wait("intraday", clock(), "Benchmark retry exceeded its time window.")
        missing_history.discard(NIFTY)
        benchmark = fetch(NIFTY)
    if NIFTY in missing_history:
        return wait("intraday", now, f"Waiting for Nifty 50 history for {previous}. No older baseline used.",
                    universe=len(universe), received=0)
    if benchmark is None:
        return wait("intraday", now, "No fresh, complete Nifty 50 candles for this 5-minute boundary.", universe=len(universe), received=0)
    if not early and expected_end.time() < intra.ORB_FIRST_SIGNAL:
        return wait("intraday", now, "Waiting for opening-range confirmation.")
    data = batch(allowed, lambda symbol: fetch(keys[symbol]))
    volumes={}
    missing={sym:("No EQ instrument" if sym not in keys else
                  f"Missing history for {previous}" if keys[sym] in missing_history else
                  "Candle gap or missing history") for sym in universe if sym not in data}
    for sym, raw in list(data.items()):
        pv = raw[["volume"]].copy()
        pv["day"] = raw.index.date
        volumes[sym] = intra.rel_volume(pv, day, (expected_end - intra.CANDLE).time())
        if volumes[sym] is None:
            missing[sym]="Missing relative volume history"
            del data[sym]
    metrics = {"universe": len(universe), "received": len(data), "missing": len(universe)-len(data)}
    if len(data) < len(universe) * intra.MIN_DATA_COVERAGE:
        return wait("intraday", now, "Too few fresh matched candles with a usable volume baseline.", **metrics)

    if clock is not None and clock().floor("5min") != expected_end:
        return wait("intraday", clock(), "The scan missed its 5-minute window; no stale signal published.", **metrics)
    bias = intra.market_bias(benchmark, expected_end, None)
    if bias == "UNKNOWN":
        return wait("intraday", now, "Nifty market bias could not be verified.", **metrics)
    index_prev=benchmark.loc[benchmark.index.date<day].close.iloc[-1]
    index_move=100*(float(benchmark.close.iloc[-1])/float(index_prev)-1)
    diagnostics=[dict(symbol=sym,reason="WAIT · "+reason) for sym,reason in missing.items()]
    watches, trials = [], []
    for sym,raw in data.items():
        try:
            detail,watch=qa.technical(sym,raw,expected_end,bias,volumes[sym],index_move)
            diagnostics.append(detail)
            if watch:
                watches.append(watch)
            if detail.get("test"):
                candidate=intra.evaluate(sym,raw,expected_end,{"BUY"})
                if candidate:
                    qa.align_levels([candidate],keys)
                    trials.append(dict(sym=sym,entry=candidate["enter"],stop=candidate["stop"],
                                       target1=candidate["t1"],score=candidate["score"],bias=bias))
        except (KeyError,ValueError,IndexError,ArithmeticError):
            diagnostics.append(dict(symbol=sym,reason="WAIT · technical calculation failed"))
    results = []
    if bias == "LONG":
        for sym, raw in data.items():
            if row := intra.evaluate(sym, raw, expected_end, {"BUY"}):
                if row.get("side") == "BUY":
                    results.append(row)
    results.sort(key=lambda row: (-row["score"], row["sym"]))
    qa.align_levels(results,keys)
    featured=results
    for row in featured:
        row.setdefault("time_ist",now.isoformat())
        row["checklist"]={k:True for k in ("vwap","ema","rvol","rsi","macd","adx","nifty")}
        row["checklist"]["opening_move" if row.get("setup")==intra.EARLY_SETUP else "orb"]=True
        row["current_price"]=float(data[row["sym"]].close.iloc[-1])
        if row.get("setup")==intra.EARLY_SETUP and "opening_high" in row:
            row.setdefault("breakout",row["opening_high"])
    if not near_boundary() and not early:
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
    buy_names={r["sym"] for r in featured}
    watches=sorted((r for r in watches if r["symbol"] not in buy_names),key=lambda r:(-r["edge"],-r["rvol"],r["symbol"]))
    for r in diagnostics:
        if r["symbol"] in buy_names:
            r["reason"]="BUY"
    technical_reason=f"Nifty {bias} · {len(watches)} watching · {len(trials)} paper candidates"
    if bias!="LONG":
        technical_reason+=" · Live BUY blocked by Nifty trend"
    charts={}
    for symbol in {x.get("sym") or x.get("symbol") for x in featured[:30]+watches[:30]}:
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
            sector=fetch(key)
            if q:=index_quote(sector,day,candle=True):
                q.update(insights.sector_row(sector,day,True))
                indices[label]=q
        except FeedError:
            continue
    basket=extra.risk(featured,data,True)
    finished = clock() if clock is not None else now
    if finished.floor("5min") != expected_end:
        return wait("intraday", finished, "The scan missed its 5-minute window; no stale signal published.", **metrics)
    result = {"mode": "intraday", "time_ist": now.isoformat(), "status": "BUY" if results else "DO NOT BUY",
            "data_source": SOURCE, "candle_end": expected_end.isoformat(), "signals": featured,
            "context":insights.environment(indices,breadth,bias),
            "basket":basket,"technical_rows":diagnostics,"paper_candidates":trials,
            "watches": watches, "lookup": [], "charts": charts, "indices": indices,"breadth":breadth,"chart_time_basis":"candle_end",
            "metrics": {**metrics, "reason":technical_reason, "bias": bias, "buy_count": len(results),
             "watch_count":len(watches),"rejected_count":max(0,len(data)-len(watches)-len(featured)),"phase":"EARLY" if early else "OPENING_RANGE"}}
    quality.attach(result)
    return result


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


def daily_bars(feed, key, now, day):
    """Use an existing historical session first. Append only a verified same-day bar after close."""
    history=frame(feed.candles(key,"days",1,day-timedelta(days=540),day))
    if (day!=now.date() or now.time()<delivery.READY_AFTER or history.empty
            or history.index[-1].date()>=day or not isinstance(feed,Client)):
        return history
    current=frame(feed.candles(key,"days",1))
    if current.empty:
        # The intraday route can be empty during archive handover. Keep
        # this date-specific retry inside the same post-close and quota gates.
        current=frame(feed.candles(key,"days",1,day,day))
    if len(current)!=1 or current.index[0].date()!=day:
        return history
    bar=delivery.validate(current,day,benchmark=key.startswith("NSE_INDEX|"))
    if bar.empty or bar.index[0].date()!=day:
        return history
    return pd.concat([history,bar])


def delivery_wait_reason(symbol, frames, keys, day, holidays):
    """Explain an unscored EQ row using only the data already fetched."""
    if symbol not in keys:
        return "No unique Upstox NSE equity instrument matched this symbol."
    bars=delivery.validate(frames.get(symbol),day)
    if bars.empty:
        return "No usable daily Upstox candles were received."
    if bars.index[-1].date()!=day:
        return f"Latest usable candle is {bars.index[-1].date()}. Waiting for {day}."
    needed=delivery.LOOKBACK+1
    if not delivery.has_recent(bars,day,holidays,needed):
        expected=delivery.trading_days(day-timedelta(days=2*needed+10),day,holidays)[-needed:]
        missing=sorted(set(expected)-set(bars.index.date))
        if missing:
            return f"Recent daily history has gaps. First missing session is {missing[0]}."
        return f"Only {len(bars)} usable daily candles. Liquidity screening needs {needed}."
    if len(bars)<delivery.MIN_DAILY_ROWS:
        return f"Only {len(bars)} of {delivery.MIN_DAILY_ROWS} required daily candles are usable."
    if delivery.weekly_trend(bars,day) is None:
        return f"Weekly trend requires {delivery.MIN_WEEKLY_ROWS} completed weekly candles."
    values=intra.add_indicators(bars)
    last=values.iloc[-1]
    gaps=[label for value,label in ((last.atr,'ATR'),(last.adx,'ADX'),(last.macd_hist,'MACD'),
            (values.macd_hist.iloc[-2],'previous MACD')) if not quality.finite(float(value))]
    if not gaps and last.atr<=0:
        gaps.append('positive ATR')
    if not bars.volume.iloc[-needed:-1].mean()>0:
        gaps.append('relative volume baseline')
    return "Unavailable inputs include "+", ".join(gaps)+"." if gaps else "Daily indicator checks were incomplete."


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
        return daily_bars(feed,key,now,day)
    benchmark = fetch(NIFTY)
    if delivery.market_bias(delivery.validate(benchmark,day,benchmark=True),day,holidays)=="UNKNOWN":
        result=wait("delivery",now,"Nifty 50 daily history is missing or stale. Equity checks deferred until a fresh benchmark arrives.",
                    expected_date=str(day),missing=1)
        result.update(session=str(day),universe_source="Nifty 500 EQ · Equity requests deferred")
        return result
    frames = batch(allowed, lambda sym: fetch(keys[sym]))
    # Continue measuring entries that subsequently leave the index.
    pending={x["symbol"] for x in (prior or {}).get("dashboard_history",[])
             if x.get("symbol") in keys and x["symbol"] not in members and
             str(day-timedelta(days=60))<=x.get("session","")<=str(day)}
    tracking=batch(sorted(pending),lambda sym:fetch(keys[sym]))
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
    qa.align_levels(result["signals"],keys)
    result["data_source"] = SOURCE
    if len(members)==500:
        delivery.add_nifty500_lookup_entries(result,members)
    result["indices"]={}
    if q:=index_quote(benchmark,day):
        result["indices"]["nifty"]=q
    for label,key in INDICES.items():
        try:
            sector=fetch(key)
            if q:=index_quote(sector,day):
                q.update(insights.sector_row(sector,day,False))
                result["indices"][label]=q
        except FeedError:
            continue
    if result["status"]!="WAIT":
        for item in result["lookup"]:
            if item["status"]=="WAIT" and members[item["symbol"]]["series"]=="EQ":
                item["reason"]=delivery_wait_reason(item["symbol"],frames,keys,day,holidays)
        result["context"]=insights.environment(result["indices"],result["breadth"],result["metrics"].get("bias"))
        insights.daily_rows(result,frames,benchmark,day)
        quality.attach(result)
        result['basket']=extra.risk(result['signals'],frames)
        if len(members)>=100:
            result['historical_sample']=extra.safe_replay(frames,benchmark,day,holidays)
        add_instrument_news(result["signals"],keys,news)
        rank=[]
        for sym,data in frames.items():
            bar=delivery.validate(data,day)
            if delivery.has_recent(bar,day,holidays,20):
                traded=float((bar.close*bar.volume).tail(20).mean()/10_000_000)
                if traded>=delivery.MIN_TURNOVER:
                    rank.append((traded,sym))
        result["opening_liquidity_session"]=result["session"]
        result["opening_liquidity_symbols"]=[sym for _,sym in sorted(rank,key=lambda x:(-x[0],x[1]))[:REGULAR_SHORTLIST]]
    if result["status"]!="WAIT" and prior is not None:
        from dashboard import delivery_entry_hit_rate
        history=list(prior.get("dashboard_history",[]))
        first_today=set()
        seen={(x["symbol"],x["session"]) for x in history}
        for buy in result["signals"]:
            sym=buy["sym"]
            if (sym,result["session"]) not in seen:
                first_today.add(sym)
                history.append({"symbol":sym,"session":result["session"],"time_ist":buy.get("signal_time",result["time_ist"]),
                    "side":"BUY","entry":buy["enter"],"stop":buy["stop"],"target1":buy["t1"],"target2":buy["t2"],"score":buy["score"]})
        older=prior.get("outcomes",[])
        frames.update(tracking)
        result["outcomes"]=delivery.compute_outcomes(history,older,frames,day,holidays)
        records={(x["symbol"],x["session"]):x for x in history}
        for row in result["outcomes"]:
            src=records[(row["sym"],row["session"])]
            row["score"]=src.get("score")
            previous_paper=next((r["paper"] for r in older if r.get("session")==row["session"] and r.get("sym")==row["sym"] and r.get("paper")),None)
            if previous_paper and previous_paper.get("state") in ("closed","no fill","ambiguous"):
                row["paper"]=previous_paper
            else:
                row["paper"]=qa.paper(src,frames.get(row["sym"]),"delivery",day,holidays)
        result["paper_summary"]=qa.evidence(result["outcomes"],"delivery",day.isoformat())
        by_key={(r["sym"],r["session"]):r for r in older}
        for row in result["outcomes"]:
            row.update(insights.forecast(by_key.get((row["sym"],row["session"]),{})))
        info=insights.evidence(result["outcomes"],day.isoformat())
        result["paper_summary"]["learning"]=info
        # Calculate new forecasts only from evidence known before this entry session.
        if info.get("model",{}).get("through","")>=day.isoformat() and not info["stage"].startswith("Paused"):
            info=insights.evidence(older,(day-timedelta(days=1)).isoformat())
        for signal in result["signals"]:
            signal["observed_regime"]=result["context"]["regime"]
        insights.predict(result["signals"],info,day.isoformat())
        current={r["sym"]:r for r in result["signals"]}
        for row in result["outcomes"]:
            if row["session"]==day.isoformat() and row["sym"] in current:
                if row["sym"] in first_today and (row["sym"],row["session"]) not in by_key:
                    row.update(insights.forecast(current[row["sym"]]))
                else:
                    for key in insights.forecast(current[row["sym"]]):
                        current[row["sym"]].pop(key,None)
                    current[row["sym"]].update(insights.forecast(row))
        result["paper_summary"]["learning"]["comparison"]=quality.compare(result["outcomes"],day.isoformat())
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
    audit=qa.audit(prior.get("events",[]),now,holidays)
    trials=list(audit["trials"].values())
    wanted=sorted(set(wanted)|{x["sym"] for x in trials if x["sym"] in keys})
    data=batch(wanted,lambda sym:frame(feed.candles(keys[sym],"minutes",5)))
    outcomes=[intraday_outcome(x,data.get(x["symbol"]),day,audit["fills"].get(x["symbol"]))
              for x in active_signals]
    for source,row in zip(active_signals,outcomes):
        stamp=audit["fills"].get(source["symbol"])
        row.update(audit["forecasts"].get(source["symbol"],{}))
        row.update(session=daykey,paper=qa.paper(source,data.get(source["symbol"]),"intraday",day,holidays,stamp)
                   if stamp else {"state":"unverified publication"})
    for trial in trials:
        trial["paper"]=qa.paper(trial,data.get(trial["sym"]),"intraday",day,holidays)
    sessions={**prior.get("outcome_sessions",{}),daykey:outcomes}
    sessions=dict(sorted(sessions.items())[-90:])
    result=wait("intraday",now,"Session ended. The independent Upstox closing report is available.")
    coverage = qa.receipt_counts(audit, daykey)
    result["metrics"]["coverage"] = coverage
    if coverage["timely"] < qa.SLOTS:
        result["metrics"]["reason"] = (
            f"Partial session. {coverage['timely']}/{qa.SLOTS} scans confirmed on time. "
            "The closing report covers recorded signals only.")
    records=[r for group in sessions.values() for r in group if r.get("session")]
    summary=qa.evidence(records,"intraday",daykey)
    summary["learning"]=insights.evidence(records,daykey)
    summary["shadow"]=qa.shadow_history(audit,daykey,trials)
    audit["summary"]=summary
    audit["trials"]={t["sym"]:t for t in trials}
    if isinstance(feed,Client):
        try:
            def past(key):
                return frame(feed.candles(key,"minutes",5,day-timedelta(days=29),day-timedelta(days=1)))
            bench=past(NIFTY)
            bars=batch([s for s in extra.SAMPLE if s in keys],lambda s:past(keys[s]))
            result['historical_sample']=extra.safe_replay(bars,bench,day-timedelta(days=1),holidays,True)
        except (FeedError,ValueError,OSError):
            result['historical_sample']={}
    result.update(events=[audit],paper_summary=summary,paper_candidates=trials,session=daykey,outcome_date=daykey,outcomes=outcomes,outcome_sessions=sessions,entry_hit_rate=hit_rate(sessions),
                  private_pdf=pdf("intraday",daykey,outcomes,outcomes,trials,coverage=coverage),performance=intraday_performance(sessions,day))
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
    def __init__(self, feed, previous=None, *, clock=None):
        self.feed, self.data = feed, {}
        self.previous = previous
        self.retried = set()
        self.incomplete = {}
        self.clock = clock
        self.recheck = {}
        self.retry_lock = Lock()
        self.retry_slot = None
        self.retry_count = 0

    def recheck_due(self, tag):
        # An equity archive can catch up after the index. Spread requests
        # across slots and retain the client's rolling quota and cooldown.
        if tag not in self.recheck:
            return False
        now = self.clock()
        if now < self.recheck[tag]:
            return False
        with self.retry_lock:
            slot = now.floor('5min')
            if self.retry_slot != slot:
                self.retry_slot, self.retry_count = slot, 0
            if self.retry_count >= 10:
                return False
            self.retry_count += 1
            self.recheck[tag] = now + pd.Timedelta(minutes=30)
            return True

    def candles(self, key, unit, interval, start=None, end=None):
        if end is None:
            return self.feed.candles(key, unit, interval)
        tag=(key,unit,interval,start,end)
        if tag not in self.data or self.recheck_due(tag):
            prior = self.incomplete.pop(tag, None)
            if prior is not None:
                # Use the existing retry slot for a targeted request. A fresh
                # single-day result replaces the entire partial day. Do not
                # splice partial responses, or substitute a different date.
                single = self.feed.candles(key, unit, interval, self.previous, self.previous)
                day_rows = [r for r in single if pd.Timestamp(r[0]).tz_convert(intra.IST).date() == self.previous]
                rows = prior + day_rows if history_ready(day_rows, self.previous, key) else []
            else:
                rows = self.feed.candles(key, unit, interval, start, end)
            if self.previous is not None and unit == "minutes":
                if not history_ready(rows, self.previous, key):
                    if prior is None and start < self.previous <= end and rows:
                        midnight = pd.Timestamp(self.previous,tz=intra.IST)
                        earlier = [r for r in rows if r[0] < midnight]
                        if earlier:
                            self.incomplete[tag] = earlier
                    if key == NIFTY or tag not in self.retried:
                        self.retried.add(tag)
                        return rows
                    if self.clock is not None:
                        self.recheck.setdefault(tag, self.clock()+pd.Timedelta(minutes=15))
                    rows = []
                else:
                    self.recheck.pop(tag, None)
            self.data[tag] = rows
        return self.data[tag]


def completed_history(feed, key, day):
    return feed.candles(key, "minutes", 5, day - timedelta(days=29), day - timedelta(days=1))


def warm_history(client, universe, keys, session, cutoff, clock, *, delay=None):
    """Wait for the archive before committing hundreds of requests to it."""
    for attempt in range(5):
        if clock() >= cutoff:
            return
        try:
            rows = completed_history(client, NIFTY, session)
            if rows and (client.previous is None or history_ready(rows, client.previous, NIFTY)):
                break
        except FeedError as exc:
            if not retryable_read(exc):
                return
        remaining = (cutoff-clock()).total_seconds()
        if delay is None or attempt == 4 or remaining < 150:
            return
        delay(min(360, max(30, (remaining-120)/(4-attempt))))
    priority = [*INDICES.values(), *(keys[s] for s in universe[:REGULAR_SHORTLIST] if s in keys)]
    stop = False

    def warm(key):
        nonlocal stop
        if stop or clock() >= cutoff:
            return
        try:
            completed_history(client, key, session)
        except FeedError as exc:
            if feed_blocked(exc):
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
    system_clock=clock is None
    clock=clock or (lambda: pd.Timestamp.now(tz=intra.IST))
    session=clock().date()
    approved, reason=session_status(session,holidays)
    if not approved:
        publish_result(job,"intraday",out,wait("intraday",clock(),reason))
        return
    client, keys=None, None
    def load_audit():
        if job is None:
            return None
        try:
            prior=job.state("intraday")
            events=prior.get("events",[])
            record=qa.audit(events,clock(),holidays)
            previous=qa.audit_event(events)
            if "summary" in previous:
                record["summary"]=previous["summary"]
            return record
        except FeedError:
            print("::warning::Private audit history unavailable. Retrying before the next scan.",flush=True)
            return None

    audit=load_audit()
    # Opening and mid-session starts otherwise stack cold requests into the first
    # five-minute slot. Use idle time before the next boundary to load history.
    started = clock()
    first_slot = next_slot(started)
    if started.hour==9 and 20<=started.minute<=22:
        # A late startup must attempt the opening immediately, not warm for 09:25.
        first_slot=None
    if first_slot is not None:
        cutoff = first_slot - pd.Timedelta(seconds=BRIDGE_RESERVE_SECONDS)
        if (cutoff - started).total_seconds() > BRIDGE_RESERVE_SECONDS:
            try:
                direct = client_factory()
                keys = direct.instruments()
                client = SessionHistory(direct, delivery.latest_session(started, holidays), clock=clock)
                warm_history(client, universe, keys, session, cutoff, clock, delay=delay)
            except (FeedError, OSError, ValueError):
                # The normal scan retries initialization as needed and fails
                # closed on auth, transport or coverage failures.
                pass
    extras_after=started
    last_options=None
    attempted_open=False
    session_key=str(session)
    while clock().date()==session:
        current=clock()
        target=next_slot(current)
        if (not attempted_open and job is not None and current.strftime("%H:%M") in ("09:20","09:21","09:22")
                and (audit is None or audit["days"][session_key].get(str(qa.OPEN))!="ok")):
            target=current.floor("5min")+pd.Timedelta(seconds=8)
        if target is None:
            break
        delay(max(0.,(target-clock()).total_seconds()))
        if clock().date()!=session or clock().floor("5min")!=target.floor("5min"):
            continue
        if target.hour==9 and target.minute==20:
            attempted_open=True
        if job is not None and audit is None:
            audit=load_audit()
            if audit is None:
                # A missing ledger must not silently disable receipts or lose first-BUY history.
                try:
                    publish_result(job,"intraday",out,wait("intraday",clock(),"Private audit unavailable. Retrying next scan."))
                except FeedError:
                    print("::warning::Could not publish the audit warning.",flush=True)
                continue
        try:
            if client is None:
                direct=client_factory()
                keys=direct.instruments()
                client=SessionHistory(direct, delivery.latest_session(started, holidays), clock=clock)
            result=intraday_pass(client,universe,keys,clock(),holidays,clock=clock,
                                 news=job.news if job is not None else None,
                                 retry_delay=delay if job is not None else None)
            if result["status"] != "WAIT" and isinstance(client.feed,Client):
                client.feed.completed_scan()
        except (FeedError,OSError,ValueError) as exc:
            reason=str(exc) if isinstance(exc,FeedError) else "Upstox instruments or candles were unavailable."
            result=wait("intraday",clock(),reason)
        try:
            if audit is None:
                publish_result(job,"intraday",out,result)
                continue
            slot=target.floor("5min")
            if (slot.hour==9 and slot.minute==20 and result["status"]=="WAIT"
                    and clock()<slot+pd.Timedelta(seconds=85)
                    and result["metrics"]["reason"].startswith("Too few")):
                delay(12)
                try:
                    result=intraday_pass(client,universe,keys,clock(),holidays,clock=clock,news=job.news)
                except (FeedError,OSError,ValueError):
                    pass
            result["events"]=[audit]
            result["paper_summary"]=audit.get("summary",{})
            for signal in result["signals"]:
                signal["observed_regime"]=result.get("context",{}).get("regime")
            insights.predict(result["signals"],result["paper_summary"].get("learning",{}),str(session))
            # Repeated BUYs must display the original forecast from the first receipt.
            for signal in result["signals"]:
                if signal["sym"] in audit["forecasts"]:
                    for key in insights.forecast(signal):
                        signal.pop(key, None)
                    signal.update(insights.forecast(audit["forecasts"][signal["sym"]]))
            finish=clock()
            if finish.floor("5min")!=slot:
                result=wait("intraday",finish,"Missed the scan window. Waiting for a fresh candle.")
                result["events"]=[audit]
            for r in result["signals"]:
                r["time_ist"]=finish.isoformat()
            publish_result(job,"intraday",out,result)
            ack=clock()
            status=qa.acknowledge(audit,target,result,ack)
            audit["time_ist"]=ack.isoformat()
            days=audit["days"][str(session)]
            audit["message"]=f'{audit["streak"]}/20 sessions · 09:20 {days.get("560","missed")} · {sum(x=="ok" for x in days.values())}/{qa.SLOTS} timely'
            if status!="ok":
                print(f"::warning::Upstox owner {slot:%H:%M} IST publication {status}",flush=True)
            # Optional diagnostics follow the first successful publication only.
            # Never let them delay the opening receipt.
            if (ack>=extras_after and status=='ok' and slot.hour*60+slot.minute>=575 and hasattr(job,'_post')
                    and (ack-slot).total_seconds()<qa.GRACE-2*BRIDGE_RESERVE_SECONDS):
                names=[x['sym'] for x in result['signals']]+[x['symbol'] for x in result.get('watches',[])]
                names.extend(x['symbol'] for x in result['metrics'].get('active',[]))
                try:
                    report=extra.supplemental(job,keys,names,ack,True)
                    if report.get('paused'):
                        extras_after=ack+pd.Timedelta(minutes=30)
                    if report.get('options'):
                        last_options=report['options']
                    elif last_options and slot.floor('15min')==pd.Timestamp(last_options['asof']).floor('15min'):
                        report['options']=last_options
                    result['extras']=report
                except (FeedError,ValueError,TypeError,KeyError,IndexError,AttributeError,ArithmeticError):
                    print("::warning::Supplemental quote unavailable. Saving receipt.",flush=True)
            elif ack<extras_after:
                result['extras']=dict(status='Optional feeds paused',asof=ack.isoformat())
            # Publish the acknowledgement separately, after the main snapshot succeeds.
            job.publish(result)
            print(f"Owner receipt {slot:%H:%M} IST {status} in {(ack-slot).total_seconds():.1f}s",flush=True)
        except FeedError as exc:
            if audit is not None:
                audit["days"][str(session)].setdefault(str(target.hour*60+target.minute),"publish error")
            print("::warning::Owner publication failed. Retrying at the next cycle.",str(exc),flush=True)
    if job is not None:
        slots=audit["days"][session_key] if audit is not None else {}
        if not any(value=="ok" for value in slots.values()):
            raise FeedError("No on-time publication was acknowledged during this session.")
        if system_clock and any(slots.get(str(i))!="ok" for i in range(qa.OPEN,qa.LAST+1,5)):
            print("::warning::Missing or late intraday receipts. Check the owner publication history.",flush=True)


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
                try:
                    watch_intraday(job,a.out,lambda:Client("owner-bridge-placeholder-unused",reader=job.read),
                                   requested or ranked or intra.opening_fallback_symbols(),holidays)
                except FeedError as exc:
                    print("::error::",str(exc),flush=True)
                    return 3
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
            prior=job.state("delivery") if job is not None else None
            result=delivery_pass(feed,members,keys,now,holidays,prior,job.news if job is not None else None)
            result=report_status(result,None,a.out,"delivery")
            if job:
                extra.after_close(result,prior,job,keys,pd.Timestamp.now(tz=intra.IST),holidays)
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
    return 0 if result["status"]!="WAIT" or (a.mode=="close" and result.get("private_pdf")) else 2


if __name__=="__main__":
    raise SystemExit(main())
