import json
import unittest
from unittest.mock import patch
import pandas as pd
import provider_quality as q
import provider_insights as lab
import provider_extra as extra
from test_provider_owner_scan import scan, DAY, KEYS, HOLIDAYS, Market, stamp


def buy():
    return dict(sym='RELIANCE', side='BUY', score=81, enter=100, stop=95, t1=110, t2=115)


def trade(d='2026-12-15', symbol='ABC', keep=True):
    return dict(sym=symbol, session=d, score=78, screen_v1=dict(
        version=q.VERSION, decision='Kept' if keep else 'Excluded'),
        paper=dict(state='closed', ended=d, version='owner-v1', pct=1.7 if keep else -1.3,
                   net=1.7 if keep else -1.3, fill=100.05, exit=101.949 if keep else 98.9505))


class Quality(unittest.TestCase):
    def test_cost_consistency(self):
        r=q.payoff(100,95,110)
        self.assertLess(r['net_rr'],2)
        self.assertGreater(r['net_rr'],r['stress_rr'])
        self.assertGreater(r['break_even'],100/3)
        self.assertAlmostEqual(q.stress(trade()['paper']),100*(102*.999*.998-100*1.001*1.002)/100.1)
        self.assertIsNone(q.payoff(100,99.9,100.2)['break_even'])
        for value in [None, True, float('nan'), float('inf'), 98, -1]:
            self.assertFalse(q.payoff(100,99,value))

    def test_confirmed_buy_unmodified(self):
        row=buy()
        data=dict(mode='intraday', signals=[row, dict(side='WATCH')], context={'advancing':50},
                  technical_rows=[dict(symbol=row['sym'], edge=1, cmf=.2, obv_delta=1,
                  breakout_state='Above resistance', **dict.fromkeys(['5m','15m','30m'],'Up'))])
        q.attach(data)
        self.assertEqual(row.pop('screen_v1')['decision'],'Kept')
        self.assertEqual(row,buy())
        self.assertNotIn('screen_v1',data['signals'][1])
        data['technical_rows'][0].update(breakout_state='Extended',obv_delta=-1)
        q.attach(data)
        self.assertEqual(row['screen_v1']['failed'],['OBV','breakout'])
        self.assertEqual(row['screen_v1']['decision'],'Excluded')
        json.dumps(data,allow_nan=False)

    def test_delivery_breadth_with_and_without_flat_prices(self):
        ref=dict(nifty=dict(session_change=1))
        for flat in (0,1):
            d=dict(advances=8,declines=2,unchanged=flat,advance=8,decline=2,flat=flat)
            delivery=lab.environment(ref,d,'BULLISH')
            intra=lab.environment(ref,dict(up=8,down=2,flat=flat),'LONG')
            self.assertEqual(delivery,intra)
            self.assertEqual(delivery['regime'],'Broad uptrend')
            self.assertEqual(delivery['advancing'],round(800/(10+flat),1))
        self.assertIsNone(lab.environment(ref,dict(flat=4),'BULLISH')['advancing'])

    def test_delivery_uses_daily_confirmation_and_double_cost(self):
        r=dict(symbol='RELIANCE',research=dict(edge=1,cmf=.2,obv_delta=4,breakout='Above resistance',
               **{'5d':3,'20d':1}))
        data=dict(mode='delivery',lookup=[r],signals=[dict(buy(),stop=99,t1=102)],context=dict(advancing=75))
        q.attach(data)
        self.assertEqual(data['signals'][0]['screen_v1']['failed'],['2× costs'])
        data['signals'][0]=buy()
        q.attach(data)
        self.assertEqual(data['signals'][0]['screen_v1']['decision'],'Kept')

    def test_first_publication_kept_even_if_later_looks_better(self):
        now=stamp(str(DAY)+' 09:20')
        with patch.object(scan.intra,'market_bias',return_value='LONG'), patch.object(scan.intra,'evaluate',return_value=buy()):
            result=scan.intraday_pass(Market(),list(KEYS),KEYS,now,HOLIDAYS)
        self.assertEqual(result['status'],'BUY')
        event=scan.qa.audit([],now,HOLIDAYS)
        scan.qa.acknowledge(event,now,result,now)
        result['signals'][0]['screen_v1']=dict(version=q.VERSION,decision='Kept')
        scan.qa.acknowledge(event,now,result,now)
        original=event['forecasts']['RELIANCE']['screen_v1']
        self.assertEqual(original['decision'],'Incomplete')
        self.assertIn('30m',original['missing'])

    def test_delivery_first_record_and_old_rerun(self):
        now=stamp(str(DAY)+' 16:30')
        members={'RELIANCE':dict(series='EQ',name='Reliance')}
        original=scan.delivery.scan
        def simulate(*args,**kwargs):
            result=original(*args,**kwargs)
            result.update(status='BUY',signals=[buy()])
            return result
        with patch.object(scan.delivery,'scan',side_effect=simulate):
            first=scan.delivery_pass(Market(),members,KEYS,now,HOLIDAYS,{})
            record=first['outcomes'][0]
            self.assertIn('screen_v1',record)
            self.assertEqual(first['paper_summary']['learning']['comparison']['groups']['All tracked']['count'],1)
            history=[dict(symbol='RELIANCE',session=str(DAY),time_ist=now.isoformat(),side='BUY',
                     entry=100,stop=95,target1=110,target2=115,score=81)]
            record['screen_v1']=dict(version=q.VERSION,decision='Kept')
            for older in [[record],[]]:
                repeat=scan.delivery_pass(Market(),members,KEYS,now,HOLIDAYS,dict(dashboard_history=history,outcomes=older))
                self.assertEqual(repeat['signals'][0].get('screen_v1'),record['screen_v1'] if older else None)
                self.assertEqual(repeat['outcomes'][0].get('screen_v1'),record['screen_v1'] if older else None)

    def test_missing_old_ambiguous_and_future(self):
        row=trade()
        cases=[row,row,dict(row,sym='old',screen_v1={}),dict(row,session='2027-01-01')]
        for name,changes in [('later',dict(ended='2027-01-01')),('bad',dict(pct=float('nan'))),
                             ('old paper',dict(version='old')),('missing',dict(fill=None)),
                             ('no fill',dict(state='no fill')),('ambiguous',dict(state='ambiguous'))]:
            cases.append(dict(row,sym=name,paper=dict(row['paper'],**changes)))
        groups=q.compare(cases,'2026-12-16')['groups']
        g=groups['All tracked']
        self.assertEqual((g['count'],g['closed'],g['no_fill'],g['ambiguous']),(7,1,1,1))
        self.assertLess(g['stress'],g['avg'])
        json.dumps(groups,allow_nan=False)

    def test_window_excludes_overlapping_dates(self):
        dates=[str(t.date()) for t in pd.bdate_range('2026-01-01',periods=44)]
        rows=[trade(d,s,s=='A') for d in dates for s in 'AB']
        rows[0]['paper']['ended']=dates[22]
        info=q.compare(rows,dates[-1])
        self.assertEqual(info['blocks'][1]['start'],dates[23])
        self.assertIn('manual review',info['stage'])
        rows[0]['paper']['state']='missing'
        self.assertEqual(q.compare(rows,dates[-1])['blocks'],[])

    def test_no_improvement_and_small_sample(self):
        dates=[str(t.date()) for t in pd.bdate_range('2026-01-01',periods=40)]
        rows=[trade(d,s,s=='A') for d in dates for s in 'AB']
        self.assertIn('insufficient',q.compare(rows[::2],dates[-1])['stage'])
        for r in rows[40:]:
            r['paper']['exit']=99 if r['sym']=='A' else 101
        self.assertIn('no consistent advantage',q.compare(rows,dates[-1])['stage'])

    def test_forward_errors_need_genuine_forecasts(self):
        row=dict(trade(),paper_probability=.7,base_probability=.55,model_through='2026-12-14')
        cases=[row, row, dict(row,sym='OLD',paper=dict(row['paper'],version='old'))]
        for i,changes in enumerate([dict(model_through=None),dict(model_through='2026-12-15'),
                       dict(base_probability=None),dict(paper_probability=1.1),dict(paper_probability=float('nan'))]):
            cases.append(dict(row,sym=str(i),**changes))
        result=lab.evidence(cases,str(DAY))
        self.assertEqual(result['prospective'],1)
        self.assertEqual(result['paper_probability_error'],.09)
        json.dumps(result,allow_nan=False)

    def test_depth_is_limited_to_verified_volume(self):
        now=stamp(str(DAY)+' 10:00')
        quote=dict(timestamp=now.isoformat(),instrument_token='NSE_EQ|AB',last_price=100,depth=dict(
            buy=[dict(price=99,quantity=90),dict(price=98,quantity=110)],sell=[dict(price=101,quantity=200)]))
        result=extra.book(quote,now,True)
        self.assertEqual(result['test_qty'],198)
        self.assertGreater(result['cross_bp'],result['spread_bp'])
        quote['depth']['buy'].pop()
        self.assertNotIn('cross_bp',extra.book(quote,now,True))
        quote['depth']['sell'][0]['quantity']=float('inf')
        self.assertNotIn('imbalance',extra.book(quote,now,True))

    def test_atm_greeks_isolated_by_expiry(self):
        def option(delta):
            return dict(market_data=dict(oi=30),option_greeks=dict(delta=delta,theta=-2,iv=15,vega=1,gamma=.001))
        def strike(k,expiry='2026-12-22'):
            return dict(expiry=expiry,strike_price=k,underlying_spot_price=25041,
                        call_options=option(.55),put_options=option(-.45))
        rows=[strike(25000),strike(25050),strike(25040,'2026-12-29')]
        atm=extra.chain(rows,rows[0]['expiry'])['nearest']
        self.assertEqual((atm['strike'],atm['put']['delta']),(25050,-.45))
        rows[1]['call_options']['option_greeks']=dict(delta=5,iv=float('nan'))
        self.assertEqual(extra.chain(rows,rows[0]['expiry'])['nearest']['call'],{})
        rows[0]['underlying_spot_price']=None
        self.assertNotIn('nearest',extra.chain(rows,rows[0]['expiry']))

    def test_profit_cash_comparison(self):
        meta=dict(type='consolidated',time_period='yearly',units_in='crore')
        def item(name,value):
            return dict(category=name,history=[dict(period='Mar 2025',value=10),dict(period='Mar 2026',value=value)])
        r=extra.accounts([],dict(meta,income_statement=[item('revenue',100),item('net_profit',12)]),
            dict(meta,history=[dict(period='Mar 2026',total_asset=100,total_liability=10)]),
            dict(meta,cash_flow=[item('operating',-5)]))
        self.assertEqual((r['margin'],r['cash_gap'],r['profit_growth']),(12,-17,20))
