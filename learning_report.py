"""Walk-forward research only. Never changes the scanner, signals, or orders."""
from __future__ import annotations
import argparse, csv, json, math, re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MIN_DAYS, MIN_ROWS, TEST_DAYS = 20, 60, 5
MIN_VALIDATION_ROWS, MIN_FOLDS = 30, 2
PERCENTILES = (.50, .65, .75)
BASE_COST, STRESS_COST = 30, 60
LABELS = {
    "intraday": ({"Target 1 hit", "Target 2 hit", "T1 hit, then stop"}, {"Open"}),
    "delivery": ({"Target 1 hit", "Target 2 hit", "Target 1 then stop"}, {"Neither target nor stop"}),
}

@dataclass(frozen=True)
class Example:
    day: date
    known: date
    score: float
    gross_bp: float
    target_first: bool
    symbol: str = ''

def number(v):
    if isinstance(v, bool):
        raise ValueError("Invalid numeric value")
    x = float(v)
    if not math.isfinite(x):
        raise ValueError("Non-finite input")
    return x

def json_rows(path):
    if not path.is_file():
        return []
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or any(not isinstance(x, dict) for x in rows):
        raise ValueError("Invalid history")
    return rows

def example(row, mode, day, score, asof):
    targets, flat = LABELS[mode]
    result = row.get("result")
    expected = "neither" if result in flat else "resolved"
    if row.get("status") != expected or result not in (targets | flat | {"Stop hit"}):
        return None
    try:
        if mode == "delivery":
            exit_day = date.fromisoformat(row.get("last_session"))
            known = date.fromisoformat(row.get("price_hit", {}).get("maturity_session"))
            if not day < exit_day <= known <= asof:
                return None
        else:
            known = day
            if day > asof:
                return None
        score, entry, stop, target = map(number, (score, row["entry"], row["stop"],
                                                row["t1" if mode == "intraday" else "target1"]))
        if not 0 < stop < entry < target or not 0 <= score <= 1000:
            return None
        if result in targets:
            exit_at = target   # All exits use a first-target-only research model.
        elif result == "Stop hit":
            exit_at = stop
        elif mode == "delivery":
            exit_at = number(row["last_price"])
            if int(row["sessions_elapsed"]) != int(row["horizon_sessions"]) or not stop < exit_at < target:
                return None
        else:
            closing = row["p330"]
            if closing.get("kind") != "ok" or closing.get("asof") or row.get("missing_candles") != 0:
                return None
            exit_at = number(closing["price"])
            if not stop < exit_at < target:
                return None
        symbol = row.get("sym") or row.get("symbol") or ""
        if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9&_.-]{1,22}", symbol):
            symbol = ""
        return Example(day, known, score, (exit_at / entry - 1) * 10000, result in targets, symbol)
    except (KeyError, ValueError, TypeError, OverflowError, AttributeError):
        return None

