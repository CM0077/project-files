"""Owner-only Upstox replay and walk-forward evidence; never mutates live signals."""
import argparse
import base64
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
import backtest
import extended_review as delivery
import learning_report as learner
from performance import summarise
from report import quality_frame
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from session_calendar import session_status
from provider_data import Client, FeedError
from provider_owner_job import OwnerJob
from provider_owner_scan import COLUMNS, NIFTY, ROOT, frame, batch

HINDSIGHT = "Fixed named sample; no verified point-in-time index membership. Not a strategy win rate."


def payload_pdf(path, name):
    return {"name":name,"base64":base64.b64encode(path.read_bytes()).decode("ascii")}


def learning(job, asof):
    research, histories={}, {}
    for mode in ("intraday","delivery"):
        s=job.state(mode)
        rows=[]
        if mode=="intraday":
            settled=s.get("outcome_sessions",{})
            for key,exits in settled.items():
                day=date.fromisoformat(key)
                for x in exits:
                    if x.get("result") in ("Unmeasured","Stop and target touched in same candle; order unknown"):
                        rows.append(None);continue
                    note=x.get("result")
                    name="Open" if note=="No stop or target reached" else note
                    mark={**x,"result":name,
                        "status":"neither" if name=="Open" else "resolved","missing_candles":0,
                        "p330":{"kind":"ok","price":x.get("end_price")}}
                    rows.append(learner.example(mark,mode,day,x.get("score"),asof))
        else:
            scores={(x["session"],x["symbol"]):x.get("score") for x in s.get("dashboard_history",[])}
            for x in s.get("outcomes",[]):
                day=date.fromisoformat(x["session"])
                rows.append(learner.example(x,mode,day,scores.get((x["session"],x.get("sym"))),asof))
        valid=[x for x in rows if x is not None]
        histories[mode]=(valid,len(rows))
        research[mode]=learner.evaluate(valid,len(rows),asof,30)
    with TemporaryDirectory() as tmp:
        path=Path(tmp)/"learning.pdf"
        context=learner.external_context(histories,asof,30)
        learner.pdf(path,research,asof,30,context)
        return {"kind":"research","scope":"learning","asof":asof.isoformat(),
                "private_pdf":payload_pdf(path,"upstox_learning_latest.pdf"),
                "evidence":{m:v["status"] for m,v in research.items()}}


def replay_intraday(feed,symbols,keys,day):
    def fetch(key):
        return frame(feed.candles(key,"minutes",5,day-timedelta(days=29),day))
    data=batch([s for s in symbols if s in keys],lambda s:fetch(keys[s]))
    data["NIFTY"]=fetch(NIFTY)
    bars={k:quality_frame(v,for_replay=True) for k,v in data.items()}
    outcomes,quality=backtest.run_session(bars,symbols,day)
    return outcomes,quality


def replay_delivery(feed,symbols,keys,day,asof,holidays):
    def fetch(key):
        return frame(feed.candles(key,"days",1,day-timedelta(days=540),asof))
    data=batch([s for s in symbols if s in keys],lambda s:fetch(keys[s]))
    index=fetch(NIFTY)
    # Strip all later candles before selecting signals. Forward bars are used only below for outcomes.
    close=delivery.session_stamp(day)
    prior={s:delivery.validate(v,day) for s,v in data.items()}
    amounts={s:q for s,v in prior.items()
             if (q:=delivery.preceding_turnover(v,day,holidays)) is not None}
    shortlist=sorted((s for s,v in amounts.items() if v>=delivery.MIN_TURNOVER),key=lambda s:-amounts[s])
    snapshot=delivery.scan(symbols,shortlist,prior,delivery.validate(index,day,benchmark=True),
        day,holidays,close,liquidity_received=len(amounts),source="Fixed Upstox replay sample",
        turnover_by_symbol=amounts)
    if snapshot["status"]=="WAIT" or len(amounts)!=len(symbols):
        return [],{"complete":False,"missing_sessions":sorted(set(symbols)-set(amounts))}
    buys=[{"symbol":x["sym"],"session":day.isoformat(),"time_ist":x.get("signal_time",close.isoformat()),
           "entry":x["enter"],"stop":x["stop"],"target1":x["t1"],"target2":x["t2"]}
          for x in snapshot["signals"]]
    out=delivery.compute_outcomes(buys,[],data,asof,holidays)
    return out,{"complete":True,"missing_sessions":[],"signal_count":len(buys)}


