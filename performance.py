"""Summarise recorded BUY setup outcomes separately from historical replay."""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import mean
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

TARGETS = {"Target 1 hit", "Target 2 hit", "T1 hit, then stop"}
STOPS = {"Stop hit", "T1 hit, then stop"}


def period_starts(day: date):
    return {"daily": day, "weekly": day - timedelta(days=day.weekday()),
            "monthly": day.replace(day=1), "90-day": day - timedelta(days=89),
            "180-day": day - timedelta(days=179), "365-day": day - timedelta(days=364)}


def summarise(rows: list[dict], report_days: int = 0, *, include_setups: bool = True) -> dict:
    resolved = [r for r in rows if (r.get("status") == "resolved" and r.get("result") in TARGETS | STOPS)
                or (r.get("status") == "neither" and r.get("result") == "Open")]
    counts = Counter(r["result"] for r in resolved)
    hits = sum(counts[k] for k in TARGETS)
    failed = counts["Stop hit"]
    missing = sum(r.get("status") == "missing" for r in rows)
    pending = sum(r.get("status") == "pending" for r in rows)
    unverified = len(rows) - len(resolved) - missing - pending
    moves = []
    for r in resolved:
        p = r.get("p330", {})
        x = p.get("chg")
        if p.get("kind") == "ok" and not p.get("asof") and isinstance(x, (int, float)) and math.isfinite(x):
            moves.append(x)
    false_eligible = [r["false_breakout"] for r in resolved if type(r.get("false_breakout")) is bool]
    out = {"signals": len(rows), "report_days": report_days, "outcomes": dict(counts),
           "average_close_change": mean(moves) if moves else None, "close_samples": len(moves),
           "target_hit_rate": 100 * hits / len(resolved) if resolved else None,
           "measured": len(resolved), "target_hits": hits, "stop_before_target": failed,
           "stop_touched": sum(counts[k] for k in STOPS), "neither": counts["Open"],
           "unresolved": missing + pending + unverified, "missing": missing, "pending": pending,
           "unverified": unverified, "false_breakouts": sum(false_eligible),
           "false_breakout_samples": len(false_eligible)}
    if include_setups:
        groups = defaultdict(list)
        for r in resolved:
            setup = r.get("technical", {}).get("setup")
            if setup:
                groups[setup].append(r)
        setups = [{"setup": label, **summarise(values, include_setups=False)}
                  for label, values in groups.items()]
        setups.sort(key=lambda x: (-x["target_hit_rate"], -x["measured"], x["setup"]))
        out["setups"] = setups
    return out


def load_reports(directory: Path) -> tuple[dict[date, list[dict]], list[str]]:
    history, issues = {}, []
    for p in sorted(directory.glob("outcomes_*.json")):
        try:
            day = date.fromisoformat(p.stem.removeprefix("outcomes_"))
            parsed = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(parsed, list) or any(not isinstance(r, dict) for r in parsed):
                raise ValueError("Not an array of outcome rows")
            seen = set()
            rows = []
            for r in parsed:
                key = (r.get("sym"), r.get("time"))
                if key in seen or not all(key):
                    continue
                seen.add(key)
                rows.append({**r, "date": day.isoformat()})
            history[day] = rows
        except (OSError, ValueError, TypeError) as exc:
            issues.append(p.name)
            print(f"Skipped unreadable outcome report {p.name}: {exc}")
    return history, issues



def include_logged_without_report(history: dict, log: Path) -> None:
    seen = {(day, r["sym"], r["time"]) for day, rows in history.items() for r in rows}
    if not log.exists():
        return
    with log.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if row.get("side") != "BUY" or not row.get("symbol") or not row.get("time_ist"):
                continue
            try:
                stamp = datetime.fromisoformat(row["time_ist"])
            except ValueError:
                continue
            day, sym, at = stamp.date(), row["symbol"], stamp.strftime("%H:%M:%S") if len(row["time_ist"]) > 16 else stamp.strftime("%H:%M")
            key = day, sym, at
            if key in seen:
                continue
            seen.add(key)
            history.setdefault(day, []).append({"date": day.isoformat(), "sym": sym, "time": at,
                                                "status": "missing", "result": "No outcome report"})