def load(root, mode, asof):
    source = []
    if mode == "intraday":
        for path in sorted((root/"reports").glob("outcomes_????-??-??.json")):
            day = date.fromisoformat(path.stem.removeprefix("outcomes_"))
            if day <= asof:
                for row in json_rows(path):
                    source.append((day, row.get("sym"), row, row.get("score")))
    else:
        history = root/"delivery_signal_history.csv"
        scores = {}
        if history.is_file():
            with history.open(encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    k = (r.get("session"), r.get("symbol"))
                    scores[k] = r.get("score") if k not in scores else None
        for row in json_rows(root/"delivery_outcomes.json"):
            try:
                day = date.fromisoformat(row["session"])
            except (KeyError, TypeError, ValueError):
                continue
            sym = row.get("sym") or row.get("symbol")
            if day <= asof:
                source.append((day, sym, row, scores.get((day.isoformat(), sym))))
    counts = Counter((d, s) for d, s, _, _ in source if isinstance(s, str))
    data = [x for d, s, r, score in source if isinstance(s,str) and re.fullmatch(r"[A-Z0-9&_.-]+",s)
            and counts[d,s] == 1 and (x := example(r, mode, d, score, asof)) is not None]
    return data, len(source)

def at_percentile(rows, p):
    scores = sorted(x.score for x in rows)
    return scores[math.ceil(p * len(scores)) - 1]

def summarize(pairs, cost):
    days = defaultdict(list)
    filled, hits = [], 0
    for x, take in pairs:
        net = (x.gross_bp - cost) if take else 0.
        days[x.day].append(net)
        if take:
            filled.append(net)
            hits += int(x.target_first)
    curve = top = worst = 0.
    daily = [mean(days[d]) for d in sorted(days)]
    for point in daily:
        curve += point
        top = max(top, curve)
        worst = max(worst, top - curve)
    return {"taken": len(filled), "day_bp": mean(daily) if daily else 0.,
            "trade_bp": mean(filled) if filled else None, "drawdown": worst,
            "hit": hits/len(filled) if filled else None}

def choose(train, cost):
    base = summarize([(x, True) for x in train], cost)["day_bp"]
    alternatives = [(base, float("-inf"), 0.)]
    for p in PERCENTILES:
        threshold = at_percentile(train,p)
        pairs = [(x,x.score >= threshold) for x in train]
        n = sum(take for _,take in pairs)
        if len(train)*.20 <= n <= len(train)*.85:
            alternatives.append((summarize(pairs,cost)["day_bp"],threshold,p))
    value, threshold, p = max(alternatives,key=lambda r:(r[0],-r[2]))
    return (threshold,p) if value > base else (float("-inf"),0.)

def walk(rows, asof, cost):
    days = sorted({r.day for r in rows})
    folds, compared = [], []
    for i in range(MIN_DAYS,len(days)-TEST_DAYS+1,TEST_DAYS):
        block = days[i:i+TEST_DAYS]
        train = [r for r in rows if r.day < block[0] and r.known < block[0]]
        if len(train)<MIN_ROWS or len({r.day for r in train})<MIN_DAYS:
            continue
        # Delivery labels are loaded only after their full 20-session window.
        test = [(r,False) for r in rows if block[0] <= r.day <= block[-1]]
        cutoff,p = choose(train,cost)
        candidate = [(r,r.score >= cutoff) for r,_ in test]
        baseline = [(r,True) for r,_ in test]
        delta = summarize(candidate,cost)["day_bp"]-summarize(baseline,cost)["day_bp"]
        folds.append({"start":block[0], "end":block[-1], "p":p, "delta":delta,
                      "training_matured":max(r.known for r in train)})
        compared.extend(candidate)
    base = [(r, True) for r,_ in compared]
    return {"folds":folds,"rows":len(compared),"base":summarize(base,cost),
            "filtered":summarize(compared,cost),"stress_base":summarize(base,cost*2),
            "stress_filtered":summarize(compared,cost*2)}

def evaluate(rows, total, asof, cost):
    result = walk(rows,asof,cost)
    eligible=len(rows)/total if total else 0.
    b, c, f = result["base"],result["filtered"],result["folds"]
    if eligible<.70 or len(f)<MIN_FOLDS or result["rows"]<MIN_VALIDATION_ROWS:
        status = "Collecting evidence"
    elif (c["taken"] >= 15 and c["taken"] < result["rows"]
          and c["day_bp"]>max(0.,b["day_bp"]) and c["drawdown"]<=b["drawdown"] and
          result["stress_filtered"]["day_bp"] > max(0.,result["stress_base"]["day_bp"]) and
          sum(x["delta"]>0 for x in f)>=max(2,math.ceil(len(f)*.6))):
        status = "Candidate for paper testing"
    else:
        status = "Keep current rules"
    return {"status":status,"eligible":len(rows),"total":total,"coverage":eligible,**result}

def external_context(histories, asof, cost, loader=None):
    from context_review import context_bundle, study
    days, events = context_bundle(asof, histories, loader, Path(__file__).resolve().parent/"calendar_dates.json")
    result={mode:study(rows,days,events,asof,cost,choose,summarize)
            for mode,(rows,_total) in histories.items()}
    return {"modes":result,"rates":events,"days":len(days)}

def pdf(path, reports, asof, cost, context=None):
    from reportlab.lib.colors import HexColor
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    styles=getSampleStyleSheet()
    styles.add(ParagraphStyle("Note", parent=styles["BodyText"], textColor=HexColor("#35475a"),fontSize=9))
    def p(x,style="BodyText"): return Paragraph(x,styles[style])
    story=[p("Project Workspace | Learning report","Title"),p(f"Through {asof:%d %b %Y} IST · Research only. Live rules are unchanged.","Note")]
    def val(x): return "—" if x is None else f"{x:.1f}"
    for name,result in reports.items():
        total=result["rows"]
        story += [Spacer(1,9),p(f"{name.title()} · {result['status']}","Heading2"),
                  p(f"{result['eligible']} of {result['total']} logged BUYs usable. {total} validation signals across {len(result['folds'])} complete blocks.","Note")]
        if not total:
            story.append(p("Not enough completed history for a forward comparison."))
            continue
        table=[["Validation measure","All eligible BUYs","Learned score filter"]]
        base,cand=result["base"], result["filtered"]
        for key,label in [("taken","Signals taken"),("day_bp","Net basis points per signal-day"),("trade_bp","Net basis points per taken signal"),("drawdown","Worst cumulative research drawdown (bp)"),("hit","First target before stop (%)")]:
            if key=="hit":
                a,b=(val(x[key]*100) if x[key] is not None else "—" for x in (base,cand))
            else: a,b=(val(x[key]) for x in (base,cand))
            table.append([label,a,b])
        table.append([f"Net bp/day at {cost*2:g} bp costs",val(result["stress_base"]["day_bp"]),val(result["stress_filtered"]["day_bp"])])
        t=Table(table,colWidths=[250,105,115],hAlign="LEFT")
        t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),HexColor("#142848")),("TEXTCOLOR",(0,0),(-1,0),HexColor("#ffffff")),("VALIGN",(0,0),(-1,-1),"TOP"),("ROWBACKGROUNDS",(0,1),(-1,-1),[HexColor("#eef4fa"),HexColor("#ffffff")])]))
        story.append(t)
    if context is not None:
        from xml.sax.saxutils import escape, quoteattr
        story.extend([Spacer(1,12),p("External market checks | research only","Heading2"),
                      p(f"Independent NSE end-of-day archive: {context['days']} verified sessions loaded. Top gainers and traded value use equity listings with at least INR 10 crore daily turnover.","Note")])
        modes=context["modes"]
        for mode, result in modes.items():
            matched=result["context_matches"]
            compared=result["validation_rows"]
            delta=result["net_gain_bp"]
            suffix=f" Net difference: {delta:+.1f} basis points per signal-day." if delta is not None else ""
            story.append(p(f"{mode.title()}: {result['status']}. {matched} measured outcomes joined to prior market context; {compared} matched validation signals.{suffix}","Note"))
            overlap=result["measured_leader_overlap"]
            if overlap is not None:
                story.append(p(f"Post-close diagnostic: {overlap} of the session's top gainers overlapped the {result['measured_day_count']} measured signals. This is not a count of all missed trades.","Note"))
        first=next(iter(modes.values()),{})
        stats=first.get("stats")
        if stats:
            story.append(p(f"Latest verified session: {first['latest_day']}; {stats['advances']} advances and {stats['declines']} declines in {len(stats['rows'])} liquid listings.","Note"))
            for key,title in (("gainers","Top gainers by close change"),("active","Leaders by traded value")):
                data=", ".join(f"{escape(ticker)} ({stats['rows'][ticker][0]:+.2f}%)" for ticker in stats[key][:5])
                if data: story.append(p(f"{title}: {data}","Note"))
            indices=stats.get("indices",{})
            if "Nifty 50" in indices:
                story.append(p(f"Official Nifty 50 close change: {indices['Nifty 50']:+.2f}%.","Note"))
                sectors=[(n,v) for n,v in indices.items() if n not in ("Nifty 50","Nifty 500")]
                shown=", ".join(f"{escape(n)} {v:+.2f}%" for n,v in sorted(sectors,key=lambda x:-x[1])[:3])
                if shown: story.append(p(f"Highest daily sector index moves: {shown}.","Note"))
            else:
                story.append(p("Official index closes unavailable for the latest listed session.","Note"))
        rates=context["rates"]
        for stamp,bank,bp,label,url in rates["events"][-4:]:
            story.append(p(f'<a href={quoteattr(url)}>{escape(bank)} official statement</a>: {escape(label)}',"Note"))
        if rates["end"]:
            story.append(p(f"Verified rate log through {rates['end'].astimezone(IST):%d %b %Y %H:%M} IST. Unknown periods are not treated as a hold.","Note"))
        story.append(p("Only information available before 09:15 IST can affect a simulated entry. Same-day gainers are review-only. The added filters compete against the same score-only baseline on later sessions; they never change live BUY rules.","Note"))
    story.extend([Spacer(1,12),p(f"Method: each five-cohort block uses only earlier outcomes that were already known. Delivery waits for its full 20-session window. Assumed round-trip costs: {cost:g} bp, with a {2*cost:g} bp stress test. One basis point is 0.01%.","Note"),
       p("The simulation exits at first target, stop, or final marked close. It assumes fills at research levels; gaps, real fills, taxes, capital overlap and position sizing can change results. Skipped signals count as zero in the per-day comparison. This is not a portfolio backtest.","Note"),
       p("This learner compares filters on already logged BUYs. It cannot discover stocks the scanner never logged. The original +2% and +5% price-hit benchmarks are separate and unchanged. Nothing is promoted automatically.","Note")])
    path.parent.mkdir(parents=True,exist_ok=True)
    SimpleDocTemplate(str(path),title="Project Workspace learning report",author="Project Workspace").build(story)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--root",type=Path,default=Path("."))
    ap.add_argument("--pdf",type=Path,required=True)
    ap.add_argument("--as-of",type=date.fromisoformat,default=datetime.now(IST).date())
    ap.add_argument("--cost-bp",type=float,default=BASE_COST)
    args=ap.parse_args()
    if not math.isfinite(args.cost_bp) or not 0 <= args.cost_bp <= 10000:
        ap.error("Cost must be a finite non-negative number of basis points")
    histories={mode:load(args.root,mode,args.as_of) for mode in LABELS}
    reports={mode:evaluate(rows,total,args.as_of,args.cost_bp)
             for mode,(rows,total) in histories.items()}
    pdf(args.pdf,reports,args.as_of,args.cost_bp,external_context(histories,args.as_of,args.cost_bp))

if __name__=="__main__":
    main()
