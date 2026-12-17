"""Owner-only research. Nothing in this module promotes or executes a trade."""
from datetime import timedelta
from math import isfinite
from time import sleep
from statistics import mean
import pandas as pd
import extended_review as daily
import workspace_engine as intra
import provider_audit as audit
from provider_data import FeedError

SAMPLE = ('RELIANCE','INFY','TCS','HDFCBANK','SBIN','ITC','LT','BHARTIARTL',
          'TATAPOWER','ICICIBANK','AXISBANK','SUNPHARMA','ONGC','NTPC','MARUTI','WIPRO')


def risk(signals, frames, intraday=False):
    # Hypothetical basket of this scan only. No account or holdings access.
    picks, used, loss = [], 0., 0.
    for x in sorted(signals,key=lambda x:-x.get('score',0)):
        sym=x['sym']
        if not x.get('enter') or not x.get('stop'):
            continue
        px,stop=float(x['enter']),float(x['stop'])
        if not (0<stop<px and isfinite(px)) or sym not in frames:
            continue
        r=frames[sym].close.pct_change(fill_method=None).tail(61)
        if intraday:
            r=r[r.index.date==r.index[-1].date()][1:]
        if len(r.dropna())<20 or r.std()==0:
            continue
        corr=[r.corr(y,min_periods=20) for _,y in picks]
        if any(not isfinite(c) or c>=.75 for c in corr):
            continue
        cost=px*1.0015
        unit=cost-stop*.9985
        qty=int(min(500/unit,20000/cost,(1500-loss)/unit,(100000-used)/cost))
        if qty<=0:
            continue
        used+=qty*cost
        loss+=qty*unit
        picks.append((dict(symbol=sym,qty=qty,loss=round(qty*unit,2)),r))
    return dict(positions=[p for p,_ in picks],excluded=len(signals)-len(picks),
                used=round(used,2),loss=round(loss,2))


def replay(frames, benchmark, day, holidays, intraday=False):
    # Fixed convenience sample. Never combine with prospective paper outcomes.
    ref=benchmark if intraday else daily.validate(benchmark,day,benchmark=True)
    dates=sorted(set(ref.index.date))
    dates=[d for d in dates if d<=day and str(d) not in holidays and d.weekday()<5]
    dates=dates[-4:] if intraday else dates[:-20][-60:]
    groups={}
    for d in dates:
        cutoff=pd.Timestamp(str(d)+' 10:30',tz=intra.IST)
        hist=ref.loc[ref.index<cutoff] if intraday else ref.loc[ref.index.date<=d]
        if intraday:
            expected=pd.date_range(cutoff.normalize()+pd.Timedelta(hours=9,minutes=15),cutoff,freq='5min',inclusive='left')
            bias=intra.market_bias(hist,cutoff,None) if expected.isin(hist.index).all() else 'UNKNOWN'
        else:
            bias=daily.market_bias(hist,d,holidays)
        g=groups.setdefault(bias,dict(dates=0,checked=0,buys=0,returns=[]))
        g['dates']+=1
        if bias=='UNKNOWN':
            continue
        for sym in SAMPLE:
            if sym not in frames:
                continue
            bars=frames[sym]
            if intraday:
                sliced=bars.loc[bars.index<cutoff]
                if not expected.isin(sliced.index).all() or len(set(sliced.index.date))<11:
                    continue
                x=intra.evaluate(sym,sliced,cutoff,{'BUY'}) if bias=='LONG' else None
                stamp=cutoff+pd.Timedelta(seconds=100)
            else:
                sliced=bars.loc[bars.index.date<=d]
                if not len(sliced) or sliced.close.iloc[-1]<=sliced.high.iloc[-daily.LOOKBACK-1:-1].max():
                    if len(sliced)>=daily.MIN_DAILY_ROWS and daily.has_recent(sliced,d,holidays,daily.LOOKBACK+1):
                        g['checked']+=1
                    continue
                state,x=daily.evaluate(sym,sliced,d,holidays,bias)
                if state=='missing':
                    continue
                if state!='buy':
                    x=None
                stamp=daily.session_stamp(d)
            g['checked']+=1
            if not x or x.get('side')!='BUY':
                continue
            g['buys']+=1
            sig=dict(entry=x['enter'],stop=x['stop'],target1=x['t1'],time_ist=str(stamp))
            outcome=audit.paper(sig,bars,'intraday' if intraday else 'delivery',d if intraday else day,holidays)
            if outcome['state']=='closed':
                g['returns'].append(outcome['pct'])
    for g in groups.values():
        values=g.pop('returns')
        g.update(closed=len(values),avg=round(mean(values),3) if values else None,
                 worst=min(values,default=None),expected=g['dates']*len(SAMPLE))
    return dict(start=str(dates[0]) if dates else None,end=str(dates[-1]) if dates else None,groups=groups)


