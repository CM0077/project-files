"""Private Upstox research. No order endpoints or live rule changes."""
from datetime import timedelta
from math import isfinite
from statistics import mean, median
import pandas as pd
import provider_insights as insights
import provider_quality as quality
import workspace_engine as s
import extended_review as delivery

OPEN = 560
LAST = 870
SLOTS = (LAST-OPEN)//5+1
GRACE = 180
VERSION = 'owner-v1'


def technical(sym, raw, at, bias, rv, index_move):
    d = s.add_indicators(s.completed(raw, at))
    t = d.loc[d.day == at.date()]
    prev = d.loc[d.day < at.date()]
    last = t.iloc[-1]
    px = float(last.close)
    move = 100*(px/float(prev.close.iloc[-1])-1)
    edge = move-index_move
    row = dict(symbol=sym, price=px, move=round(move, 2), edge=round(edge, 2), rvol=round(rv, 2))
    fields = ('ema9','ema20','ema50','vwap','rsi','macd_hist','adx','atr')
    if any(not isfinite(last[k]) for k in fields) or last.atr <= 0:
        return dict(row, reason='WAIT · indicator history incomplete'), None
    row.update({k:round(float(last[k]),4) for k in fields})
    hi = float(t.loc[t.index.time < s.OR_END].high.max())
    pdh = float(prev.loc[prev.day == prev.day.iloc[-1]].high.max())
    row.update(pdh=pdh, breakout=hi)
    extra=insights.bars_view(t,hi,last.atr,True)
    row['breakout_state']=extra.pop('breakout',None)
    row.update(extra)
    risk = max(last.atr, px-last.low)
    up = last.ema9 > last.ema20 > last.ema50
    early = at.time() < s.ORB_FIRST_SIGNAL
    level = t.iloc[0].high if early else hi
    if len(t) == 1:
        breakout = px>last.open and last.high>last.low and (px-last.low)/(last.high-last.low)>=.70
        level = last.open
    else:
        breakout = px > level
    checks = {
        'RVOL':rv>=s.MIN_RVOL, 'VWAP':px>last.vwap, 'EMA trend':up,
        'ADX':last.adx>s.ADX_MIN, 'RSI':s.LONG_RSI[0]<=last.rsi<=s.LONG_RSI[1],
        'MACD':last.macd_hist>0, 'opening move' if early else 'ORB':breakout,
        'extension':px-level<=s.MAX_EXTENSION_ATR*last.atr,
        'risk':risk<=s.MAX_RISK_ATR*last.atr, 'resistance':pdh<=px or pdh-px>=s.T1_R*risk,
    }
    failed = [name for name,ok in checks.items() if not ok]
    reasons = ([] if bias=='LONG' else ['Nifty '+bias.lower()])+failed
    row['reason'] = ', '.join(reasons) or 'Passed technical checks'
    row['test'] = bool(not failed and ((bias=='NEUTRAL' and edge>=1 and rv>=2)
                            or (bias=='SHORT' and edge>=2 and rv>=2.5 and last.adx>=25)))
    watch = None
    if at.time()>=s.OR_END and checks['RVOL'] and up and px>last.vwap and 0<=hi-px<=last.atr:
        watch = dict(symbol=sym,price=px,breakout=hi,score=rv,rvol=rv,edge=row['edge'])
    return row,watch


def audit_event(events):
    return next((r for r in events if r.get('type')=='OWNER_AUDIT'), {})


def receipt_counts(event, session, opening=False):
    """Count only the expected candle boundaries for this session."""
    slots = event.get("days", {}).get(str(session), {})
    counts = dict(timely=0, late=0, wait=0, missing=0)
    for minute in range(OPEN, (OPEN if opening else LAST) + 1, 5):
        key = {"ok": "timely", "late": "late", "WAIT": "wait"}.get(
            slots.get(str(minute)), "missing")
        counts[key] += 1
    return counts


