import json
import unittest
import pandas as pd
import provider_insights as lab
from test_provider_owner_scan import scan, DAY, Market, KEYS, HOLIDAYS, stamp


def frame(closes):
    return pd.DataFrame([dict(open=100,high=max(c,100)+1,low=min(c,100)-1,close=c,volume=200) for c in closes])


class Research(unittest.TestCase):
    def test_only_whole_timeframes(self):
        r=lab.bars_view(frame([101,102,103,92]),103,2,True)
        self.assertEqual((r['5m'],r['15m']),('Down','Up'))
        self.assertNotIn('30m',r)
        self.assertNotIn('cmf',r)
        self.assertNotIn('zone',lab.bars_view(frame([104]),105,2,True))

    def test_failed_break_and_volume(self):
        r=lab.bars_view(frame([102,102,102,104,105,101]),103,2,True)
        self.assertEqual(r['breakout'],'Failed close')
        self.assertEqual(r['zone'],[103.,104.])
        self.assertTrue(-1<=r['cmf']<=1)
        self.assertIn('obv_delta',r)
        self.assertEqual(r['30m'],'Up')
        self.assertEqual(lab.bars_view(frame([100]*20+[104,100]),105,2,False)['breakout'],'Failed close')

    def test_no_institutional_or_volume_guess(self):
        f=frame([100]*10)
        f.volume=0
        self.assertNotIn('cmf',lab.bars_view(f,101,1,True))

    def test_market_and_sector(self):
        idx=dict(nifty=dict(session_change=-1),it=dict(session_change=1,recent=2,previous=-1),
                 auto=dict(session_change=2,delayed=True))
        r=lab.environment(idx,dict(up=2,down=8,flat=0),'SHORT')
        self.assertEqual(r['regime'],'Broad downtrend')
        self.assertEqual(len(r['sectors']),1)
        self.assertEqual(r['sectors'][0]['acceleration'],3)
        self.assertEqual(r['sectors'][0]['edge'],2)
        self.assertEqual(lab.environment({},dict(),'LONG')['regime'],'Insufficient data')

    def test_forward_only(self):
        rows=[]
        for d in pd.bdate_range('2026-01-01',periods=40):
            day=str(d.date())
            for v in [20,30,70,80]:
                rows.append(dict(sym='TEST'+str(v),session=day,score=v,paper=dict(pct=v-50,state='closed',ended=day,version='owner-v1',net=v-50)))
        asof=rows[-1]['session']
        self.assertNotIn('model',lab.walk(rows[:60],asof))
        info=lab.evidence(rows,asof)
        self.assertEqual(info['tested'],80)
        self.assertLess(info['brier'],info['baseline'])
        buys=[dict(side='BUY',score=70),dict(side='WATCH',score=70)]
        lab.predict(buys,info,asof)
        self.assertNotIn('paper_probability',buys[0])
        lab.predict(buys,info,'2026-12-16')
        self.assertTrue(0<buys[0]['paper_probability']<1)
        self.assertNotIn('paper_probability',buys[1])
        for r in rows:
            r['paper']['ended']='2026-12-18'
        self.assertEqual(lab.walk(rows,asof)['closed'],0)
        self.assertEqual(lab.walk(rows,'2026-12-19')['tested'],0)

    def test_delivery_enrichment(self):
        r=scan.delivery_pass(Market(),{'RELIANCE':dict(series='EQ',name='Reliance')},KEYS,
                             stamp('2026-12-16 16:30'),HOLIDAYS,{})
        self.assertIn('research',r['lookup'][0])
        self.assertEqual(r['lookup'][0]['research']['rank'],1)
        self.assertIn('learning',r['paper_summary'])
        json.dumps(r,allow_nan=False)

    def test_intraday_no_extra_requests(self):
        feed=Market()
        r=scan.intraday_pass(feed,list(KEYS),KEYS,stamp('2026-12-16 09:35'),HOLIDAYS)
        self.assertEqual(len(feed.calls),22)
        self.assertIn('15m',r['technical_rows'][0])
        self.assertIn('context',r)
        json.dumps(r,allow_nan=False)

    def test_compaction_keeps_core(self):
        r=dict(signals=[dict(sym='ABC')],charts={'ABC':'z'*1500000},metrics={'received':270})
        lab.compact(r)
        self.assertNotIn('charts',r)
        self.assertEqual(r['signals'][0]['sym'],'ABC')

    def test_prospective_risk_summary(self):
        r=dict(sym='TEST',session='2026-12-11',score=40,observed_regime='Mixed',model_through='2026-12-10',
               paper_probability=.6,base_probability=.5,
               paper=dict(pct=-3,net=-3,state='closed',version='owner-v1',ended='2026-12-15'))
        before=lab.evidence([r],'2026-12-14')
        self.assertNotIn('risk',before)
        after=lab.evidence([r],'2026-12-15')
        self.assertEqual(after['risk']['downside'],3)
        self.assertEqual(after['by_regime'][0]['avg'],-3)
        self.assertEqual(after['prospective'],1)