def num(x):
    try:
        v=float(str(x).strip().rstrip('%'))
        return round(v,4) if isfinite(v) else None
    except (TypeError,ValueError):
        return None


def accounts(ratios,income,balance,cash):
    result={x['name']:num(x.get('company_value')) for x in ratios
            if x.get('name') in ('P/E','P/B','ROE','ROCE')}
    def history(rows,category):
        return {x['period']:num(x.get('value')) for r in rows if r.get('category')==category
                for x in r['history'] if num(x.get('value')) is not None}
    if any(x.get('type')!='consolidated' or x.get('time_period')!='yearly' or x.get('units_in')!='crore'
           for x in (income,balance,cash)):
        return result
    sales=history(income['income_statement'],'revenue')
    profit=history(income['income_statement'],'net_profit')
    operating=history(cash['cash_flow'],'operating')
    assets={x['period']:x for x in balance['history']}
    common=sales.keys() & profit.keys() & operating.keys() & assets.keys()
    if common:
        p=max(common,key=lambda x:pd.to_datetime(x,format='%b %Y'))
        prior=p[:4]+str(int(p[4:])-1)
        a=assets[p]
        result.update(period=p,profit=profit[p],cfo=operating[p],
            growth=round(100*(sales[p]/sales[prior]-1),2) if sales.get(prior,0)>0 else None,
            profit_growth=round(100*(profit[p]/profit[prior]-1),2) if profit.get(prior,0)>0 else None,
            margin=round(100*profit[p]/sales[p],2) if sales[p]>0 else None,
            cash_gap=round(operating[p]-profit[p],2),
            conversion=round(operating[p]/profit[p],2) if profit[p]>0 else None,
            liabilities_pct=round(100*a['total_liability']/a['total_asset'],2) if a['total_asset']>0 else None)
    return result


def book(q,now,live):
    t=pd.Timestamp(q['timestamp']).tz_convert(intra.IST)
    if t.date()!=now.date() or t>now or (live and (now-t).total_seconds()>120):
        return None
    bid,ask=q['depth']['buy'][:5],q['depth']['sell'][:5]
    px=num(q['last_price'])
    if not px or px<=0:
        return None
    out=dict(price=px,at=t.isoformat(),oi=num(q.get('oi')))
    opening=num(q.get('ohlc',{}).get('open'))
    if opening and opening>0:
        out['from_open']=round(100*(px/opening-1),2)
    # Ignore empty exchange padding. Do not infer fills for missing or invalid depth.
    def levels(side):
        result=[]
        for item in side:
            if not isinstance(item,dict):
                return []
            price,qty=num(item.get('price')),num(item.get('quantity'))
            if price==0 and qty==0:
                continue
            if not price or not qty or min(price,qty)<=0 or not qty.is_integer():
                return []
            result.append((price,int(qty)))
        return result
    bid,ask=levels(bid),levels(ask)
    if (not bid or not ask or bid[0][0]>=ask[0][0] or bid!=sorted(bid,reverse=True)
            or ask!=sorted(ask) or any(len(dict(x))!=len(x) for x in (bid,ask))):
        return out
    b,s=[sum(qty for _,qty in side) for side in (bid,ask)]
    mid=(ask[0][0]+bid[0][0])/2
    out.update(spread_bp=num(10000*(ask[0][0]-bid[0][0])/mid),
               imbalance=num((b-s)/(b+s)),bid_qty=b,ask_qty=s)
    if str(q.get('instrument_token','')).startswith(('NSE_EQ|','BSE_EQ|')):
        qty=int(20000/ask[0][0])
        if qty:
            out['test_qty']=qty
            if qty<=min(b,s):
                def sweep(side):
                    remaining,total=qty,0
                    for price,available in side:
                        filled=min(remaining,available)
                        total+=filled*price
                        remaining-=filled
                    return total/qty
                out['cross_bp']=num(10000*(sweep(ask)-sweep(bid))/mid)
    return out


