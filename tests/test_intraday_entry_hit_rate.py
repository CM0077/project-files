from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import dashboard


def buy(day, symbol, entry=100, time="09:35", side="BUY"):
    return dict(symbol=symbol, side=side, entry=entry, time_ist=f"{day} {time}")


def outcome(symbol, peak, entry=100, time="09:35"):
    return dict(sym=symbol, entry=entry, time=time, peak=peak,
                p330={"price": 80}, result="Stop hit")


class EntryHitRateTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.reports = self.root / "reports"
        self.reports.mkdir()

    def write(self, filename, data):
        (self.reports / filename).write_text(json.dumps(data), encoding="utf-8")

    def test_more_than_two_percent_not_profit_and_exact_boundary_is_not_a_hit(self):
        day = "2026-12-14"
        rows = [buy(day, symbol) for symbol in ("HIT", "EQUAL", "ARTIFACT", "MISSING", "WRONGTIME", "BELOW")]
        rows += [buy(day, "HIT", time="10:10"), buy(day, "SELL", side="SELL")]
        self.write(f"outcomes_{day}.json", [
            outcome("HIT", 102.01), outcome("EQUAL", 102), outcome("ARTIFACT", 102.000001),
            outcome("MISSING", None), outcome("WRONGTIME", 170, time="09:40"),
            outcome("BELOW", 98), outcome("SELL", 170), outcome("ORPHAN", 140),
        ])
        s = dashboard.intraday_entry_hit_rate(self.reports, rows, datetime(2026, 12, 15, 9))
        self.assertEqual((s["hits"], s["measured"], s["unmeasured"]), (1, 4, 2))
        self.assertEqual(s["rate"], 25)
        self.assertEqual(s["threshold_pct"], 2)

    def test_completed_dates_only_and_cumulative_rate_can_fall_or_rise(self):
        a, b, c = "2026-12-14", "2026-12-15", "2026-12-16"
        self.write("entry_hit_baseline.json", {"sessions": {a: [outcome("A", 103)]}})
        self.write(f"outcomes_{b}.json", [outcome("B", 99)])
        self.write(f"outcomes_{c}.json", [outcome("C", 103), outcome("D", 104)])
        rows = [buy(a, "A"), buy(b, "B"), buy(c, "C"), buy(c, "D")]
        before = dashboard.intraday_entry_hit_rate(self.reports, rows, datetime(2026, 12, 15, 15, 29))
        after = dashboard.intraday_entry_hit_rate(self.reports, rows, datetime(2026, 12, 15, 15, 31))
        next_day = dashboard.intraday_entry_hit_rate(self.reports, rows, datetime(2026, 12, 16, 15, 31))
        self.assertEqual(before["rate"], 100)
        self.assertEqual(after["rate"], 50)
        self.assertEqual(after["latest"]["change_pp"], -50)
        self.assertEqual(next_day["rate"], 75)
        self.assertEqual(next_day["latest"]["change_pp"], 25)

    def test_official_report_replaces_seed_and_empty_day_keeps_the_rate(self):
        a, b = "2026-12-11", "2026-12-14"
        self.write("entry_hit_baseline.json", {"sessions": {a: [outcome("A", 110)]}})
        self.write(f"outcomes_{a}.json", [outcome("A", 99)])
        self.write(f"outcomes_{b}.json", [])
        (self.root / "signals_log.csv").write_text(
            f"time_ist,symbol,side,entry\n{a} 09:35,A,BUY,100\n", encoding="utf-8")
        with patch.object(dashboard, "ROOT", self.root):
            s = dashboard.intraday_entry_hit_rate(self.reports, dashboard.signal_rows(self.root / "signals_log.csv"), datetime(2026,12,16,16))
        self.assertEqual((s["hits"], s["measured"], s["sessions"], s["rate"]), (0, 1, 1, 0))
        self.assertEqual(s["latest"]["session"], b)
        self.assertIsNone(s["latest"]["rate"])
        self.assertEqual(s["latest"]["change_pp"], 0)
