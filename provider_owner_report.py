"""Upstox-only report and outcome helpers. No provider call or order is made here."""
import base64
from datetime import timedelta
from io import BytesIO
import math
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, LongTable, TableStyle
import workspace_engine as intra


def price(value):
    try:
        x=float(value)
        return f"{x:,.2f}" if math.isfinite(x) else "--"
    except (ValueError,TypeError):
        return "--"


def pdf(mode, session, rows, measured=(), shadow=(), *, coverage=None):
    title=f"Project Workspace | Private {mode.title()} | {session}"
    out=BytesIO()
    doc=SimpleDocTemplate(out,pagesize=landscape(A4),leftMargin=29,rightMargin=29,topMargin=28,bottomMargin=28,title=title)
    styles=getSampleStyleSheet()
    if mode=="intraday":
        header=["Stock","Time (IST)","Entry","High by noon","Session high*","15:15","15:30","Score"]
        widths=[105,85,82,105,110,85,85,60]
        data=[[r["sym"],r.get("time","--"),price(r.get("entry")),price(r.get("noon_peak")),
               price(r.get("peak")),price((r.get("p315") or {}).get("price")),
               price(r.get("end_price")),price(r.get("score"))] for r in rows]
        detail="Prices in INR. Both highs start at the first full bar after publication. *Session high runs through 15:30 IST."
    else:
        header=["Stock","Signal time (IST)","Entry (INR)","Stop","Target 1","Target 2","Score"]
        widths=[120,122,110,95,95,95,75]
        data=[[r["sym"],r.get("time","--"),price(r.get("entry")),price(r.get("stop")),
               price(r.get("t1")),price(r.get("t2")),price(r.get("score"))] for r in rows]
        detail="Daily signals follow the close. Prices are in INR. Paper outcomes start from the next session."
    story=[Paragraph(title,styles["Title"]),Paragraph(
        "Research only. "+detail+" Dashes indicate missing observations.",styles["Normal"]),Spacer(1,14)]
    partial = False
    if mode == "intraday" and coverage:
        total = sum(coverage.values())
        partial = coverage["timely"] != total
        label = "Partial coverage" if partial else "Complete coverage"
        story.append(Paragraph(
            f"{label} | {coverage['timely']}/{total} on time, {coverage['late']} late, "
            f"{coverage['wait']} WAIT, {coverage['missing']} unconfirmed.", styles["Heading3"]))
    if not data:
        note = ("No BUY was recorded. Incomplete coverage prevents a full-session conclusion."
                if partial else "No BUY signals were recorded in this completed scan.")
        story.append(Paragraph(note, styles["Normal"]))
    else:
        table=LongTable([header,*data],colWidths=widths,repeatRows=1)
        table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#183350")),
         ("TEXTCOLOR",(0,0),(-1,0),colors.white),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#edf3fa")]),
         ("ALIGN",(2,1),(-1,-1),"RIGHT"),("BOTTOMPADDING",(0,0),(-1,-1),7),("TOPPADDING",(0,0),(-1,-1),7)]))
        story.append(table)
    for label,group in (("Paper trades from BUY signals",measured),("Experimental candidates only",shadow)):
        if not group:
            continue
        story.extend([Spacer(1,15),Paragraph(label,styles["Heading2"]),
            Paragraph("One share at next full bar open. Slippage 5 bps and estimated fees 10 bps per side. "
                      "Stop, first target or time exit. Prices and net amounts in INR. Unresolved trades excluded.",styles["Normal"])])
        cells=[["Session","Symbol","First event / status","Fill","Exit","Fees","Net","Net %"]]
        for item in group:
            m=item.get("paper",{})
            cells.append([item.get("session",session),item["sym"],m.get("first",m.get("state","Unmeasured")),
                          *[price(m.get(k)) for k in ("fill","exit","fees","net","pct")]])
        paper_table=LongTable(cells,colWidths=[85,100,160,80,80,65,75,60],repeatRows=1)
        paper_table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#183350")),
            ("TEXTCOLOR",(0,0),(-1,0),colors.white),("FONTSIZE",(0,0),(-1,-1),9),
            ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#edf3fa")])]))
        story.append(paper_table)
    doc.build(story)
    return {"name":f"upstox_{mode}_{session}.pdf","base64":base64.b64encode(out.getvalue()).decode("ascii")}


