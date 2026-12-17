import unittest
from datetime import time
import numpy as np
import pandas as pd

from workspace_engine import IST, add_indicators, rel_volume, signal_outcome
from extended_review import headline_mentions_company


class IndicatorAuditTests(unittest.TestCase):
    @staticmethod
    def prices(close):
        c = np.asarray(close, dtype=float)
        return pd.DataFrame({"close":c,"high":c+0.9,"low":c-0.7,"volume":100},
                            index=pd.date_range("2025-01-01", periods=len(c)))

    def test_wilder_reference_values(self):
        # Fixed values independently generated against TA-Lib, no production dependency.
        t = np.arange(90)
        c = 100 + t*.12 + np.sin(t*.62)*2 + np.cos(t*.21)*.7
        d = add_indicators(self.prices(c))
        expected = {'rsi': [(14, 57.857467061233216), (31, 63.638705661631825), (89, 51.91754363365555)], 'atr': [(14, 1.7600691572034097), (31, 1.7947411858245332), (89, 1.7494983200664769)], 'adx': [(27, 14.823886994672128), (40, 14.332837269110499), (89, 15.966820737333736)]}
        for label, cases in expected.items():
            self.assertTrue(np.isnan(d[label].iloc[0]))
            for i, value in cases:
                self.assertAlmostEqual(d[label].iloc[i], value, places=10)

    def test_no_loss_and_no_movement_are_distinct(self):
        self.assertEqual(add_indicators(self.prices(np.arange(40)+100)).rsi.iloc[-1],100)
        flat=add_indicators(self.prices(np.full(40,100)))
        self.assertEqual(flat.rsi.iloc[-1],0)  # TA-Lib flat convention
        self.assertEqual(flat.adx.iloc[-1],0)

    def test_relative_volume_ignores_incomplete_baseline(self):
        days = pd.bdate_range(end="2026-12-14",periods=12)
        parts = []
        for i, day in enumerate(days):
            index = pd.date_range(day.strftime("%F")+" 09:15",periods=4,freq="5min",tz=IST)
            if i==0: index=index.delete(2)
            parts.append(pd.DataFrame({"day":index.date,"volume":1 if i==0 else 200 if i==11 else 100},index=index))
        raw = pd.concat(parts)
        self.assertAlmostEqual(rel_volume(raw,days[-1].date(),time(9,30)),2)
        self.assertIsNone(rel_volume(raw.drop(raw.index[-2]),days[-1].date(),time(9,30)))
        self.assertIsNone(rel_volume(pd.concat(parts[2:]),days[-1].date(),time(9,30)))

    def test_signal_seconds_exclude_the_already_started_bar(self):
        index = pd.date_range("2026-12-14 09:35",periods=3,freq="5min",tz=IST)
        bars = pd.DataFrame({"high":[170,105,105],"low":[99,91,88]},index=index)
        self.assertEqual(signal_outcome(bars,index[0].date(),"09:35",90,110,120,time(9,50)),"Target 2 hit")
        self.assertEqual(signal_outcome(bars,index[0].date(),"09:35:21",90,110,120,time(9,50)),"Stop hit")
        self.assertEqual(signal_outcome(bars.drop(index[1]),index[0].date(),"09:35",90,110,120,time(9,50)),"No data")

    def test_news_must_match_the_company(self):
        name="Sun Pharmaceutical Industries Limited"
        self.assertTrue(headline_mentions_company("Sun Pharma posts results","SUNPHARMA",name))
        self.assertTrue(headline_mentions_company("SUNPHARMA gains","SUNPHARMA",name))
        self.assertFalse(headline_mentions_company("Perimeter Group Soars 13% on S&P inclusion","SUNPHARMA",name))
