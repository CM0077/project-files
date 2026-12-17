"""Time gates for automated jobs. All dates and deadlines are in IST."""
from datetime import time
import json
from pathlib import Path
import sys

import pandas as pd
from extended_review import READY_AFTER
from session_calendar import session_status
from provider_owner_job import OwnerJob


def skip_reason(mode, now, holidays, job):
    active, reason = session_status(now.date(), holidays)
    if not active:
        if "verified" in reason:
            raise ValueError(reason)
        return reason
    if mode == "intraday":
        # An overnight cron can exhaust the runner and queue the 09:12 backup.
        if not time(8, 45) <= now.time() < time(14, 31):
            return "Outside the Intraday runner window."
        return None
    if mode not in ("delivery", "close"):
        raise ValueError("Unknown report mode")
    if now.time() < (time(15, 32) if mode == "close" else READY_AFTER):
        return "Today's report is not due yet."
    strategy = "intraday" if mode == "close" else "delivery"
    if f"upstox_{strategy}_{now.date()}.pdf" in job.state(strategy).get("report_files", []):
        return "Report already published."
    return None


if __name__ == "__main__":
    now = pd.Timestamp.now(tz="Asia/Kolkata")
    holidays = json.loads(Path("calendar_dates.json").read_text())
    reason = skip_reason(sys.argv[1], now, holidays, OwnerJob())
    if reason:
        print(f"{now.date()} IST: {reason}")
        Path(sys.argv[2]).touch()
