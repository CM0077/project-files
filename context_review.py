"""Independent NSE / central-bank context for an offline learning report only."""
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import math
import os
from concurrent.futures import ThreadPoolExecutor

IST = ZoneInfo("Asia/Kolkata")
MIN_TURNOVER = 100_000_000  # INR 10 crore; equity and data checks happen at ingestion.
MIN_NAMES = 50
TRAIN_DAYS, TRAIN_ROWS, BLOCK, MIN_BLOCKS, VALIDATE_ROWS = 20, 60, 5, 2, 30
ROOT = Path(__file__).resolve().parent

def rate_events(path=None):
    configured=os.getenv("DAILY_SCAN_EXTERNAL_RATE_EVENTS")
    source=Path(path) if path else (Path(configured) if configured and Path(configured).is_file()
                                    else ROOT / "research" / "rate_events.json")
    try:
        doc = json.loads(source.read_text(encoding="utf-8"))
        events = []
        for r in doc["events"]:
            url = r["source"]
            if r["bank"] not in {"RBI", "Fed"} or not url.startswith(("https://rbi.org.in/", "https://www.rbi.org.in/", "https://www.federalreserve.gov/")):
                continue
            stamp = datetime.fromisoformat(r["known_from"])
            if stamp.tzinfo is not None and type(r["change_bp"]) is int:
                events.append((stamp, r["bank"], r["change_bp"], r["label"], url))
        start=datetime.fromisoformat(doc["coverage_from_ist"])
        end=datetime.fromisoformat(doc["verified_through_ist"])
        return {"events":sorted(events),"start":start,"end":end} if start.tzinfo and end.tzinfo and start<=end else {"events":[],"start":None,"end":None}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"events":[],"start":None,"end":None}