def intraday_outcome(signal, frame, day, acknowledged=None):
    stamp=pd.Timestamp(signal["time_ist"])
    if stamp.tzinfo is None:
        stamp=stamp.tz_localize(intra.IST)
    else:
        stamp=stamp.tz_convert(intra.IST)
    result={"sym":signal["symbol"],"time":stamp.strftime("%H:%M:%S"),"entry":signal["entry"],
            "score":signal.get("score"),"stop":signal.get("stop"),"t1":signal.get("target1"),"peak":None,"end_price":None,"result":"Unmeasured"}
    if frame is None or frame.empty or stamp.date()!=day:
        return result
    if acknowledged:
        receipt=pd.Timestamp(acknowledged)
        receipt=receipt.tz_localize(intra.IST) if receipt.tzinfo is None else receipt.tz_convert(intra.IST)
        if receipt.date()!=day:
            return result
        stamp=max(stamp,receipt)
    close=pd.Timestamp(f"{day} 15:30",tz=intra.IST)
    rows=intra.completed_session(frame,close)
    if not rows.index.is_unique or len(rows)!=75 or intra.has_session_gaps(rows) or rows.index[-1]+intra.CANDLE!=close:
        return result
    # Use only bars whose entire window starts on/after the signal.
    post=rows.loc[rows.index>=stamp.ceil("5min")]
    if post.empty:
        return result
    before_noon=post.loc[post.index<pd.Timestamp(f"{day} 12:00",tz=intra.IST)]
    result["noon_peak"]=float(before_noon.high.max()) if not before_noon.empty else None
    result["peak"]=float(post.high.max())
    result["end_price"]=float(rows.close.iloc[-1])
    for name,hhmm in (("p12","12:00"),("p315","15:15"),("p330","15:30")):
        mark=pd.Timestamp(f"{day} {hhmm}",tz=intra.IST)-intra.CANDLE
        if mark in post.index:
            result[name]={"price":float(post.loc[mark,"close"])}
    targets=[signal.get(k) for k in ("stop","target1","target2")]
    if all(x is not None for x in targets):
        stop,t1,t2=map(float,targets)
        best="No stop or target reached"
        for row in post.itertuples():
            if row.open<=stop:
                best="T1 hit, then stop" if best=="Target 1 hit" else "Stop hit"
                break
            if row.open>=t2:
                best="Target 2 hit"
                break
            if row.open>=t1:
                best="Target 1 hit"
            if row.low<=stop and row.high>=(t2 if best=="Target 1 hit" else t1):
                best="Stop and target touched in same candle; order unknown";break
            if row.low<=stop:
                best="T1 hit, then stop" if best=="Target 1 hit" else "Stop hit";break
            if row.high>=t2:
                best="Target 2 hit";break
            if row.high>=t1:
                best="Target 1 hit"
        result["result"]=best
    return result


def hit_rate(sessions):
    total_hits=measured=missing=days=0
    latest=None
    for session,rows in sorted(sessions.items()):
        hit=count=unmeasured=0
        for row in rows:
            if row.get("peak") is None or row.get("entry") is None or row["entry"]<=0:
                unmeasured+=1
                continue
            count+=1
            hit+=round(row["peak"]*100)*100>round(row["entry"]*100)*102
        before=100*total_hits/measured if measured else None
        total_hits+=hit; measured+=count;missing+=unmeasured;days+=bool(count)
        after=100*total_hits/measured if measured else None
        latest={"session":session,"hits":hit,"measured":count,"unmeasured":unmeasured,
                "rate":100*hit/count if count else None,
                "change_pp":round(after-before,6) if before is not None and after is not None else None,
                "signals":len(rows)}
    return {"threshold_pct":2,"hits":total_hits,"measured":measured,"unmeasured":missing,"sessions":days,
            "rate":100*total_hits/measured if measured else None,"latest":latest}

def intraday_performance(sessions,day):
    starts={"daily":day,"weekly":day-timedelta(days=day.weekday()),"monthly":day.replace(day=1)}
    result={}
    for title,start in starts.items():
        batch={key:rows for key,rows in sessions.items() if start.isoformat()<=key<=day.isoformat()}
        rows=[r for v in batch.values() for r in v]
        measured=[r for r in rows if r.get("end_price") is not None and r.get("entry",0)>0]
        target=sum(x.get("result") in ("Target 1 hit","Target 2 hit","T1 hit, then stop") for x in measured)
        outcome_counts={}
        for row in rows:
            name=row["result"]
            outcome_counts[name]=outcome_counts.get(name,0)+1
        result[title]={"report_days":len(batch),"signals":len(rows),"measured":len(measured),"target_hits":target,
            "target_hit_rate":100*target/len(measured) if measured else None,
            "average_close_change":sum(100*(r["end_price"]/r["entry"]-1) for r in measured)/len(measured) if measured else None,
            "unresolved":len(rows)-len(measured),"outcomes":outcome_counts}
    return result