def chain(rows, expiry):
    selected=[r for r in rows if isinstance(r,dict) and r.get('expiry')==expiry]
    if not selected:
        return {}
    totals={}
    for side in ('call','put'):
        data=[(r.get(side+'_options') or {}).get('market_data') or {} for r in selected]
        oi=[num(x.get('oi')) for x in data]
        previous=[num(x.get('prev_oi')) for x in data]
        if any(x is None or x<0 for x in oi):
            return {}
        totals[side]=num(sum(oi))
        if all(x is not None and x>=0 for x in previous):
            totals[side+'_delta']=num(totals[side]-sum(previous))
    result=dict(totals,expiry=expiry,pcr=round(totals['put']/totals['call'],3) if totals['call'] else None)
    strikes=[num(r.get('strike_price')) for r in selected]
    spots={num(r.get('underlying_spot_price')) for r in selected}
    if len(strikes)!=len(set(strikes)) and None not in strikes:
        return {}
    if len(spots)!=1 or any(not x or x<=0 for x in strikes+list(spots)):
        return result
    spot=spots.pop()
    strike=min(strikes,key=lambda x:(abs(x-spot),x))
    nearest=selected[strikes.index(strike)]
    atm=dict(spot=spot,strike=strike)
    for side in ('call','put'):
        greeks=nearest[side+'_options'].get('option_greeks') or {}
        values={}
        if isinstance(greeks,dict):
            for key in ('delta','gamma','vega','theta','iv'):
                value=num(greeks.get(key))
                if value is None or (key in ('gamma','vega','iv') and value<0):
                    continue
                if key=='delta' and not (0<=value<=1 if side=='call' else -1<=value<=0):
                    continue
                values[key]=value
        atm[side]=values
    result['nearest']=atm
    return result


