from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import numpy as np
import pandas as pd

import extended_review as delivery

DAY = date(2026, 12, 14)
NOW = pd.Timestamp("2026-12-14 17:00", tz=delivery.scr.IST)


def series():
    idx = pd.bdate_range(end=pd.Timestamp(DAY), periods=310, tz=delivery.scr.IST)
    close = np.arange(len(idx)) * .45 + 200.
    frame = pd.DataFrame(dict(open=close, high=close+1., low=close-1., close=close, volume=2_000_000.), index=idx)
    frame.loc[idx[-1], "close"] += 1.4
    frame.loc[idx[-1], "high"] += 1.8
    frame.loc[idx[-1], "volume"] *= 2
    return frame


class DeliveryTests(unittest.TestCase):
    def test_complete_session_gate_and_holiday(self):
        before = pd.Timestamp("2026-12-14 15:49", tz=delivery.scr.IST)
        self.assertEqual(delivery.latest_session(before, set()), date(2026, 12, 11))
        self.assertEqual(delivery.latest_session(NOW, {str(DAY)}), date(2026, 12, 11))
        self.assertEqual(delivery.latest_session(NOW, set()), DAY)

    def test_weekly_ignores_unfinished_week(self):
        frame = series()
        week = delivery.weekly_trend(frame, DAY)
        frame.iloc[-1, frame.columns.get_loc("close")] = 50
        self.assertEqual(delivery.weekly_trend(frame, DAY), week)

    def test_stock_requires_all_conditions_and_prior_volume(self):
        d = series()
        indicators = d.assign(atr=2., rsi=60., adx=24., macd_hist=1.)
        with patch.object(delivery.scr, "add_indicators", return_value=indicators):
            state, row = delivery.evaluate("AAA", d, DAY, set(), "BULLISH")
            self.assertEqual(state, "buy")
            self.assertEqual(row["rvol"], 2.0)
            self.assertTrue(all(row["checklist"].values()))
            self.assertLess(row["stop"], row["enter"])
            self.assertEqual(delivery.evaluate("AAA", d, DAY, set(), "NEUTRAL")[0], "watch")
        later = pd.concat([d, d.iloc[[-1]].set_axis([d.index[-1] + pd.Timedelta(days=1)])])
        self.assertEqual(len(delivery.validate(later, DAY)), len(d))

    def test_feed_gap_wait_suppresses_buy(self):
        stock = series()
        with patch.object(delivery.scr, "add_indicators", return_value=stock.assign(
                atr=2., rsi=61., adx=22., macd_hist=1.)):
            snap = delivery.scan(["A", "B"], ["A", "B"], {"A": stock}, stock, DAY, set(), NOW,
                                 liquidity_received=2, source="fixture")
        self.assertEqual(snap["status"], "WAIT")
        self.assertFalse(snap["signals"])
        self.assertEqual(snap["metrics"]["received"], 1)

    def test_outcomes_skip_entry_and_stops_win_same_day(self):
        stock = series()
        # Target was crossed on entry day, before an alert could be acted upon.
        stock.loc[pd.Timestamp("2026-12-11", tz=delivery.scr.IST), "high"] = 365.
        stock.loc[stock.index[-1], ["high", "low"]] = [365., 325.]
        h = dict(symbol="A", session="2026-12-11", time_ist="2026-12-11T15:30:00+05:30",
                 entry=340, stop=330, target1=350, target2=360, horizon_sessions=20)
        result = delivery.forward(h, stock, DAY, set())
        self.assertEqual(result["result"], "Stop hit")
        self.assertEqual(result["sessions_elapsed"], 1)
        self.assertIsNone(result["target1_date"])
        self.assertEqual(result["stop_date"], "2026-12-14")
        gap = delivery.forward(h, stock.iloc[:-1], DAY, set())
        self.assertEqual(gap["status"], "missing")
        stats = delivery.performance([gap], DAY)
        self.assertIsNone(stats["monthly"]["target_hit_rate"])

    def test_history_dedup_and_valid_wait_pdf(self):
        stock = series()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(delivery.scr, "add_indicators", return_value=stock.assign(
                    atr=2., rsi=61., adx=22., macd_hist=1.)):
                snap = delivery.scan(["A"], ["A"], {"A": stock}, stock, DAY, set(), NOW,
                                     liquidity_received=1, source="fixture")
            self.assertEqual(snap["status"], "BUY")
            log = root / "history.csv"
            first = delivery.update_history(log, [], snap)
            delivery.update_history(log, first, snap)
            self.assertEqual(len(delivery.read_history(log)), 1)
            snap = delivery.scan(["A"], ["A"], {}, None, DAY, set(), NOW, liquidity_received=0, source="fixture")
            delivery.build_pdf(snap, [], {}, root / "daily.pdf")
            self.assertTrue((root / "daily.pdf").read_bytes().startswith(b"%PDF"))

    def test_event_milestones_are_deduplicated_across_report_days(self):
        snap = {"session":"2026-12-14", "status":"DO NOT BUY", "time_ist":NOW.isoformat(),
                "metrics":{"reason":"No qualifiers"}, "signals":[], "watches":[], "report":"reports/out.pdf"}
        outcome = {"session":"2026-12-01", "sym":"A", "target1_date":"2026-12-14",
                   "target2_date": None, "stop_date": None}
        earlier = delivery.make_events([], snap, [outcome])
        rollover = delivery.make_events(earlier, {**snap,"session":"2026-12-15"}, [outcome])
        self.assertEqual(sum(e["type"] == "TARGET_1" for e in rollover), 1)


if __name__ == "__main__":
    unittest.main()
