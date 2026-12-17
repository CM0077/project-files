import unittest
from types import SimpleNamespace
from unittest.mock import patch
import pandas as pd
import workspace_engine as s


class EarlyOpeningTests(unittest.TestCase):
    def setUp(self):
        prev = list(pd.bdate_range(end="2026-12-11",periods=12))
        times = [pd.Timestamp(d.date(),tz=s.IST)+pd.Timedelta(hours=9,minutes=15) for d in prev]
        times += [pd.Timestamp("2026-12-14 09:15:00",tz=s.IST)]
        self.frame=pd.DataFrame({"open":99.5,"close":99.8,"low":99.4,"high":100.,"volume":100.},index=times)
        self.frame.iloc[-1]=[100.0,101.0,99.95,101.15,220.]
        self.open_at = self.frame.index[-1]
        self.early_at = self.open_at+s.CANDLE

    def indicators(self, raw):
        return raw.assign(day=raw.index.date,vwap=100.3,ema9=100.5,ema20=99.,ema50=98.,rsi=63.,adx=28.,atr=1.2,macd_hist=.05)

    def test_real_early_condition_on_first_completed_candle(self):
        with patch.object(s,"add_indicators",side_effect=self.indicators):
            self.assertIsNone(s.evaluate("ABC",self.frame,self.early_at-pd.Timedelta(seconds=1),{"BUY"}))
            row=s.evaluate("ABC",self.frame,self.early_at,{"BUY"})
            self.assertEqual(row["setup"],s.EARLY_SETUP)
            self.assertEqual(row["side"],"BUY")
            self.assertLess(row["stop"],row["enter"])
            self.assertGreater(row["t2"],row["t1"])
            self.assertIsNone(s.evaluate("ABC",self.frame,self.early_at,{"SELL"}))
            self.assertIsNone(s.evaluate("ABC",self.frame,self.early_at+s.CANDLE,{"BUY"}))

    def test_main_market_filter_still_required_early(self):
        with patch.object(s,"add_indicators",side_effect=self.indicators),patch.object(s,"market_bias",return_value="NEUTRAL"):
            _, signals=s.scan({"ABC":self.frame},["ABC"],self.early_at,None,True,10)
            self.assertEqual(signals,[])

    def test_weak_open_or_low_volume_is_not_early_buy(self):
        with patch.object(s,"add_indicators",side_effect=self.indicators):
            weak=self.frame.copy();weak.loc[self.open_at,"close"]=100.42
            self.assertIsNone(s.evaluate("ABC",weak,self.early_at,{"BUY"}))
            thin=self.frame.copy();thin.loc[self.open_at,"volume"]=110.
            self.assertIsNone(s.evaluate("ABC",thin,self.early_at,{"BUY"}))

    def test_confirmed_setup_after_935_skips_early_tag(self):
        frame=self.frame.copy()
        for i in range(1,4):
            frame.loc[self.open_at+i*s.CANDLE]=[100.7,101.1 if i<3 else 101.55,100.6,101.2 if i<3 else 101.7,230.]
        with patch.object(s,"add_indicators",side_effect=self.indicators),patch.object(s,"rel_volume",return_value=2.):
            result=s.evaluate("ABC",frame,self.open_at+4*s.CANDLE,{"BUY"})
        self.assertEqual(result["setup"],s.ORB_SETUP)