def audit(events, now, holidays):
    """Use acknowledged publications only. Count missing intervening sessions."""
    prior = audit_event(events)
    days = dict(prior.get('days',{}))
    day = str(now.date())
    start = min([day,*days])
    for d in delivery.trading_days(pd.Timestamp(start).date(),now.date(),holidays):
        days.setdefault(str(d),{})
    days = dict(sorted(days.items())[-21:])
    streak = 0
    for date,slots in days.items():
        if date==day and now.hour*60+now.minute < LAST+5:
            continue
        streak = streak+1 if all(slots.get(str(i))=='ok' for i in range(OPEN,LAST+1,5)) else 0
    current = days.get(day,{})
    return dict(id='audit-'+day,type='OWNER_AUDIT',time_ist=now.isoformat(),title='Unattended scans',
                message=f'{min(streak,20)}/20 complete sessions · 09:20 {current.get(str(OPEN),"unverified")}',
                days=days,streak=min(streak,20),version=VERSION,
                comparisons=prior.get('comparisons',{}),
                trials=prior.get('trials',{}) if prior.get('time_ist','')[:10]==day else {},
                forecasts=prior.get('forecasts',{}) if prior.get('time_ist','')[:10]==day else {},
                fills=prior.get('fills',{}) if prior.get('time_ist','')[:10]==day else {})


def acknowledge(event, target, result, ack):
    minute = target.hour*60+target.minute
    day = str(target.date())
    slots = event['days'][day]
    boundary = target.floor('5min')
    valid = (result.get('candle_end')==boundary.isoformat() and result['status'] in ('BUY','DO NOT BUY')
             and result['metrics'].get('received',0)>0)
    status = ('ok' if 0 <= (ack-boundary).total_seconds() <= GRACE else 'late') if valid else 'WAIT'
    if slots.get(str(minute))!='ok':
        slots[str(minute)] = status
    if valid:
        for r in result['signals']:
            event['forecasts'].setdefault(r['sym'],insights.forecast(r))
            event['fills'].setdefault(r['sym'],ack.isoformat())
        for r in result.get('paper_candidates',[]):
            event['trials'].setdefault(r['sym'],dict(r,time_ist=ack.isoformat()))
    return status


def paper(signal, data, mode, asof, holidays, stamp=None):
    """One share, next full bar open, adverse 5bp slip plus 10bp fees each side."""
    base = dict(state='missing',version=VERSION)
    if data is None or data.empty:
        return base
    try:
        entry,stop,t1 = (float(signal[k]) for k in ('entry','stop','target1'))
        if not 0<stop<entry<t1 or not isfinite(t1):
            return base
        dt = pd.Timestamp(stamp or signal['time_ist'])
        dt = dt.tz_localize(s.IST) if dt.tz is None else dt.tz_convert(s.IST)
        if mode=='intraday':
            end = pd.Timestamp(str(asof)+' 15:30',tz=s.IST)
            if dt.date()!=asof or dt.ceil('5min')>=end:
                return dict(base,state='no fill')
            dates = pd.date_range(dt.ceil('5min'),end-s.CANDLE,freq=s.CANDLE)
            full=True
        else:
            data = delivery.validate(data,asof)
            sessions=delivery.trading_days(dt.date()+timedelta(days=1),asof,holidays)[:20]
            dates=[pd.Timestamp(x,tz=s.IST) for x in sessions]
            full=len(dates)==20
        if not len(dates):
            return dict(base,state='pending')
        prev=entry
        for i,k in enumerate(dates):
            if k not in data.index or not data.index.is_unique:
                return base
            bar=data.loc[k]
            o,h,l,c,v=map(float,[bar.open,bar.high,bar.low,bar.close,bar.volume])
            if not (0<l<=min(o,c)<=max(o,c)<=h and v>0 and all(map(isfinite,(o,h,l,c,v)))):
                return base
            if abs(o/prev-1)>=.35:
                return dict(base,state='review adjustment')
            prev=c
            if i==0:
                fill=o*1.0005
                if not stop<fill<t1 or o<=stop or o>=t1 or h==l:
                    return dict(base,state='no fill')
                base.update(fill=round(fill,4),opened=k.isoformat())
            if o<=stop:
                first,exit_price='stop gap',o
            elif o>=t1:
                first,exit_price='target gap',t1
            elif l<=stop and h>=t1:
                return dict(base,state='ambiguous',ended=k.isoformat())
            elif l<=stop:
                first,exit_price='stop',stop
            elif h>=t1:
                first,exit_price='target',t1
            elif full and i==len(dates)-1:
                first,exit_price='time exit',c
            else:
                continue
            if h==l:
                return dict(base,state='unverified liquidity')
            sell=exit_price*.9995
            fees=(fill+sell)*.001
            net=sell-fill-fees
            return dict(base,state='closed',first=first,ended=k.isoformat(),exit=round(sell,4),
                        fees=round(fees,4),net=round(net,4),pct=round(100*net/fill,4))
        return dict(base,state='pending')
    except (TypeError,KeyError,ValueError,OverflowError):
        return base


