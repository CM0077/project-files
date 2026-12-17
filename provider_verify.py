"""Check private publication health without logging prices, symbols or credentials."""
import json
from datetime import timedelta
from pathlib import Path
import sys
from time import sleep

import pandas as pd

from session_calendar import session_status
from provider_audit import audit_event, receipt_counts
from provider_data import Client, FeedError
from provider_owner_job import OwnerJob


def due_session(now, opening):
    """Use the latest elapsed weekday check in IST, even after a midnight delay."""
    local = now.tz_convert("Asia/Kolkata")
    deadline = local.normalize() + pd.Timedelta(hours=9 if opening else 14,
                                               minutes=24 if opening else 38)
    if local < deadline:
        deadline -= pd.Timedelta(days=1)
    while deadline.weekday() >= 5:
        deadline -= pd.Timedelta(days=1)
    return deadline


def verify(state, now, opening):
    event = audit_event(state.get("events", []))
    counts = receipt_counts(event, now.date(), opening)
    return counts["timely"] == sum(counts.values())


def summary(state, session, opening=False):
    counts = receipt_counts(audit_event(state.get("events", [])), session, opening)
    return (f"{session} IST: {counts['timely']}/{sum(counts.values())} on time, "
            f"{counts['late']} late, {counts['wait']} WAIT, "
            f"{counts['missing']} unconfirmed.")


def confirmed(job, now, opening, delay=sleep, report=None):
    """Allow a newly persisted receipt to propagate, keeping the original deadline."""
    last = None
    for pause in (0, 10, 20):
        if pause:
            delay(pause)
        try:
            last = job.state("intraday")
        except FeedError as exc:
            if any(x in str(exc).lower() for x in ("token", "authorization", "403", "rate limit")):
                raise
            continue
        if verify(last, now, opening):
            if report:
                report(summary(last, now.date(), opening))
            return True
    if report:
        report(summary(last, now.date(), opening) if last is not None
               else f"{now.date()} IST: private receipt storage unavailable.")
    return False


def release_check(job, now, holidays):
    """Read the last completed report inventory. Never publish or replay a scan."""
    from extended_review import latest_session
    session = latest_session(now, holidays)
    if not session_status(session, holidays)[0]:
        raise FeedError("Calendar requires verification.")
    missing = []
    for mode in ("intraday", "delivery"):
        state = job.state(mode)
        if mode == "intraday":
            print(summary(state, session))
            if not verify(state, pd.Timestamp(session), False):
                print("::warning::Previous session has incomplete receipt coverage.")
        if f"upstox_{mode}_{session}.pdf" not in state.get("report_files", []):
            missing.append(mode)
    if missing:
        raise FeedError(f"{session} missing report receipts: {', '.join(missing)}")
    print(f"{session} IST: both private report receipts verified.")
    # Avoid competing with the active scanner for candle quota.
    if now.hour < 8 or now.hour >= 18:
        client = Client("owner-bridge-placeholder-unused", reader=job.read)
        key = "NSE_INDEX|Nifty 50"
        def stamps(label, unit, interval, *dates):
            rows = client.candles(key, unit, interval, *dates)
            times = [pd.Timestamp(row[0]).tz_convert("Asia/Kolkata") for row in rows]
            latest = times[-1].date() if times else "no data"
            print(f"Upstox {label}: {len(times)} validated bars, latest date {latest}.")
            return {t.strftime("%H:%M") for t in times if t.date() == session
                    and not (t.second or t.microsecond or t.nanosecond)}

        # A missing daily archive entry is independent of the 5-minute feed.
        # Test both, including all 75 timestamps used by the intraday scanner.
        dates = (session - timedelta(days=10), session)
        required = {f"{i//60:02d}:{i%60:02d}" for i in range(555, 930, 5)}
        def series(label, unit, interval, expected=None):
            best = set()
            for source, span in (("history", dates), ("exact date", (session,session)), ("session", ())):
                try:
                    sample = stamps(f"{label} {source}", unit, interval, *span)
                except FeedError as exc:
                    if source=="exact date" and "HTTP 400" in str(exc):
                        continue
                    raise
                # Two different incomplete responses cannot establish that
                # the scanner has a complete session available.
                if expected is None:
                    if sample:
                        return sample
                else:
                    sample &= expected
                    if sample == expected:
                        return sample
                    if len(sample) > len(best):
                        best = sample
            return best
        daily = series("daily", "days", 1)
        minutes = series("5-minute", "minutes", 5, required)
        if not daily:
            print(f"::warning::No daily benchmark for {session}. Delivery requires a verified daily bar.")
        if not required <= minutes:
            print(f"::warning::{len(required & minutes)}/75 benchmark bars for {session}.")
        print(f"Report date {session}: daily verified={bool(daily)}, intraday complete={required <= minutes}.")
        if not daily or not required <= minutes:
            raise FeedError("Incomplete benchmark data for the report date. Daily and 5-minute checks must both pass.")


def main(check):
    if check not in ("open", "full", "release"):
        sys.exit("Unknown publication check.")
    now = pd.Timestamp.now(tz="Asia/Kolkata")
    holidays = json.loads(Path("calendar_dates.json").read_text())
    if check == "release":
        release_check(OwnerJob(), now, holidays)
        return
    opening = check == "open"
    target = due_session(now, opening)
    active, reason = session_status(target.date(), holidays)
    if not active:
        if "verified" in reason:
            sys.exit("Calendar requires verification.")
        print(f"{target.date()} IST: no regular session scheduled.")
        return
    if not confirmed(OwnerJob(), target, opening, report=print):
        sys.exit(f"{target.date()} IST: Upstox publications missing, late or incomplete.")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except FeedError as exc:
        sys.exit(str(exc))