def write_json(path: Path, value) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, allow_nan=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def build_summary_pdf(path: Path, label: str, summary: dict, rows: list[dict], *, replay=False, warnings=()):
    styles = getSampleStyleSheet()
    story = [Paragraph(escape(label), styles["Title"]),
             Paragraph(f"{summary['start']} to {summary['end']} | {summary['signals']} BUY setups", styles["Normal"]),
             Spacer(1, 10)]
    rate = summary["target_hit_rate"]
    rate_label = "N/A" if rate is None else f"{rate:.1f}%"
    for line in (
        f"First target or better: {summary['target_hits']}/{summary['measured']} measured ({rate_label})",
        f"Stopped before a target: {summary['stop_before_target']} | Neither target nor stop: {summary['neither']}",
        f"Excluded: {summary['missing']} missing candles, {summary['pending']} not complete, "
        f"{summary['unverified']} unverified older outcomes.",
        f"False breakouts: {summary['false_breakouts']}/{summary['false_breakout_samples']} assessable. "
        "Defined as a completed post-signal close back at/below the opening-range high before T1.",
        ("Average move at exactly 15:30: unavailable" if not summary["close_samples"] else
         f"Average move at exactly 15:30: {summary['average_close_change']:+.2f}% "
         f"({summary['close_samples']} samples). Upstox end-of-continuous-session reference, not official close."),
        ("Hypothetical candle replay only; universe selection is user-supplied. No fills, costs or real returns." if replay else
         "Recorded scanner alerts measured against Upstox candles, not actual executed trades or guaranteed future results."),
    ):
        story.extend([Paragraph(escape(line), styles["Normal"]), Spacer(1, 5)])
    story.extend(Paragraph(escape(str(line)), styles["Normal"]) for line in warnings)

    def table(headings, values):
        t = LongTable([headings, *values], repeatRows=1, hAlign="LEFT")
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f3a5f")),
                               ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#edf3fa")]),
                               ("FONTSIZE", (0, 0), (-1, -1), 8)]))
        return t

    if summary.get("setups"):
        story += [Paragraph("Measured technical groups", styles["Heading2"]),
                  table(["Setup", "Measured", "Target hits", "Hit rate"],
                        [[x["setup"], x["measured"], x["target_hits"], f'{x["target_hit_rate"]:.1f}%']
                         for x in summary["setups"]]),
                  Paragraph("Small groups are descriptive, not predictions.", styles["Normal"])]
    if rows:
        for heading, selected in (
            ("Target reached", [r for r in rows if r.get("status") == "resolved" and r.get("result") in TARGETS]),
            ("Target not reached", [r for r in rows if r.get("status") == "neither" or
                                    (r.get("status") == "resolved" and r.get("result") == "Stop hit")]),
            ("Not measured", [r for r in rows if r.get("status") not in ("resolved", "neither")]),
        ):
            if selected:
                story += [Paragraph(heading, styles["Heading2"]),
                          table(["Date", "Symbol", "Time IST", "Outcome"],
                                [[str(r.get("date", "")), str(r.get("sym", "")), str(r.get("time", "")),
                                  str(r.get("result", "Unverified"))] for r in selected])]
    SimpleDocTemplate(str(path), title=label).build(story)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--date", type=date.fromisoformat, help="Reporting cut-off date in IST")
    ap.add_argument("--log", type=Path, default=Path("signals_log.csv"))
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "reports")
    args = ap.parse_args()
    root = args.out
    root.mkdir(parents=True, exist_ok=True)
    today = args.date or datetime.now(ZoneInfo("Asia/Kolkata")).date()
    history, issues = load_reports(root)
    report_dates = set(history)
    include_logged_without_report(history, args.log)
    summary = {}
    for label, start in period_starts(today).items():
        days = [day for day in history if start <= day <= today]
        rows = [row for day in days for row in history[day]]
        result = {"start": str(start), "end": str(today), **summarise(rows, sum(day in report_dates for day in days))}
        result["reports_unreadable"] = len(issues)
        summary[label] = result
        # Stable names within a calendar period; do not produce a new rolling PDF every weekday.
        stamp = start if label in ("daily", "weekly", "monthly") else "latest"
        build_summary_pdf(root / f"{label}_performance_{stamp}.pdf", f"NSE {label.title()} signal performance",
                          result, rows, warnings=[f"{len(issues)} unreadable reports excluded."] if issues else [])
    write_json(root / "performance.json", summary)


if __name__ == "__main__":
    main()