def evidence(rows, mode, asof):
    """Freeze a proposal using the first training block. Purge overlapping windows."""
    completed = [r for r in insights.settled_trades(rows, asof)
                 if quality.finite(r.get('score'))]
    result = dict(count=len(rows),closed=len(completed),mode=mode,version=VERSION,
                  avg=round(mean(r['paper']['pct'] for r in completed),3) if completed else None,
                  stage='Collecting 20 training sessions and 60 closed trades')
    days=sorted({r['session'] for r in completed})
    train=[]
    for i,day in enumerate(days):
        train.extend(r for r in completed if r['session']==day)
        if i>=19 and len(train)>=60:
            break
    else:
        return result
    cutoff=median(float(r['score']) for r in train)
    result.update(rule=f'Score at least {cutoff:.3f}',stage='Awaiting unseen validation sessions')
    after=max(r['paper']['ended'][:10] for r in train)
    for name in ('validation','forward'):
        block,sample=[],[]
        for day in days:
            if day<=after:
                continue
            block.append(day)
            sample.extend(r for r in completed if r['session']==day)
            kept=[r for r in sample if float(r['score'])>=cutoff]
            if len(block)>=10 and len(kept)>=10 and len(sample)>=20 and len(kept)<len(sample):
                break
        else:
            return result
        avg=mean(r['paper']['pct'] for r in kept)
        baseline=mean(r['paper']['pct'] for r in sample)
        result[name]=dict(start=block[0],end=block[-1],base=round(baseline,3),candidate=round(avg,3),
                          kept=len(kept),total=len(sample))
        if avg<=max(0,baseline):
            return dict(result,stage='No improvement · retain existing rules')
        after=max(r['paper']['ended'][:10] for r in sample)
        result['stage']='Awaiting later paper sessions'
    return dict(result,stage='Eligible for manual review only')


def align_levels(rows, keys):
    """Use the instrument master, never infer a monthly tick from today's LTP."""
    from decimal import Decimal, ROUND_HALF_UP
    for r in rows:
        tick=getattr(keys,'ticks',{}).get(r['sym'])
        r['tick_inr']=tick
        if tick and all(k in r for k in ('enter','stop','t1','t2')):
            step=Decimal(str(tick))
            aligned={k: float(step*(Decimal(str(r[k]))/step).quantize(Decimal(1), rounding=ROUND_HALF_UP))
                     for k in ('enter','stop','t1','t2')}
            if 0<aligned['stop']<aligned['enter']<aligned['t1']<aligned['t2']:
                r.update(aligned)
            else:
                r['tick_inr']=None


def shadow_history(audit, day, trials):
    # Kept out of live signal history and live hit rates.
    history=audit['comparisons']
    by_bias={}
    for bias in ('SHORT','NEUTRAL'):
        batch=[r['paper'] for r in trials if r['bias']==bias]
        measured=[p['pct'] for p in batch if p['state']=='closed']
        by_bias[bias]=[len(batch),len(measured),round(sum(measured),4)]
    history[day]=by_bias
    audit['comparisons']=dict(sorted(history.items())[-90:])
    report={}
    for bias in ('SHORT','NEUTRAL'):
        groups=[g[bias] for g in audit['comparisons'].values()]
        n,closed,total=[sum(column) for column in zip(*groups)]
        report[bias]=dict(count=n,closed=closed,avg=round(total/closed,3) if closed else None)
    return report
