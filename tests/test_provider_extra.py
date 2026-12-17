import json
import unittest
from unittest.mock import patch
from datetime import timedelta
import pandas as pd
import provider_extra as e
from test_provider_owner_scan import scan,DAY,HOLIDAYS,KEYS,stamp,Market
from provider_data import equity_map,FeedError

class Extra(unittest.TestCase):
    def test_basket(self):
        bars=pd.DataFrame({'close':[100+i%7 for i in range(70)]})
        x=e.risk([dict(sym=s,enter=100,stop=95) for s in 'AB'],{'A':bars,'B':bars})
        self.assertEqual(len(x['positions']),1)
        self.assertLessEqual(x['used'],20000)
        self.assertLessEqual(x['loss'],500)
        self.assertEqual(e.risk([],{} )['positions'],[])

    def test_book_time_and_spread(self):
        q=dict(last_price=100,timestamp='2026-12-16T10:00:00+05:30',depth=dict(
            buy=[dict(price=99,quantity=30)],sell=[dict(price=101,quantity=10)]))
        row=e.book(q,stamp('2026-12-16 10:01'),True)
        self.assertEqual((row['imbalance'],row['spread_bp']),(.5,200))
        self.assertIsNone(e.book(q,stamp('2026-12-16 10:03'),True))
        self.assertIsNone(e.book(q,stamp('2026-12-16 09:59'),True))

    def test_expiry_and_pcr(self):
        keys=equity_map([dict(segment='NSE_FO',instrument_type=t,expiry=stamp('2026-12-22 15:30').timestamp()*1000,
            instrument_key='NSE_FO|123',underlying_key=scan.NIFTY) for t in ('FUT','CE')])
        self.assertEqual(keys.futures,[('2026-12-22','NSE_FO|123')])
        rows=[dict(expiry=keys.expiries[0],call_options=dict(market_data=dict(oi=20,prev_oi=10)),
                   put_options=dict(market_data=dict(oi=30,prev_oi=50)))]
        z=e.chain(rows,keys.expiries[0])
        self.assertEqual((z['pcr'],z['put_delta']),(1.5,-20))
        self.assertFalse(e.chain(rows,'2027-01-01'))

    def test_statements(self):
        meta=dict(type='consolidated',time_period='yearly',units_in='crore')
        def cat(c,v):
            return dict(category=c,history=[dict(period='Mar 2025',value=100),dict(period='Mar 2026',value=v)])
        z=e.accounts([dict(name='ROE',company_value='12%')],
            dict(meta,income_statement=[cat('revenue',125),cat('net_profit',20)]),
            dict(meta,history=[dict(period='Mar 2026',total_asset=80,total_liability=40)]),
            dict(meta,cash_flow=[cat('operating',10)]))
        self.assertEqual([z[k] for k in ('ROE','growth','conversion','liabilities_pct')],[12,25,.5,50])

    def test_unavailable(self):
        class Job:
            def _post(self,*args):raise FeedError('offline')
        self.assertEqual(e.supplemental(Job(),KEYS,list(KEYS),stamp('2026-12-16 10:00'),True)['books'],[])
        self.assertEqual(e.bse_screen(Job(),KEYS,list(KEYS),DAY)['received'],0)

    def test_daily_replay_cuts_future(self):
        bars=scan.frame(Market().candles(scan.NIFTY,'days',1,DAY-timedelta(days=540),DAY))
        bars['close']=bars['high']=range(101,101+len(bars))
        def verify(sym,df,d,*args):
            self.assertEqual(df.index.max().date(),d)
            self.assertLess(d,DAY)
            return 'rejected',{}
        with patch.object(e.daily,'evaluate',side_effect=verify) as mocked:
            out=e.replay({'RELIANCE':bars},bars,DAY,HOLIDAYS)
        self.assertEqual(mocked.call_count,60)
        self.assertEqual(sum(x['checked'] for x in out['groups'].values()),60)
        json.dumps(out,allow_nan=False)

    def test_late_start_attempts_current_open(self):
        now=[stamp('2026-12-16 09:20:15')]
        feed=Market()
        feed.instruments=lambda:KEYS
        class Job:
            news=None
            def state(self,*a):return {}
            def publish(self,*a):now[0]=stamp('2026-12-16 14:31')
        with patch.object(scan,'warm_history') as warm,patch.object(scan,'publish_result') as publish:
            scan.watch_intraday(Job(),None,lambda:feed,list(KEYS),HOLIDAYS,clock=lambda:now[0],delay=lambda s:None)
        warm.assert_not_called()
        self.assertEqual(publish.call_args.args[-1]['candle_end'],stamp('2026-12-16 09:20').isoformat())

    def test_missing_benchmark_defers_equities(self):
        class Late(Market):
            def candles(self,*args):
                return super().candles(*args)[:-1]
        feed=Late()
        r=scan.delivery_pass(feed,{'RELIANCE':dict(series='EQ',name='Reliance')},KEYS,
                             stamp('2026-12-16 16:10'),HOLIDAYS)
        self.assertEqual((r['status'],len(feed.calls)),('WAIT',1))
        self.assertFalse(r['signals'])

    def test_mismatched_statements_cannot_be_combined(self):
        meta=dict(type='consolidated',time_period='yearly',units_in='crore')
        def cat(c,year):
            return dict(category=c,history=[dict(period='Mar '+str(year),value=100)])
        z=e.accounts([],dict(meta,income_statement=[cat('revenue',2026),cat('net_profit',2026)]),
            dict(meta,history=[dict(period='Mar 2026',total_asset=80,total_liability=40)]),
            dict(meta,cash_flow=[cat('operating',2025)]))
        self.assertFalse(z)

    def test_after_close_keeps_wait(self):
        day=stamp('2026-12-16 16:16')
        prior=dict(opening_liquidity_symbols=['RELIANCE'],opening_liquidity_session='2026-12-15')
        result=dict(status='WAIT',session='2026-12-16',metrics=dict(reason='Checks deferred'),signals=[])
        with patch.object(e,'supplemental',return_value=dict(books=[],status='Partial data')) as mock:
            e.after_close(result,prior,None,KEYS,day,HOLIDAYS)
        self.assertEqual(mock.call_args.args[2],['RELIANCE'])
        self.assertEqual(result['status'],'WAIT')
        self.assertFalse(result['signals'])
        self.assertNotIn('opening_liquidity_symbols',result)
        self.assertIn('2026-12-15',result['extras']['status'])

    def test_after_close_reference_reset(self):
        q=dict(last_price=110,timestamp='2026-12-16T16:00:00+05:30',
               ohlc=dict(open=100,close=110),depth=dict(buy=[],sell=[]))
        self.assertEqual(e.book(q,stamp('2026-12-16 16:01'),False)['from_open'],10)
        q['ohlc']['open']=0
        self.assertNotIn('from_open',e.book(q,stamp('2026-12-16 16:01'),False))

    def test_no_ranking_on_ties(self):
        class Job:
            def _post(self,*args):
                return dict(status='success',data={s:dict(instrument_token=k,volume=200) for s,k in
                    [('one','BSE_EQ|INE002A01018'),('two','BSE_EQ|INE002A01019')]})
        with patch.object(e,'sleep'),patch.object(e,'book',return_value=dict(at=str(DAY),from_open=0)):
            result=e.bse_screen(Job(),dict(KEYS,OTHER='NSE_EQ|INE002A01019'),['RELIANCE','OTHER'],DAY)
        self.assertEqual(result['received'],2)
        self.assertFalse(result['leaders'])

    def test_day_bridge_and_cutoffs(self):
        calls=[]
        def reader(url,token):
            calls.append(url)
            d='2026-12-16' if '/intraday/' in url else '2026-12-15'
            return dict(status='success',data=dict(candles=[[d+'T00:00:00+05:30',100,102,99,101,100]]))
        feed=scan.Client('x'*25,reader=reader)
        self.assertEqual(len(scan.daily_bars(feed,scan.NIFTY,stamp('2026-12-16 15:29'),DAY)),1)
        self.assertEqual(len(calls),1)
        self.assertEqual(len(scan.daily_bars(feed,scan.NIFTY,stamp('2026-12-16 16:00'),DAY)),2)
        self.assertTrue(calls[-1].endswith('/intraday/NSE_INDEX%7CNifty%2050/days/1'))

    def test_day_rejects_invalid_input(self):
        feed=scan.Client('x'*25)
        def bar(t,v=1):return (stamp(t),100,102,99,101,v)
        prev=bar('2026-12-15')
        for bad in ([],[prev],[bar('2026-12-17')],[bar('2026-12-16',0)],[bar('2026-12-16'),bar('2026-12-16')]):
            with patch.object(feed,'candles',side_effect=[[prev],bad,[]]):
                self.assertEqual(len(scan.daily_bars(feed,KEYS['RELIANCE'],stamp('2026-12-16 16:00'),DAY)),1)
        with patch.object(feed,'candles',side_effect=[[prev],[],[bar('2026-12-16')]]) as get:
            self.assertEqual(len(scan.daily_bars(feed,scan.NIFTY,stamp('2026-12-16 16:00'),DAY)),2)
            self.assertEqual(get.call_args.args[-2:],(DAY,DAY))
        with patch.object(feed,'candles',return_value=[prev,bar('2026-12-16')]) as get:
            self.assertEqual(len(scan.daily_bars(feed,scan.NIFTY,stamp('2026-12-16 16:00'),DAY)),2)
            get.assert_called_once()