def daily_stats(doc):
    if not doc or not isinstance(doc.get("stocks"), dict):
        return None
    rows = {}
    for sym, r in doc["stocks"].items():
        if not isinstance(r,dict) or not str(r.get("isin","")).startswith("INE"):
            continue
        try:
            move, turnover = float(r["pct"]), float(r["turnover_inr"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(move) and math.isfinite(turnover) and turnover >= MIN_TURNOVER:
            rows[sym] = (move, turnover)
    if len(rows) < MIN_NAMES:
        return None
    ranked = sorted((s for s,r in rows.items() if r[0]>0), key=lambda s:(-rows[s][0],-rows[s][1],s))
    active = sorted(rows, key=lambda s:(-rows[s][1],s))
    return {"rows":rows, "advances":sum(v[0]>0 for v in rows.values()),
            "declines":sum(v[0]<0 for v in rows.values()),
            "gainers":ranked[:10], "active":active[:10]}

def _feature(example, days, events):
    # Both models use a conservative 09:15 cutoff. No same-session close or
    # unfinished bar can influence a simulated admission decision.
    cutoff = datetime.combine(example.day,time(9,15),IST)
    known = [d for d,(time_known,stats) in days.items()
             if d < example.day and time_known < cutoff and (example.day-d).days<=7]
    if not known or not example.symbol:
        return None
    observed = days[max(known)][1]
    if example.symbol not in observed["rows"]:
        return None
    ratio = observed["advances"] / len(observed["rows"])
    recent_hike = None
    if events["start"] and events["start"]+timedelta(days=3)<=cutoff<=events["end"]:
        recent_hike=any(cutoff-timedelta(days=3)<=when<cutoff and bp>0
                        for when,_,bp,_,_ in events["events"])
    return {"prev_non_negative":observed["rows"][example.symbol][0]>=0,
            "prev_top_gainer":example.symbol in observed["gainers"],
            "prior_breadth_ok":ratio>=0.50, "recent_hike":recent_hike,
            "prior_nifty_change":observed.get("indices",{}).get("Nifty 50")}

RULES = (
    ("Prior close was not down",lambda f:f["prev_non_negative"]),
    ("Skip prior-day top 10 gainers",lambda f:not f["prev_top_gainer"]),
    ("At least half of liquid shares advanced",lambda f:f["prior_breadth_ok"]),
    ("Prior Nifty 50 close was not down",lambda f:f["prior_nifty_change"] is not None and f["prior_nifty_change"]>=0),
    ("Skip three days after documented rate hikes",lambda f:f["recent_hike"] is False),
)

def study(rows, days, events, asof, cost, score_filter, summarize):
    """Frozen experiments; matched pairs and time-ordered outcomes only."""
    paired = [(r,f) for r in rows if (f:=_feature(r,days,events)) is not None]
    sessions=sorted({r.day for r,_ in paired})
    live_pairs, shadow_pairs, folds = [],[],[]
    for i in range(TRAIN_DAYS,len(sessions)-BLOCK+1,BLOCK):
        test_days=set(sessions[i:i+BLOCK]); anchor=min(test_days)
        train=[(r,f) for r,f in paired if r.day<anchor and r.known<anchor]
        if len(train)<TRAIN_ROWS or len({r.day for r,_ in train})<TRAIN_DAYS:
            continue
        threshold,_=score_filter([r for r,_ in train],cost)
        base_train=[(r,r.score>=threshold) for r,_ in train]
        base_taken=sum(take for _,take in base_train)
        base=float(summarize(base_train,cost)["day_bp"])
        preferred=None
        for name,selector in RULES:
            if name.startswith("Prior Nifty 50") and any(f["prior_nifty_change"] is None for _,f in train):
                continue
            if name.startswith("Skip three days") and any(f["recent_hike"] is None for _,f in train):
                continue
            alt=[(r,r.score>=threshold and selector(f)) for r,f in train]
            taken=sum(t for _,t in alt)
            if not 0.20*base_taken<=taken<=0.85*base_taken or taken<15:
                continue
            gain=float(summarize(alt,cost)["day_bp"])-base
            if gain>0 and (preferred is None or gain>preferred[2]):
                preferred=(name,selector,gain)
        test=[(r,f) for r,f in paired if r.day in test_days and r.known<=asof]
        b=[(r,r.score>=threshold) for r,_ in test]
        c=[(r,r.score>=threshold and (preferred is None
             or (preferred[0].startswith("Skip three days") and f["recent_hike"] is None)
             or (preferred[0].startswith("Prior Nifty 50") and f["prior_nifty_change"] is None)
             or preferred[1](f))) for r,f in test]
        if not test:
            continue
        folds.append(float(summarize(c,cost)["day_bp"])-float(summarize(b,cost)["day_bp"]))
        live_pairs.extend(b);shadow_pairs.extend(c)
    base,candidate=summarize(live_pairs,cost),summarize(shadow_pairs,cost)
    stress_b,stress_c=summarize(live_pairs,cost*2),summarize(shadow_pairs,cost*2)
    status="Collecting evidence"
    if len(folds)>=MIN_BLOCKS and len(live_pairs)>=VALIDATE_ROWS and len(paired)>=len(rows)*0.7:
        if (candidate["taken"]>=15 and candidate["taken"]<base["taken"]
            and candidate["day_bp"]>max(0.,base["day_bp"]) and candidate["drawdown"]<=base["drawdown"]
            and stress_c["day_bp"]>max(0.,stress_b["day_bp"]) and sum(x>0 for x in folds)>=math.ceil(len(folds)*.60)):
            status="Candidate for paper testing"
        else:
            status="No verified improvement"
    latest=max(days,default=None)
    stats=days[latest][1] if latest else None
    sample_today={r.symbol for r in rows if r.day==latest and r.symbol}
    return {"status":status,"context_matches":len(paired),"validation_rows":len(live_pairs),
            "folds":len(folds),"net_gain_bp":candidate["day_bp"]-base["day_bp"] if live_pairs else None,
            "latest_day":latest,"stats":stats,"measured_leader_overlap":sum(s in sample_today for s in stats["gainers"]) if stats and sample_today else None,
            "measured_day_count":len(sample_today)}

def context_bundle(asof, reports, loader=None, calendar_path=None):
    """Bounded archive reads. Missing expected sessions stay missing."""
    index_loader=None
    if loader is None:
        from reference_data import load_session, load_indexes
        loader=load_session
        index_loader=load_indexes
    holidays=set()
    if calendar_path is not None:
        try: holidays=set(json.loads(Path(calendar_path).read_text()))
        except (OSError,ValueError,TypeError): pass
    expected=[asof-timedelta(days=i) for i in range(1,85)
              if (asof-timedelta(days=i)).weekday()<5 and (asof-timedelta(days=i)).isoformat() not in holidays]
    wanted={*expected[:5]}
    starts={r.day for mode_rows,_ in reports.values() for r in mode_rows if r.day<=asof}
    for d in sorted(starts,reverse=True)[:40]:
        prior=next((p for p in expected if p<d),None)
        if prior: wanted.add(prior)
    def one(d):
        try:
            document=loader(d)
            if not document or document.get("day",d.isoformat())!=d.isoformat(): return d,None
            known=document["available_at"]
            if isinstance(known,str): known=datetime.fromisoformat(known)
            if known.tzinfo is None or known.date()<d or known>=datetime.combine(asof+timedelta(days=1),time.min,IST):
                return d,None
            statistics=daily_stats(document)
            if statistics and index_loader:
                statistics["indices"]=index_loader(d)
            return d,(known,statistics) if statistics is not None else None
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            return d,None
    with ThreadPoolExecutor(max_workers=3) as pool:
        days={d:found for d,found in pool.map(one,sorted(wanted,reverse=True)[:45]) if found is not None}
    return days,rate_events()
