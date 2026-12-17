import unittest
import pandas as pd
import provider_audit as a
from provider_data import equity_map
from test_provider_owner_scan import Market,KEYS,DAY,HOLIDAYS,stamp,scan
from unittest.mock import patch
import json


class AuditTests(unittest.TestCase):
    def test_bearish_scan_guard(self):
        with patch.object(scan.intra,'market_bias',return_value='SHORT'):
            r=scan.intraday_pass(Market(),list(KEYS),KEYS,stamp('2026-12-16 09:35'),HOLIDAYS)
        self.assertEqual(r['signals'],[])
        self.assertIn('Nifty short',r['technical_rows'][0]['reason'])
        json.dumps(r,allow_nan=False)

    def test_watch_any_trend(self):
        now=stamp('2026-12-16 09:35')
        data=pd.DataFrame(dict(close=[90.,100,101,102,103],high=[91,101,102,103,104],
             low=[89,99,100,101,102],open=[90,99,100,101,102],vwap=99,ema9=100,ema20=99,ema50=98,
             atr=2,adx=30,rsi=60,macd_hist=.1),
             index=[stamp('2026-12-15 15:25'),*pd.date_range('2026-12-16 09:15',periods=4,freq='5min',tz=a.s.IST)])
        data['day']=data.index.date
        with patch.object(a.s,'add_indicators',side_effect=lambda x:x):
            for bias in ('LONG','SHORT','NEUTRAL'):
                row,w=a.technical('ABC',data,now,bias,2,-1)
                self.assertGreater(w['edge'],1)
                self.assertFalse(row['test'])
            data.loc[data.index[-1],'close']=103.5
            self.assertTrue(a.technical('ABC',data,now,'SHORT',3,-1)[0]['test'])

    def test_paper(self):
        d=pd.DataFrame([[100,110,80,101,25],[100,103,99,102,25],[100,105,98,103,22]],
          index=pd.date_range('2026-12-16 09:20',periods=3,tz=a.s.IST,freq='5min'),columns=scan.COLUMNS)
        sig=dict(entry=100,stop=95,target1=104,time_ist='2026-12-16 09:20:08')
        def run():return a.paper(sig,d,'intraday',DAY,HOLIDAYS)
        self.assertEqual(run()['first'],'target')
        self.assertLess(run()['net'],4)
        d.iloc[2,2]=94
        self.assertEqual(run()['state'],'ambiguous')
        d.iloc[2,0]=94
        self.assertEqual(run()['first'],'stop gap')
        d=d.drop(d.index[1])
        self.assertEqual(run()['state'],'missing')
        d.index=[stamp('2026-12-17'),stamp('2026-12-18')]
        self.assertEqual(a.paper(sig,d,'delivery',stamp('2026-12-17').date(),HOLIDAYS)['state'],'ambiguous')

    def test_receipts(self):
        now=stamp('2026-12-16 09:20')
        event=a.audit([],now,HOLIDAYS)
        r=dict(status='DO NOT BUY',signals=[],metrics={'received':60},candle_end=now.isoformat())
        self.assertEqual(a.acknowledge(event,now,r,now+pd.Timedelta(minutes=4)),'late')
        self.assertEqual(a.acknowledge(event,now,r,now+pd.Timedelta(seconds=90)),'ok')
        self.assertEqual(a.acknowledge(event,now,dict(r,status='WAIT'),now),'WAIT')
        self.assertEqual(a.audit([event],now+pd.Timedelta(days=1),HOLIDAYS)['streak'],0)
        event['days'][str(DAY)]={str(i):'ok' for i in range(560,871,5)}
        self.assertEqual(a.audit([event],now+pd.Timedelta(days=1),HOLIDAYS)['streak'],1)

    def test_future_only(self):
        rows=[dict(sym='TEST'+str(i),session=str(d.date()),score=i,paper=dict(state='closed',version=a.VERSION,net=i,pct=i,ended=d.isoformat()))
              for d in pd.bdate_range('2026-02-01',periods=40) for i in (-2,0,2)]
        self.assertIn('manual review',a.evidence(rows,'delivery',str(DAY))['stage'])
        rows[-1]['paper']['pct']=-200
        self.assertIn('retain',a.evidence(rows,'delivery',str(DAY))['stage'])
        self.assertNotIn('validation',a.evidence(rows[:60],'intraday',str(DAY)))

    def test_tick(self):
        keys=equity_map([dict(trading_symbol='TEST',instrument_key=list(KEYS.values())[0],
                              segment='NSE_EQ',instrument_type='EQ',tick_size=10)])
        row=dict(sym='TEST',enter=1050.05,stop=1000,t1=1100,t2=1150)
        a.align_levels([row],keys)
        self.assertEqual(row['enter'],1050.1)

    def test_independent_watchdog(self):
        from provider_verify import verify
        now=stamp('2026-12-16 09:24')
        self.assertFalse(verify({},now,True))
        state={'events':[dict(type='OWNER_AUDIT',days={str(DAY):{'560':'ok'}})]}
        self.assertTrue(verify(state,now,True))
        self.assertFalse(verify(state,now,False))

    def test_close_separates_candidates_and_records_costs(self):
        import base64
        now=stamp('2026-12-16 15:35')
        record=a.audit([],now,HOLIDAYS)
        record['fills']={'RELIANCE':str(DAY)+' 09:20:10'}
        trial=dict(sym='RELIANCE',time_ist=str(DAY)+' 09:20:10',bias='SHORT',entry=109,stop=105,target1=110)
        record['trials']={'RELIANCE':trial}
        signal=dict(trial,symbol='RELIANCE',side='BUY',target2=112,session=str(DAY),score=83)
        prior=dict(events=[record],dashboard_history=[signal])
        result=scan.closing_pass(Market(),KEYS,now,HOLIDAYS,prior)
        self.assertEqual(len(result['outcomes']),1)
        self.assertEqual(result['outcomes'][0]['paper']['first'],'target')
        self.assertEqual(result['paper_summary']['shadow']['SHORT']['closed'],1)
        self.assertTrue(base64.b64decode(result['private_pdf']['base64']).startswith(b'%PDF'))
        json.dumps(result,allow_nan=False)

    def test_delivery_and_private_report(self):
        now=stamp('2026-12-16 16:30')
        signal=dict(symbol='RELIANCE',side='BUY',time_ist='2026-12-15 16:10:00',session='2026-12-15',
                    entry=80,stop=65,target1=90,target2=100,score=85)
        prior=dict(dashboard_history=[signal])
        r=scan.delivery_pass(Market(),{'RELIANCE':dict(series='EQ',name='Reliance')},KEYS,now,HOLIDAYS,prior)
        self.assertEqual(r['paper_summary']['count'],1)
        self.assertIn('paper',r['outcomes'][0])
        self.assertIn('private_pdf',scan.report_status(r,None,None,'delivery'))

    def test_automated_open_receipt_after_publish(self):
        from copy import deepcopy
        from pathlib import Path
        from tempfile import TemporaryDirectory
        now=[stamp('2026-12-16 09:19:55')]
        received=[]
        class Feed(Market):
            def instruments(self):return KEYS
        class Job:
            news=None
            def state(self,mode):return {}
            def publish(self,r):
                received.append(deepcopy(r))
                now[0]=stamp('2026-12-16 09:20:45' if len(received)==1 else '2026-12-16 14:31')
        def delay(seconds):now[0]+=pd.Timedelta(seconds=seconds)
        with TemporaryDirectory() as folder:
            scan.watch_intraday(Job(),Path(folder)/'out.json',Feed,list(KEYS),HOLIDAYS,clock=lambda:now[0],delay=delay)
        self.assertEqual(received[0]['events'][0]['days'][str(DAY)],{})
        self.assertEqual(received[1]['events'][0]['days'][str(DAY)],{'560':'ok'})
        self.assertEqual(received[1]['candle_end'],str(DAY)+'T09:20:00+05:30')

    def test_restart_preloads_without_using_a_partial_candle(self):
        now=[stamp('2026-12-16 10:51:20')]
        feed=Market()
        feed.instruments=lambda:KEYS
        def delay(seconds):now[0]+=pd.Timedelta(seconds=seconds)
        def capture(*args):
            self.assertEqual(now[0],stamp('2026-12-16 10:55:08'))
            now[0]=stamp('2026-12-16 14:31')
        with patch.object(scan,'publish_result',side_effect=capture) as dispatch:
            scan.watch_intraday(None,None,lambda:feed,list(KEYS),HOLIDAYS,clock=lambda:now[0],delay=delay)
        self.assertEqual(dispatch.call_count,1)
        self.assertTrue(all(call[-1] is not None for call in feed.calls[:11]))
        self.assertIsNone(feed.calls[11][-1])
