"""Owner workflow regressions. Tests use artificial clocks, books and candles."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd
import provider_extra as extra
import provider_owner_job as transport
from provider_data import FeedError, Instruments
from provider_owner_report import intraday_outcome
from test_provider_owner_scan import DAY, HOLIDAYS, KEYS, Market, scan, stamp


def at(clock):
    return stamp(str(DAY)+' '+clock)


class Reliability(unittest.TestCase):
    def test_startup_recovers_audit_and_opening(self):
        now=[at('09:20:15')]
        records=[]
        class Feed(Market):
            def instruments(self):
                return KEYS
        class Job:
            news=None
            calls=0
            def state(self,mode):
                self.calls+=1
                if self.calls==1:
                    raise FeedError("brief interruption")
                return {}
            def publish(self,result):
                records.append(deepcopy(result))
                now[0]=at('09:20:45' if len(records)==1 else '14:31')
        job=Job()
        def delay(seconds):
            now[0]+=pd.Timedelta(seconds=seconds)
        with TemporaryDirectory() as tmp,redirect_stdout(StringIO()):
            scan.watch_intraday(job,Path(tmp)/'snapshot.json',Feed,list(KEYS),HOLIDAYS,clock=lambda:now[0],delay=delay)
        self.assertEqual(job.calls,2)
        self.assertEqual(records[-1]['events'][0]['days'][str(DAY)],{'560':'ok'})
        self.assertEqual(records[-1]['candle_end'],at('09:20').isoformat())

    def test_unavailable_ledger_blocks_untracked_signals(self):
        now=[at('09:20:15')]
        records=[]
        class Job:
            def state(self,mode):
                raise FeedError('outage')
            def publish(self,r):
                records.append(r)
                now[0]=at('14:31')
        with TemporaryDirectory() as tmp,redirect_stdout(StringIO()),self.assertRaises(FeedError):
            scan.watch_intraday(Job(),Path(tmp)/'snapshot.json',Market,list(KEYS),HOLIDAYS,clock=lambda:now[0],delay=lambda _:None)
        self.assertEqual(records[0]['status'],'WAIT')
        self.assertNotIn('events',records[0])
        self.assertEqual(records[0]['signals'],[])

    def test_whole_day_and_quote_outage(self):
        now=[at('09:19:55')]
        records=[]
        class Feed(Market):
            def instruments(self):
                return KEYS
        class Job:
            news=None
            _post=True
            def state(self,mode):
                return {}
            def publish(self,r):
                records.append(deepcopy(r))
        def scan_slot(client,universe,keys,t,holidays,**kw):
            boundary=t.floor('5min')
            now[0]=boundary+pd.Timedelta(seconds=100)
            return dict(mode='intraday',status='DO NOT BUY',time_ist=t.isoformat(),candle_end=boundary.isoformat(),
                        signals=[],metrics=dict(received=270,active=[dict(symbol='RELIANCE')]))
        def delay(s):
            now[0]+=pd.Timedelta(seconds=s)
        with TemporaryDirectory() as tmp,redirect_stdout(StringIO()),patch.object(scan,'intraday_pass',side_effect=scan_slot), \
             patch.object(extra,'supplemental',side_effect=[FeedError('missing')]+[{'status':'Partial data'}]*60) as optional:
            scan.watch_intraday(Job(),Path(tmp)/'snapshot.json',Feed,list(KEYS),HOLIDAYS,clock=lambda:now[0],delay=delay)
        self.assertEqual(optional.call_count,60)
        self.assertEqual(len(records),126)
        self.assertEqual(records[-1]['events'][0]['days'][str(DAY)],{str(i):'ok' for i in range(560,871,5)})
        self.assertEqual(records[-1]['candle_end'],at('14:30').isoformat())

    def test_publication_spacing_and_one_retry(self):
        job=object.__new__(transport.OwnerJob)
        job._last_result=None
        with patch.object(transport,'monotonic',return_value=0),patch.object(transport,'sleep') as wait, \
             patch.object(job,'_post',side_effect=[None,FeedError('HTTP 503'),None]) as send:
            job.publish(dict(mode='delivery'))
            job.publish(dict(mode='delivery'))
        self.assertEqual(send.call_count,3)
        self.assertEqual([c.args[0] for c in wait.call_args_list],[1.1,2.0])

    def test_never_retry_access_denials_or_stale_snapshots(self):
        for err,mode in [('HTTP 403','delivery'),('HTTP 503','intraday')]:
            job=object.__new__(transport.OwnerJob)
            job._last_result=None
            with patch.object(transport,'sleep'),patch.object(job,'_post',side_effect=FeedError(err)) as send,self.assertRaises(FeedError):
                job.publish(dict(mode=mode,candle_end='2000-01-01T10:00:00+05:30'))
            self.assertEqual(send.call_count,1)

    def test_options_use_candle_time_despite_quote_error(self):
        keys=Instruments(KEYS)
        keys.expiries=['2026-12-22']
        class Job:
            def _post(self,path,args,expect):
                if args['resource']=='quotes':
                    raise FeedError('HTTP 502')
                option=dict(market_data=dict(oi=50))
                return dict(status='success',data=[dict(expiry=keys.expiries[0],put_options=option,call_options=option)])
        r=extra.supplemental(Job(),keys,list(keys),at('10:01:45'),True)
        self.assertEqual(r['options']['pcr'],1)
        self.assertEqual(r['status'],'Partial data')
        self.assertNotIn('options',extra.supplemental(Job(),keys,list(keys),at('10:06'),True))

    def test_optional_feed_pauses_after_rate_limit(self):
        calls=[]
        class Job:
            def _post(self,path,args,expect):
                calls.append(args['resource'])
                raise FeedError('Upstox rate limit')
        with patch.object(extra,'sleep'):
            r=extra.supplemental(Job(),KEYS,list(KEYS),at('16:00'),False)
        self.assertTrue(r['paused'])
        self.assertEqual(calls,['quotes'])

    def test_summary_is_separate_from_delivery_replay_flag(self):
        members={str(i):dict(series='BE' if i else 'EQ',name='Dummy') for i in range(100)}
        # Exercise the real 100+ name enrichment without I/O in the mocked data feed.
        keys={s:KEYS['RELIANCE'] for s in members}
        with patch.object(extra,'safe_replay',return_value={'groups':{},'start':None,'end':None}):
            result=scan.delivery_pass(Market(),members,keys,at('16:30'),HOLIDAYS,{})
        self.assertNotEqual(result['status'],'WAIT')
        self.assertNotIn('replay',result)
        self.assertIn('historical_sample',result)
        json.dumps(result,allow_nan=False)

    def test_full_bars_after_ack_and_noon_peak(self):
        rows=pd.DataFrame([[100,101,99,100,50]]*75,index=pd.date_range(at('09:15'),periods=75,freq='5min'),columns=scan.COLUMNS)
        signal=dict(symbol='EXAMPLE',entry=100,stop=97,target1=105,target2=110,time_ist=at('09:24:59'))
        rows.loc[at('09:25'),'high']=150
        rows.loc[at('11:55'),'high']=104
        rows.loc[at('12:00'),'high']=108
        result=intraday_outcome(signal,rows,DAY,at('09:25:01'))
        self.assertEqual((result['noon_peak'],result['peak'],result['p12']['price']),(104,108,100))
        self.assertEqual(result['result'],'Target 1 hit')
        self.assertIsNone(intraday_outcome(signal,rows,DAY,at('12:00:01'))['noon_peak'])
        self.assertIsNone(intraday_outcome(signal,rows.iloc[:-1],DAY)['peak'])

    def test_known_open_precedes_an_ambiguous_bar(self):
        rows=pd.DataFrame([[100,101,99,100,50]]*75,index=pd.date_range(at('09:15'),periods=75,freq='5min'),columns=scan.COLUMNS)
        signal=dict(symbol='EXAMPLE',entry=100,stop=97,target1=105,target2=110,time_ist=at('09:20:10'))
        for opening,text in [(96,'Stop hit'),(111,'Target 2 hit'),(100,'order unknown')]:
            rows.loc[at('10:00')]=[opening,112,95,101,50]
            self.assertIn(text,intraday_outcome(signal,rows,DAY)['result'])

    def test_watchdog_waits_for_storage_but_never_promotes_late_receipts(self):
        from provider_verify import confirmed
        from unittest.mock import Mock
        def state(status):
            return dict(events=[dict(type='OWNER_AUDIT',days={str(DAY):{'560':status}})])
        job=Mock()
        job.state.side_effect=[FeedError('HTTP 502'),{},state('ok')]
        pauses=[]
        self.assertTrue(confirmed(job,at('09:24'),True,pauses.append))
        self.assertEqual(pauses,[10,20])
        job.state.side_effect=[state('late')]*3
        self.assertFalse(confirmed(job,at('09:24'),True,pauses.append))
        job.state.side_effect=[FeedError('HTTP 403')]
        with self.assertRaises(FeedError):
            confirmed(job,at('09:24'),True,pauses.append)

    def test_delivery_wait_identifies_insufficient_history_without_a_score(self):
        class Recent(Market):
            def candles(self,key,*args):
                rows=super().candles(key,*args)
                return rows[-70:] if key==KEYS['RELIANCE'] else rows
        members={k:dict(series='EQ',name=k) for k in ['RELIANCE','TEST1','TEST2','TEST3','TEST4','TEST5']}
        keys={k:KEYS.get(k,k) for k in members}
        result=scan.delivery_pass(Recent(),members,keys,at('16:30'),HOLIDAYS,{})
        self.assertNotEqual(result['status'],'WAIT')
        row=next(r for r in result['lookup'] if r['symbol']=='RELIANCE')
        self.assertEqual(row['status'],'WAIT')
        self.assertIn('70 of 250',row['reason'])
        self.assertNotIn('score',row)

    def test_wait_explains_stale_and_missing_bars(self):
        dates=pd.bdate_range(end=at('00:00'),periods=30)
        frame=pd.DataFrame([[100,102,98,101,500]]*30,index=dates,columns=scan.COLUMNS)
        def explain(bars,keys=KEYS):
            return scan.delivery_wait_reason('RELIANCE',{'RELIANCE':bars},keys,DAY,HOLIDAYS)
        self.assertIn('instrument',explain(frame,{}))
        self.assertIn('No usable',explain(None))
        self.assertIn('2026-12-15',explain(frame.iloc[:-1]))
        self.assertIn('2026-12-15',explain(frame.drop(dates[-2])))
