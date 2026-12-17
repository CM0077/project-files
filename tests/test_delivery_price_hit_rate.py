import unittest
from datetime import date

import pandas as pd

import dashboard
import extended_review as delivery


class DeliveryPriceHitTests(unittest.TestCase):
    def setUp(self):
        self.start = date(2026, 11, 10)
        self.row = dict(symbol="ABC", session=str(self.start), side="BUY",
                        time_ist=f"{self.start}T15:30:00+05:30",
                        entry=100, stop=97, target1=106, target2=109, horizon_sessions=20)
        dates = pd.bdate_range(self.start, periods=23, tz=delivery.scr.IST)
        self.bars = pd.DataFrame({"open": 100., "high": 105., "low": 98., "close": 101.,
                                  "volume": 1_000_000.}, index=dates)
        self.end = self.bars.index[20].date()
        self.first = self.bars.index[1].date()

    def test_strict_threshold_signal_day_and_cutoff(self):
        self.bars.iloc[0, self.bars.columns.get_loc("high")] = 120
        self.bars.iloc[21, self.bars.columns.get_loc("high")] = 125
        miss = delivery.delivery_price_hit(self.row, self.bars, self.bars.index[-1].date(), set())
        self.assertEqual(miss["status"], "miss")
        self.assertEqual(miss["maturity_session"], str(self.end))
        self.assertIsNone(miss["hit_session"])
        self.bars.iloc[1, self.bars.columns.get_loc("high")] = 105.01
        hit = delivery.delivery_price_hit(self.row, self.bars, self.first, set())
        self.assertEqual(hit["status"], "hit")
        self.assertEqual(hit["hit_session"], str(self.first))
        self.assertIsNone(hit["maturity_session"])

    def test_pending_and_missing_do_not_count_as_misses(self):
        gaps = self.bars.drop(self.bars.index[3])
        incomplete = delivery.delivery_price_hit(self.row, gaps, self.end, set())
        self.assertEqual(incomplete["status"], "unmeasured")
        self.assertEqual(incomplete["maturity_session"], str(self.end))
        before = delivery.delivery_price_hit(self.row, gaps, self.first, set())
        self.assertEqual(before["status"], "pending")
        self.assertIsNone(before["maturity_session"])

    def test_completed_window_rate_does_not_count_early_hits_yet(self):
        self.bars.iloc[1, self.bars.columns.get_loc("high")] = 105.06
        first = delivery.compute_outcomes([self.row], [], {"ABC": self.bars}, self.first, set())
        early = dashboard.delivery_entry_hit_rate([self.row], first, str(self.first))
        self.assertEqual((early["rate"], early["pending"], early["early_hits"]), (None, 1, 1))
        other = {**self.row, "symbol": "DEF"}
        flat = self.bars.assign(high=105.)
        mature = delivery.compute_outcomes([self.row, other], first, {"DEF": flat}, self.end, set())
        result = dashboard.delivery_entry_hit_rate([self.row, other], mature, str(self.end))
        self.assertEqual((result["rate"], result["pending"], result["early_hits"]), (50, 0, 0))
        self.assertEqual(result["latest"]["session"], str(self.end))

    def test_price_tracking_continues_after_a_simulated_stop(self):
        first_bar = self.bars.index[1]
        self.bars.loc[first_bar, "low"] = 96.
        first = delivery.compute_outcomes([self.row], [], {"ABC": self.bars}, self.first, set())
        self.assertEqual(first[0]["result"], "Stop hit")
        self.assertEqual(first[0]["price_hit"]["status"], "pending")
        second_bar = self.bars.index[2]
        self.bars.loc[second_bar, "high"] = 106.
        second = delivery.compute_outcomes([self.row], first, {"ABC": self.bars}, second_bar.date(), set())
        self.assertEqual(second[0]["result"], "Stop hit")
        self.assertEqual(second[0]["price_hit"]["hit_session"], str(second_bar.date()))
