from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd
import provider_owner_scan as scan

DAY = date(2026,12,16)
HOLIDAYS={"2026-12-25":"Christmas"}
KEYS={"RELIANCE":"NSE_EQ|INE002A01018"}

def stamp(s):
    return pd.Timestamp(s,tz="Asia/Kolkata")

class Market:
    def __init__(self, *, stale=False, missing=False):
        self.stale=stale
        self.missing=missing
        self.calls=[]

    def candles(self,key,unit,interval,start=None,end=None):
        self.calls.append((key,unit,interval,start,end))
        if unit=="days":
            dates=scan.delivery.trading_days(start,end,HOLIDAYS)
            if self.missing and key!=scan.NIFTY:
                dates=[]
            return [(stamp(str(d)),120-i/10,121-i/10,119-i/10,120-i/10,5_000_000)
                    for i,d in enumerate(dates)]
        if start is None:
            times=["09:15","09:20","09:25","09:30"] if not self.stale else ["09:15","09:20"]
            return [(stamp(f"{DAY} {t}"), 108,111,107,110,1_500_000) for t in times]
        prior=scan.delivery.trading_days(start,end,HOLIDAYS)
        return [(stamp(f"{d} {t}"),100+i/10,101+i/10,99+i/10,100+i/10,200_000)
                for i,d in enumerate(prior)
                for t in ([f"{m//60:02d}:{m%60:02d}" for m in range(555,930,5)]
                          if d==prior[-1] else ["09:15","09:20","09:25","09:30","15:25"])]


