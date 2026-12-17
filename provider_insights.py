"""Owner research, calculated from existing data. Never submit or promote a signal."""
import numpy as np
import pandas as pd
import provider_quality as quality

SECTORS = {'bank':'Banks','it':'IT','auto':'Auto','pharma':'Pharma','fmcg':'FMCG',
           'metal':'Metals','realty':'Real estate','energy':'Energy'}


def change(a,b):
    return round(100*(float(a)/float(b)-1),3) if b>0 else None


def bars_view(frame, resistance, atr, intraday):
    """Input is already clipped to the scan boundary. No partial higher bars."""
    if not {'open','high','low','close','volume'}<=set(frame.columns):
        return {}
    o,h,l,c,v = (frame[k].to_numpy(dtype=float) for k in ('open','high','low','close','volume'))
    n=len(c)
    if not n or not (np.isfinite([o[-1],h[-1],l[-1],c[-1],atr,resistance]).all()
                     and min(atr,resistance,c[-1])>0):
        return {}
    result={}
    def direction(a,b):
        return 'Up' if a>b else 'Down' if a<b else 'Flat'
    if intraday:
        for count in (1,3,6):
            end=n//count*count
            if end:
                result[str(5*count)+'m']=direction(c[end-1],o[end-count])
    else:
        for count in (1,5,20):
            if n>count:
                result[str(count)+'d']=change(c[-1],c[-count-1])
    span=h[-1]-l[-1]
    body=abs(c[-1]-o[-1])
    upper=h[-1]-max(c[-1],o[-1])
    lower=min(c[-1],o[-1])-l[-1]
    result['candle']=('Flat' if span==0 else 'Doji' if body<=.1*span else
        'Lower wick' if lower>=2*body and upper<body else
        'Upper wick' if upper>=2*body and lower<body else
        'Bullish engulfing' if n>1 and o[-1]<=c[-2]<o[-2]<=c[-1] and c[-1]>o[-1] else
        'Bearish engulfing' if n>1 and c[-1]<=o[-2]<c[-2]<=o[-1] and c[-1]<o[-1] else
        direction(c[-1],o[-1]))
    result['atr_pct']=round(float(100*atr/c[-1]),3)
    if not intraday or n>=3:
        result['zone']=[round(float(resistance),2),round(float(resistance+(.5 if intraday else .75)*atr),2)]
        result['extension']=round(float((c[-1]-resistance)/atr),3)
    if not intraday or n>3:
        failed=bool(np.any(c[3:-1]>resistance)) if intraday else False
        if not intraday and n>=22:
            # Was yesterday's close above its preceding resistance before falling back?
            failed=c[-2]>max(h[-22:-2]) and c[-1]<=max(h[-22:-2])
        result['breakout']=('Extended' if c[-1]>result['zone'][1] else 'Above resistance' if c[-1]>resistance
             else 'Failed close' if failed else 'Wick rejection' if h[-1]>resistance else 'Below resistance')
    if n>=5:
        k=min(n,20)
        hi,lo,px,vol=h[-k:],l[-k:],c[-k:],v[-k:]
        if vol.sum()>0:
            mult=np.divide(2*px-hi-lo,hi-lo,out=np.zeros_like(px),where=hi>lo)
            result['cmf']=round(float(np.dot(mult,vol)/vol.sum()),3)
            result['flow_bars']=k
            result['obv_delta']=int(np.dot(np.sign(np.diff(px)),vol[1:]))
    return result


def sector_row(raw, day, intraday):
    sample=raw.loc[raw.index.date<=day]
    if sample.empty or sample.index[-1].date()!=day:
        return {}
    prices=sample.close.to_numpy()
    if intraday:
        prices=sample.loc[sample.index.date==day].close.to_numpy()
        if len(prices)<6:
            return {}
        return dict(recent=change(prices[-1],prices[-4]),previous=change(prices[-4],
                    prices[-7] if len(prices)>=7 else sample.loc[sample.index.date==day].open.iloc[0]))
    if len(prices)<11:
        return {}
    return dict(recent=change(prices[-1],prices[-6]),previous=change(prices[-6],prices[-11]))