def replay_report(mode,day,rows,quality,asof,symbols):
    warnings=[HINDSIGHT,"Uses Upstox candles only. Research results are not realized P&L."]
    if not quality["complete"]:
        warnings.append("Required completed candles or warm-up history are missing. No results are inferred.")
    if mode=="intraday":
        summary={"start":day.isoformat(),"end":day.isoformat(),**summarise(rows,int(quality["complete"]))}
    else:
        p=delivery.performance(rows,day)["daily"]
        summary={"start":day.isoformat(),"end":day.isoformat(),"report_days":int(quality["complete"]),**p}
        warnings.append("Delivery outcomes use only the actual subsequent sessions available so far; unresolved rows are not wins or losses.")
    name=f"upstox_backtest_{mode}_{day.isoformat()}.pdf"
    with TemporaryDirectory() as tmp:
        path=Path(tmp)/"replay.pdf"
        from xml.sax.saxutils import escape
        style=getSampleStyleSheet()
        title=f"Project Workspace | Private {mode.title()} replay"
        story=[Paragraph(title,style["Title"]),Paragraph(f"NSE session {day.isoformat()} · {len(symbols)} fixed symbols",style["Normal"]),Spacer(1,10)]
        state="Historical coverage complete for this sample." if quality["complete"] else "WAIT: insufficient historical candle coverage."
        story.append(Paragraph(state,style["Heading2"]))
        story.append(Paragraph(f"Signals: {len(rows)} | Measured: {summary.get('measured',0)}",style["Normal"]))
        story.extend(Paragraph(escape(line),style["Normal"]) for line in warnings)
        if rows:
            story.append(Spacer(1,10))
            for row in rows[:60]:
                story.append(Paragraph(escape(f"{row.get('sym','')} · {row.get('result','Unresolved')}"),style["Normal"]))
        SimpleDocTemplate(str(path),title=title).build(story)
        return {"kind":"research","scope":"backtest_"+mode,"asof":asof.isoformat(),"private_pdf":payload_pdf(path,name),
            "backtest":{"session":day.isoformat(),"hypothetical":True,"signals":len(rows),"measured":summary.get("measured",0),
                        "status":"Completed sample" if quality["complete"] else "WAIT · incomplete candles","warnings":warnings}}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("kind",choices=["learning","intraday","delivery","smoke"])
    p.add_argument("--date",type=date.fromisoformat)
    p.add_argument("--symbols",default="")
    x=p.parse_args()
    today=pd.Timestamp.now(tz="Asia/Kolkata").date()
    job=OwnerJob()
    if x.kind in ("learning","smoke"):
        job.publish(learning(job,today))
        print("Private Upstox learning report published.")
    if x.kind=="learning":
        return
    import json, re
    holidays=json.loads((ROOT/"calendar_dates.json").read_text())
    asof=delivery.latest_session(pd.Timestamp.now(tz="Asia/Kolkata"),holidays)
    day=x.date or (date(2026,12,14) if x.kind=="smoke" else None)
    if not day or day>asof or not session_status(day,holidays)[0]:
        p.error("Choose a completed, verified NSE session.")
    symbols=["RELIANCE","INFY","TCS"] if x.kind=="smoke" else list(dict.fromkeys(s.strip().upper() for s in x.symbols.split(",") if s.strip()))
    if not 1<=len(symbols)<=20 or any(not re.fullmatch(r"[A-Z0-9&._-]{1,22}",s) for s in symbols):
        p.error("Provide 1–20 fixed NSE stock symbols.")
    feed=Client("owner-bridge-placeholder-unused",reader=job.read)
    keys=feed.instruments()
    for mode in ("intraday","delivery") if x.kind=="smoke" else (x.kind,):
        try:
            if mode=="intraday":
                rows,quality=replay_intraday(feed,symbols,keys,day)
            else:
                rows,quality=replay_delivery(feed,symbols,keys,day,asof,holidays)
        except FeedError:
            rows,quality=[],{"complete":False}
        job.publish(replay_report(mode,day,rows,quality,today,symbols))
        print(mode,"research file published; complete coverage:",quality["complete"])


if __name__=="__main__":
    main()
