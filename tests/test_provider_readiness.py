"""Synthetic feed failures and independently checkable research evidence."""
from unittest import TestCase
from unittest.mock import Mock
import json
import pandas as pd

from test_provider_owner_scan import DAY, HOLIDAYS, KEYS, Market, scan, stamp

PREVIOUS=stamp('2026-12-15').date()


class Readiness(TestCase):
    def setUp(self):
        self.now=stamp('2026-12-16 09:35:08')
        self.pauses=[]

    def delay(self,s):
        self.pauses.append(s)
        self.now+=pd.Timedelta(seconds=s)

    def scan(self,market,delay=None):
        return scan.intraday_pass(scan.SessionHistory(market,PREVIOUS), list(KEYS),KEYS,
                                  self.now,HOLIDAYS,clock=lambda:self.now,retry_delay=delay or self.delay)

    def warm(self,market):
        self.now=stamp('2026-12-16 09:00:00')
        client=scan.SessionHistory(market,PREVIOUS)
        scan.warm_history(client,list(KEYS),KEYS,DAY,stamp('2026-12-16 09:19:32'),
                          lambda:self.now,delay=self.delay)
        return client

    def test_archive_gap_recovery_precedes_equities(self):
        market=Market()
        read=market.candles
        def lag(*args):
            rows=read(*args)
            return rows[:-38]+rows[-37:] if len(market.calls)==1 else rows
        market.candles=lag
        client=self.warm(market)
        self.assertEqual(len(self.pauses),1)
        self.assertEqual([x[0] for x in market.calls[:2]],[scan.NIFTY]*2)
        self.assertEqual(len(market.calls),12)
        self.assertLess(self.now,stamp('2026-12-16 09:19:32'))
        scan.completed_history(client,scan.NIFTY,DAY)
        self.assertEqual(len(market.calls),12)

    def test_permanent_lag_does_not_fan_out_or_miss_open(self):
        market=Mock()
        market.candles.return_value=[]
        self.warm(market)
        self.assertEqual(market.candles.call_count,5)
        self.assertTrue(all(c.args[0]==scan.NIFTY for c in market.candles.call_args_list))
        self.assertLess(self.now,stamp('2026-12-16 09:19:32'))

    def test_partial_close_rejected_even_on_expected_date(self):
        market=Market()
        read=market.candles
        def partial(*args):
            rows=read(*args)
            return rows[:-1] if len(args)>3 and args[0]!=scan.NIFTY else rows
        market.candles=partial
        result=self.scan(market)
        self.assertEqual(result['status'],'WAIT')
        self.assertEqual(result['metrics']['received'],0)
        self.assertFalse(self.pauses)

    def test_retry_benchmark_only_for_temporary_read_or_lag(self):
        for first in ([],scan.FeedError('HTTP 503'),scan.FeedError('transport failure')):
            self.setUp()
            market=Market()
            read=market.candles
            def recover(*args):
                if not self.pauses:
                    if isinstance(first,Exception):
                        raise first
                    return first
                return read(*args)
            market.candles=recover
            result=self.scan(market)
            self.assertNotEqual(result['status'],'WAIT')
            self.assertEqual(self.pauses,[12])
            self.assertEqual(sum(x[0]==KEYS['RELIANCE'] and x[-1] is None for x in market.calls),1)

    def test_retry_never_runs_past_cutoff(self):
        market=Mock()
        market.candles.return_value=[]
        result=self.scan(market,lambda _:self.delay(301))
        self.assertEqual(result['status'],'WAIT')
        self.assertEqual(market.candles.call_count,1)
        self.now=stamp('2026-12-16 09:35:31')
        self.assertEqual(self.scan(market)['status'],'WAIT')
        self.assertEqual(market.candles.call_count,2)

    def test_no_retry_for_auth_throttle_or_quota(self):
        for err in ('HTTP 401','HTTP 403','HTTP 429','rate limit','budget','token'):
            market=Mock()
            market.candles.side_effect=scan.FeedError(err)
            self.warm(market)
            self.now=stamp('2026-12-16 09:35:08')
            with self.assertRaises(scan.FeedError):
                self.scan(market)
            self.assertEqual(market.candles.call_count,2)
            self.assertEqual(self.pauses,[])

    def test_same_fills_doubled_costs_and_dated_evidence(self):
        p=dict(version='owner-v1',state='closed',net=.1,pct=.1,fill=100,exit=100.3,ended=str(DAY))
        r=dict(sym='ABC',session=str(DAY),score=77,paper=p)
        rows=[r,dict(r,sym=' abc '),dict(r,sym='B',paper=dict(p,ended='2026-12-17')),
              dict(r,sym='C',paper=dict(p,ended='2026-12-15')),
              dict(r,sym='D',paper=dict(p,net=float('inf'))),
              dict(r,sym='E',paper=dict(p,pct=float('nan'))),
              dict(r,sym='F',paper=dict(p,exit=None)),dict(r,sym=None),None,dict(paper=[])]
        summary=scan.qa.evidence(rows,'intraday',str(DAY))
        report=scan.insights.evidence(rows,str(DAY))
        self.assertEqual(summary['closed'],2)
        self.assertEqual(report['closed'],2)
        self.assertEqual(report['risk']['n'],2)
        self.assertEqual(report['costs']['n'],1)
        self.assertEqual(report['costs']['days'],1)
        self.assertEqual(report['costs']['mean'],.1)
        self.assertLess(report['costs']['doubled'],0)
        self.assertEqual(report['costs']['positive'],0)
        self.assertNotIn('model',report)
        json.dumps([summary,report],allow_nan=False)

    def test_recover_delayed_equities_without_reloading_the_whole_list(self):
        market=Mock()
        market.candles.return_value=[]
        client=scan.SessionHistory(market,PREVIOUS,clock=lambda:self.now)
        symbols=[f'SYNTH{i}' for i in range(15)]
        def check():
            return [bool(scan.completed_history(client,k,DAY)) for k in symbols]
        for _ in range(3):
            self.assertFalse(any(check()))
        self.assertEqual(market.candles.call_count,30)
        self.delay(15*60)
        market.candles.return_value=scan.completed_history(Market(),KEYS['RELIANCE'],DAY)
        self.assertEqual(sum(check()),10)
        self.assertEqual(sum(check()),10)
        self.assertEqual(market.candles.call_count,40)
        self.delay(5*60)
        self.assertTrue(all(check()))
        self.delay(40*60)
        self.assertTrue(all(check()))
        self.assertEqual(market.candles.call_count,45)

    def test_optional_feeds_yield_to_receipt_deadline(self):
        market=Market()
        late=stamp('2026-12-16 09:37:15')
        report=scan.intraday_pass(market,list(KEYS),KEYS,self.now,HOLIDAYS,clock=lambda:late)
        self.assertNotEqual(report['status'],'WAIT')
        self.assertEqual(set(report['indices']),{'nifty'})
        self.assertEqual(len(market.calls),4)

    def test_single_date_replaces_incomplete_day_and_preserves_earlier_history(self):
        source=Market()
        full=scan.completed_history(source,scan.NIFTY,DAY)
        reader=Mock()
        reader.candles.side_effect=[full[:-1],full[-75:]]
        cache=scan.SessionHistory(reader,PREVIOUS)
        self.assertFalse(scan.history_ready(scan.completed_history(cache,scan.NIFTY,DAY),PREVIOUS,scan.NIFTY))
        self.assertEqual(scan.completed_history(cache,scan.NIFTY,DAY),full)
        self.assertEqual(reader.candles.call_args.args[-2:],(PREVIOUS,PREVIOUS))
        self.assertEqual(scan.completed_history(cache,scan.NIFTY,DAY),full)
        self.assertEqual(reader.candles.call_count,2)

    def test_single_day_retry_cannot_combine_partial_results(self):
        source=Market()
        full=scan.completed_history(source,scan.NIFTY,DAY)
        reader=Mock()
        reader.candles.side_effect=[full[:-1],full[-1:],full]
        cache=scan.SessionHistory(reader,PREVIOUS)
        scan.completed_history(cache,scan.NIFTY,DAY)
        self.assertFalse(scan.completed_history(cache,scan.NIFTY,DAY))
        self.assertEqual(scan.completed_history(cache,scan.NIFTY,DAY),full)
        self.assertLess(reader.candles.call_args.args[-2],PREVIOUS)