def environment(indices, breadth, bias):
    def pct(k):
        q=indices.get(k,{})
        return q.get('session_change') if not q.get('delayed') else None
    ref=pct('nifty')
    vix=pct('vix')
    # The two scanner modes use different names for the same breadth counts.
    counts=[next((breadth[k] for k in names if k in breadth),None)
            for names in [('up','advances','advance'),('down','declines','decline'),('flat','unchanged')]]
    total=sum(counts) if all(quality.finite(x) and x>=0 for x in counts) else 0
    advancing=round(100*counts[0]/total,1) if total else None
    label='Insufficient data'
    if ref is not None and total:
        label=('Broad uptrend' if bias in ('LONG','BULLISH') and advancing>=60
               else 'Broad downtrend' if bias in ('SHORT','BEARISH') and advancing<=40 else 'Mixed')
    rows=[]
    for key,name in SECTORS.items():
        x=pct(key)
        if x is None or ref is None:
            continue
        data=indices[key]
        row=dict(name=name,edge=round(x-ref,3))
        if data.get('recent') is not None and data.get('previous') is not None:
            row.update(recent=data['recent'],previous=data['previous'],
                       acceleration=round(data['recent']-data['previous'],3))
        rows.append(row)
    return dict(regime=label,advancing=advancing,vix_change=vix,
                sectors=sorted(rows,key=lambda x:-x['edge']))


def daily_rows(result,frames,benchmark,day):
    ref=benchmark.loc[benchmark.index.date<=day].close
    if len(ref)<22 or ref.index[-1].date()!=day:
        return
    for r in result['lookup']:
        sym=r['symbol']
        if sym not in frames or not r.get('breakout') or not r.get('atr'):
            continue
        daily=frames[sym]
        bars=daily.loc[daily.index.date<=day].tail(22)
        if len(bars)!=22 or not np.array_equal(bars.index.date,ref.index[-22:].date):
            continue
        features=bars_view(bars,r['breakout'],r['atr'],False)
        if '20d' in features:
            features['edge']=round(features['20d']-change(ref.iloc[-1],ref.iloc[-21]),3)
            r['research']=features
    eligible=sorted([r for r in result['lookup'] if 'research' in r],key=lambda r:-r['research']['edge'])
    for i,r in enumerate(eligible,1):
        r['research']['rank']=i


def fit(rows):
    """Regularized one-feature logistic model for net-positive simulated trades."""
    x=np.array([r[1] for r in rows],float)
    y=np.array([r[2] for r in rows],float)
    if len(x)<60 or len(set(r[0] for r in rows))<20 or min(y.sum(),len(y)-y.sum())<10 or x.std()<1e-8:
        return None
    z=np.column_stack((np.ones(len(x)),np.clip((x-x.mean())/x.std(),-4,4)))
    w=np.zeros(2)
    penalty=np.diag([0.,2.])
    for _ in range(12):
        p=1/(1+np.exp(-np.clip(z@w,-20,20)))
        w-=np.linalg.solve((z.T*(p*(1-p)))@z+penalty,z.T@(p-y)+penalty@w)
    return dict(center=float(x.mean()),scale=float(x.std()),intercept=float(w[0]),slope=float(w[1]),
                base=float(y.mean()),trained=len(rows),through=max(r[3] for r in rows))


def estimate(model,score):
    z=np.clip((float(score)-model['center'])/model['scale'],-4,4)
    return float(1/(1+np.exp(-np.clip(model['intercept']+model['slope']*z,-20,20))))


def settled_trades(rows,asof):
    """Require a dated, identified exit known by the reporting cutoff."""
    if not quality.day(asof):
        return
    seen=set()
    for r in rows:
        if not isinstance(r,dict) or not isinstance(r.get('paper'),dict):
            continue
        p=r['paper']
        session=r.get('session')
        symbol=r.get('sym')
        if not isinstance(symbol,str) or not symbol.strip() or not isinstance(p.get('ended'),str):
            continue
        end=p['ended'][:10]
        key=(session,symbol.strip().upper())
        if (p.get('state')!='closed' or p.get('version')!='owner-v1' or not quality.day(session)
                or not quality.day(end) or not session<=end<=asof or not quality.finite(p.get('net'))
                or not quality.finite(p.get('pct'))):
            continue
        if key in seen:
            continue
        seen.add(key)
        yield r


