from datetime import date, time
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

import backtest
import performance
import report

DAY = date(2026, 12, 11)
PREV = date(2026, 12, 10)
IST = "Asia/Kolkata"


class ReportTests(unittest.TestCase):
    def setUp(self):
        ix = report.session_index(PREV, time(9, 15), time(15, 30)).append(
            report.session_index(DAY, time(9, 15), time(15, 30)))
        self.df = pd.DataFrame({"open": 100., "high": 101., "low": 99., "close": 100., "volume": 150.}, index=ix)
        self.buys = pd.DataFrame([{"symbol": "A&B", "time_ist": "2026-12-11 09:35", "entry": 100.,
                                   "stop": 98., "target1": 104., "target2": 106.}])

    def ts(self, at):
        return pd.Timestamp(f"{DAY} {at}", tz=IST)

    def rows(self, df=None, *, available_at=None):
        return report.build_rows(self.buys, {"A&B": self.df if df is None else df}, DAY,
                                 available_at=available_at if available_at is not None else self.ts("16:00"))

    def test_post_signal_and_ambiguous_stop_first(self):
        self.df.loc[self.ts("09:30"), "high"] = 108.
        self.df.loc[self.ts("09:40"), ["high", "low"]] = [106., 97.]
        row, = self.rows()
        self.assertEqual(row["result"], "Stop hit")
        self.assertEqual(row["status"], "resolved")
        self.assertEqual(row["p330"]["asof"], "")
        self.assertEqual(report.build_rows(self.buys, {"A&B": self.df}, DAY, available_at=self.ts("10:00"))[0]["status"],
                         "pending")

    def test_missing_and_stale_data_do_not_get_win_rate(self):
        self.df.loc[self.ts("09:40"), "high"] = 109.
        row, = self.rows(self.df.drop([self.ts("10:05"), self.ts("15:25")]))
        self.assertEqual(row["p330"]["asof"], "15:25")
        self.assertEqual(row["missing_candles"], 2)
        self.assertEqual(row["status"], "missing")
        self.assertIsNone(performance.summarise([row])["target_hit_rate"])

    def test_false_breakout_and_fixture_pdfs(self):
        row, = self.rows()
        self.assertTrue(row["false_breakout"])
        self.assertEqual(row["status"], "neither")
        self.assertEqual(performance.summarise([row])["target_hit_rate"], 0)
        with TemporaryDirectory() as d:
            p = Path(d) / "daily.pdf"
            report.build_pdf([row], DAY, p)
            self.assertEqual(p.read_bytes()[:4], b"%PDF")
            p = Path(d) / "weekly.pdf"
            performance.build_summary_pdf(p, "Test report", {"start": str(DAY), "end": str(DAY),
                                          **performance.summarise([row])}, [row])
            self.assertEqual(p.read_bytes()[:4], b"%PDF")

    def test_replay_passes_only_completed_candles_to_strategy(self):
        def scan(data, symbols, now, *other):
            self.assertIn("A&B", symbols)
            self.assertTrue(all(frame.index[-1] + backtest.scr.CANDLE <= now for frame in data.values()))
            return "LONG", [{"sym": "A&B", "side": "BUY", "enter": 100., "stop": 98., "t1": 104., "t2": 106.}]

        with patch.object(backtest.scr, "scan", side_effect=scan):
            rows, quality = backtest.run_session({"A&B": self.df, "NIFTY": self.df}, ["A&B"], DAY)
        self.assertTrue(quality["complete"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["time"], "09:20:00")

    def test_replay_requires_full_session_and_preceding_history(self):
        rows, quality = backtest.run_session({"A&B": self.df.loc[str(DAY)], "NIFTY": self.df}, ["A&B"], DAY)
        self.assertEqual(rows, [])
        self.assertEqual(quality["missing_warmup"], ["A&B"])
        self.assertFalse(quality["complete"])

    def test_older_and_missing_signal_logs_not_counted_as_losses(self):
        with TemporaryDirectory() as td:
            log = Path(td) / "signals.csv"
            log.write_text("time_ist,symbol,side\n2026-12-11 09:35,A,BUY\n2026-12-11 10:35,B,BUY\n")
            history = {DAY: [{"sym": "A", "time": "09:35", "result": "Target 2 hit"}]}
            performance.include_logged_without_report(history, log)
            result = performance.summarise(history[DAY])
            self.assertEqual(result["signals"], 2)
            self.assertEqual(result["unverified"], 1)
            self.assertEqual(result["missing"], 1)
            self.assertIsNone(result["target_hit_rate"])


if __name__ == "__main__":
    unittest.main()
