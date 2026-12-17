"""Local, owner-only test: print connectivity and coverage counts, no raw prices."""
from datetime import datetime, timedelta
from getpass import getpass
from zoneinfo import ZoneInfo
from provider_data import Client, FeedError

def main():
    token = getpass("Upstox Analytics Token (hidden): ").strip()
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    try:
        feed = Client(token)
        keys = feed.instruments()
        sample = keys.get("RELIANCE")
        if not sample:
            raise FeedError("RELIANCE could not be mapped to a unique NSE equity.")
        prior = feed.candles(sample, "days", 1, today - timedelta(days=20), today - timedelta(days=1))
        if not prior:
            raise FeedError("No completed daily history was returned for the test symbol.")
        intraday = feed.check_token()
        print(f"Connected. {len(prior)} historical daily bars verified; {len(intraday)} index bars returned for the current session.")
        if not intraday:
            print("No intraday bars yet. Verify again during NSE market hours.")
    except FeedError as err:
        print(f"Not ready: {err}")
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