def walk(rows,asof):
    """Exclude same-day exits from each training window. Freeze for each 5-date fold."""
    data=[(r['session'],float(r['score']),int(r['paper']['net']>0),r['paper']['ended'][:10])
          for r in settled_trades(rows,asof) if quality.finite(r.get('score'))]
    dates=sorted({r[0] for r in data})
    predictions=[]
    folds=0
    for i in range(20,len(dates)-4,5):
        model=fit([r for r in data if r[3]<dates[i]])
        if model is None:
            continue
        folds+=1
        for date,score,y,_ in data:
            if dates[i]<=date<=dates[i+4]:
                predictions.append(((estimate(model,score)-y)**2,(model['base']-y)**2))
    info=dict(closed=len(data),tested=len(predictions),folds=folds,
              stage='Collecting settled trades',asof=asof)
    if predictions:
        brier,base=np.mean(predictions,axis=0)
        info.update(brier=round(float(brier),5),baseline=round(float(base),5),stage='Insufficient later tests')
        if folds>=3 and len(predictions)>=60:
            info['stage']='No validation advantage'
            model=fit(data)
            if model and brier<base:
                info.update(stage='Paper estimates only',model=model)
    return info


def predict(signals,info,session):
    model=info.get('model')
    if not model or model['through']>=session:
        return
    for row in signals:
        if row.get('side')=='BUY' and row.get('score') is not None:
            row['paper_probability']=round(estimate(model,row['score']),4)
            row['model_through']=model['through']
            row['base_probability']=round(model['base'],4)


def forecast(row):
    return {k:row[k] for k in ('paper_probability','model_through','base_probability','observed_regime','screen_v1') if k in row}


def evidence(rows,asof):
    info=walk(rows,asof)
    info['comparison']=quality.compare(rows,asof)
    settled=list(settled_trades(rows,asof))
    # Compare identical fills only. Missing execution details cannot be treated
    # as zero friction or mixed into one side of the comparison.
    pairs=[(r['session'],r['paper']['pct'],stress) for r in settled
           if (stress:=quality.stress(r['paper'])) is not None]
    if pairs:
        info['costs']=dict(n=len(pairs),days=len({d for d,_,_ in pairs}),
                           mean=round(float(np.mean([x for _,x,_ in pairs])),4),
                           doubled=round(float(np.mean([y for _,_,y in pairs])),4),
                           positive=sum(y>0 for _,_,y in pairs))
    if settled:
        values=np.array([r['paper']['pct'] for r in settled if quality.finite(r['paper'].get('pct'))])
        if len(values):
            info['risk']=dict(n=len(values),win_pct=round(float(np.mean(values>0)*100),2),
                              median=round(float(np.median(values)),3),worst=round(float(min(values)),3),
                              downside=round(float(np.sqrt(np.mean(np.minimum(values,0)**2))),3))
    info['by_regime']=[]
    for regime in ('Broad uptrend','Broad downtrend','Mixed'):
        subset=[r['paper']['pct'] for r in settled if r.get('observed_regime')==regime and quality.finite(r['paper'].get('pct'))]
        if subset:
            info['by_regime'].append(dict(name=regime,n=len(subset),avg=round(float(np.mean(subset)),3)))
    measured=[r for r in settled if quality.day(r.get('model_through'))
              and r['model_through']<r['session']
              and all(quality.finite(r.get(k)) and 0<=r[k]<=1 for k in ('paper_probability','base_probability'))]
    info['prospective']=len(measured)
    if measured:
        for key in ('paper_probability','base_probability'):
            info[key+'_error']=round(float(np.mean([(r[key]-int(r['paper']['net']>0))**2 for r in measured])),5)
        if len(measured)>=30 and info['paper_probability_error']>=info['base_probability_error']:
            info.pop('model',None)
            info['stage']='Paused · forward results below baseline'
    return info


def compact(payload):
    """Keep the primary scan available under the private bridge upload limit."""
    import json
    def size():
        return len(json.dumps(payload,separators=(',',':'),allow_nan=False).encode())
    if size()<=1450000:
        return
    payload['research_trimmed']=True
    payload.pop('charts',None)
    if size()>1450000:
        payload.pop('price_history',None)
    if size()>1450000:
        for r in payload.get('lookup',[]):
            r.pop('research',None)