class OwnerScanTests(unittest.TestCase):
    def test_preopen_and_holiday_do_not_fetch_candles(self):
        market=Market()
        for now in ["2026-12-16 09:19","2026-12-25 09:35"]:
            result=scan.intraday_pass(market,list(KEYS),KEYS,stamp(now),HOLIDAYS)
            self.assertEqual(result["status"],"WAIT")
        self.assertFalse(market.calls)

    def test_opening_exact_completed_candle(self):
        market=Market()
        with patch.object(scan.intra,'market_bias',return_value='LONG'), \
             patch.object(scan.intra,'evaluate',return_value={'sym':'RELIANCE','score':82,'side':'BUY'}) as ev:
            result=scan.intraday_pass(market,list(KEYS),KEYS,stamp("2026-12-16 09:21"),HOLIDAYS)
        self.assertEqual(result["status"],"BUY")
        self.assertEqual(result["candle_end"],"2026-12-16T09:20:00+05:30")
        self.assertEqual(ev.call_args.args[1].index[-1],stamp("2026-12-16 09:15"))
        self.assertTrue(all(c[1:3]==("minutes",5) for c in market.calls))

    def test_missing_latest_index_candle_is_wait_not_no_buy(self):
        result=scan.intraday_pass(Market(stale=True),list(KEYS),KEYS,stamp("2026-12-16 09:36"),HOLIDAYS)
        self.assertEqual(result["status"],"WAIT")
        self.assertEqual(result["signals"],[])

    def test_slow_scan_never_emits_old_signal(self):
        result=scan.intraday_pass(Market(),list(KEYS),KEYS,stamp("2026-12-16 09:21"),HOLIDAYS,
                                  clock=lambda: stamp("2026-12-16 09:26"))
        self.assertEqual(result["status"],"WAIT")
        self.assertIn("missed",result["metrics"]["reason"])

    def test_actual_delivery_rules_and_source(self):
        market=Market()
        result=scan.delivery_pass(market,{"RELIANCE":{"name":"Reliance","series":"EQ"}},
                                  KEYS,stamp("2026-12-16 16:40"),HOLIDAYS)
        self.assertEqual(result["status"],"DO NOT BUY")
        self.assertEqual(result["lookup"][0]["symbol"],"RELIANCE")
        self.assertEqual(result["metrics"]["received"],1)
        self.assertEqual(result["data_source"],scan.SOURCE)
        self.assertTrue(all(c[1:3]==("days",1) and c[-1]==DAY for c in market.calls))

    def test_delivery_coverage_failure_no_buy(self):
        result=scan.delivery_pass(Market(missing=True),{"RELIANCE":{"name":"Reliance","series":"EQ"}},
                                  KEYS,stamp("2026-12-16 16:40"),HOLIDAYS)
        self.assertEqual(result["status"],"WAIT")
        self.assertEqual(result["signals"],[])

    def test_shortlist_caps_at_both_phases(self):
        names=[str(i) for i in range(500)]
        for clock,cap in (("09:20",60),("09:35",270),("14:30",270)):
            res=scan.intraday_pass(Market(),names,{},stamp("2026-12-16 "+clock),HOLIDAYS)
            self.assertEqual(res["metrics"]["universe"],cap)

    def test_market_loop_cadence(self):
        self.assertEqual(scan.next_slot(stamp("2026-12-16 09:14")),stamp("2026-12-16 09:20:08"))
        self.assertEqual(scan.next_slot(stamp("2026-12-16 09:20:09")),stamp("2026-12-16 09:25:08"))
        self.assertIsNone(scan.next_slot(stamp("2026-12-16 14:31")))

    def test_session_only_caches_completed_history(self):
        actual=Market()
        f=scan.SessionHistory(actual)
        f.candles(scan.NIFTY,"minutes",5); f.candles(scan.NIFTY,"minutes",5)
        f.candles(scan.NIFTY,"minutes",5,date(2026,12,12),date(2026,12,15))
        f.candles(scan.NIFTY,"minutes",5,date(2026,12,12),date(2026,12,15))
        self.assertEqual(len(actual.calls),3)

    def test_warmup_only_loads_completed_history_and_respects_cutoff(self):
        actual=Market()
        f=scan.SessionHistory(actual)
        cutoff=stamp("2026-12-16 09:19:30")
        scan.warm_history(f, list(KEYS), KEYS, DAY, cutoff, lambda: cutoff)
        self.assertFalse(actual.calls)
        scan.warm_history(f, list(KEYS), KEYS, DAY, cutoff, lambda: stamp("2026-12-16 09:14"))
        self.assertEqual(len(actual.calls), 11)
        self.assertTrue(all(c[-1]==date(2026,12,15) for c in actual.calls))
        scan.completed_history(f, KEYS["RELIANCE"], DAY)
        self.assertEqual(len(actual.calls), 11)
        f.candles(KEYS["RELIANCE"],"minutes",5)
        self.assertIsNone(actual.calls[-1][-1])

    def test_valid_empty_history_stays_missing_without_crash_or_retry(self):
        with patch.object(Market, "candles", return_value=[]) as reader:
            f=scan.SessionHistory(Market())
            self.assertEqual(scan.completed_history(f, scan.NIFTY, DAY), [])
            self.assertEqual(scan.completed_history(f, scan.NIFTY, DAY), [])
            self.assertEqual(reader.call_count, 1)

    def test_market_loop_uses_warm_cache_and_preserves_first_slot(self):
        now=[stamp("2026-12-16 09:14")]
        market=Market()
        market.instruments=lambda: KEYS
        def delay(seconds):
            now[0]+=pd.Timedelta(seconds=seconds)
        reports=[]
        def capture(job, mode, path, result):
            reports.append(result)
            now[0]=stamp("2026-12-16 14:31")
        with patch.object(scan, "publish_result", side_effect=capture), \
             patch.object(scan.intra,"market_bias",return_value="NEUTRAL"):
            scan.watch_intraday(None,None,lambda:market,list(KEYS),HOLIDAYS,clock=lambda:now[0],delay=delay)
        self.assertEqual(len(reports),1)
        self.assertEqual(reports[0]["time_ist"],"2026-12-16T09:20:08+05:30")
        self.assertEqual(reports[0]["status"],"DO NOT BUY")
        self.assertTrue(all(c[-1]==date(2026,12,15) for c in market.calls[:11]))
        self.assertTrue(all(c[-1] is None for c in market.calls[11:]))

    def test_scan_that_overruns_in_optional_work_still_fails_closed(self):
        times=iter([stamp("2026-12-16 09:21")]*11+[stamp("2026-12-16 09:26")])
        with patch.object(scan.intra,"market_bias",return_value="NEUTRAL"):
            result=scan.intraday_pass(Market(),list(KEYS),KEYS,stamp("2026-12-16 09:21"),
                                     HOLIDAYS,clock=lambda:next(times))
        self.assertEqual(result["status"],"WAIT")
        self.assertIn("missed",result["metrics"]["reason"])

    def test_never_write_in_checkout(self):
        with self.assertRaises(ValueError):
            scan.write_private(scan.ROOT/"public_result.json",{})
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"owner.json"
            scan.write_private(path,{"ok":True})
            self.assertEqual(path.read_text(),'{"ok":true}')
            self.assertEqual(path.stat().st_mode & 0o077,0)