def supplemental(job,keys,names,now,live):
    """An unavailable optional source cannot suppress the other sources."""
    out=dict(asof=now.isoformat(),books=[],accounts=[],status='Feed unavailable')
    names=list(dict.fromkeys(s for s in names if s in keys))[:8]
    mapping={keys[s] if ex=='NSE' else keys[s].replace('NSE_EQ|','BSE_EQ|'):(ex,s)
             for s in names for ex in ['NSE','BSE']}
    future=next(((exp,k) for exp,k in getattr(keys,'futures',[]) if exp>=str(now.date())),None)
    if future:
        mapping[future[1]]=('NFO','Nifty '+future[0])
    # A 10:00 scan typically finishes around 10:01. Use the scheduled candle.
    options_due=not live or now.floor('5min').minute%15==0
    expiry=next((e for e in getattr(keys,'expiries',[]) if e>=str(now.date())),None)
    errors=(ValueError,TypeError,KeyError,IndexError,AttributeError,ArithmeticError)

    def read(resource,**args):
        if out.get('paused'):
            return None
        try:
            if not live:
                sleep(.28)
            reply=job._post('read',dict(resource=resource,**args),200)
            if isinstance(reply,dict) and reply.get('status')=='success':
                return reply.get('data')
        except FeedError as exc:
            if any(x in str(exc).lower() for x in ('rate limit','token','authorization','http 403')):
                out['paused']=True
        except errors:
            pass
        return None

    quotes=read('quotes',keys=list(mapping)) if mapping else {}
    if isinstance(quotes,dict):
        seen=set()
        for quote in quotes.values():
            try:
                key=quote.get('instrument_token')
                if key in mapping and key not in seen:
                    row=book(quote,pd.Timestamp.now(tz=intra.IST),live)
                    if row:
                        ex,s=mapping[key]
                        out['books'].append(dict(row,exchange=ex,symbol=s))
                        seen.add(key)
            except errors:
                continue
    if options_due and expiry:
        rows=read('chain',expiry=expiry)
        if isinstance(rows,list):
            try:
                result=chain(rows,expiry)
                if result:
                    out['options']=dict(result,asof=now.isoformat())
            except errors:
                pass
    if not live:
        for s in names:
            if out.get('paused'):
                break
            try:
                data=[]
                for resource in ('key-ratios','income-statement','balance-sheet','cash-flow'):
                    item=read(resource,isin=keys[s].split('|')[1])
                    if item is None:
                        break
                    data.append(item)
                if len(data)==4:
                    record=accounts(*data)
                    if record:
                        out['accounts'].append(dict(record,symbol=s))
            except errors:
                continue
    if out['books'] or out['accounts'] or out.get('options'):
        out['status']='Partial data'
        if (not out.get('paused') and len(out['books'])==len(mapping)
                and (live or len(out['accounts'])==len(names)) and (not options_due or out.get('options'))):
            out['status']='Snapshot received'
    return out


def safe_replay(*args):
    try:
        return replay(*args)
    except (ValueError,TypeError,KeyError,IndexError,ArithmeticError,AttributeError):
        return {'error':'Incomplete historical inputs'}


def bse_screen(job,keys,names,day):
    """Independent same-date BSE quote ranking for the liquid NSE cross-list sample."""
    rows=[]
    wanted={keys[s].replace('NSE_EQ|','BSE_EQ|'):s for s in names[:270] if s in keys}
    for i in range(0,len(wanted),16):
        group=list(wanted)[i:i+16]
        try:
            sleep(.28)
            payload=job._post('read',dict(resource='quotes',keys=group),200)
            if payload.get('status')!='success':
                break
            for q in payload['data'].values():
                key=q.get('instrument_token')
                if key not in group or num(q.get('volume')) is None or q['volume']<=0:
                    continue
                row=book(q,pd.Timestamp.now(tz=intra.IST),False)
                if row and row['at'][:10]==str(day) and 'from_open' in row:
                    rows.append(dict(row,symbol=wanted[key],volume=q['volume']))
        except (FeedError,KeyError,TypeError,ValueError,IndexError,AttributeError):
            break
    return dict(day=str(day),universe=len(wanted),received=len(rows),
                leaders=sorted(rows,key=lambda x:-x['from_open'])[:10] if len({r['from_open'] for r in rows})>1 else [])


def after_close(result,prior,job,keys,now,holidays):
    """Independent quotes can never stand in for the required daily benchmark."""
    if now.time()<daily.READY_AFTER or result.get('session')!=str(now.date()):
        return
    pool=result.get('opening_liquidity_symbols',[])
    source=result['session']
    if result['status']=='WAIT':
        if 'deferred' not in result['metrics'].get('reason',''):
            return
        prev=daily.latest_session(now.normalize(),holidays)
        source=(prior or {}).get('opening_liquidity_session')
        pool=prior.get('opening_liquidity_symbols',[]) if source==str(prev) else []
        if not pool:
            source='fixed research sample'
            pool=list(SAMPLE)
    names=[r['sym'] for r in result['signals']]+pool
    report=supplemental(job,keys,names,now,False)
    report['pool']=source
    if result['status']=='WAIT':
        report['status']+=' · Daily signals pending · Universe from '+str(source)
    result['extras']=report
    if report['books'] and not report.get('paused'):
        result['bse']=bse_screen(job,keys,pool,result['session'])
