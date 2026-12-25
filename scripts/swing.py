"""Independent close-only paper sandbox. No broker or execution API."""
import math,statistics as st,datetime as dt,json,fcntl,os
from zoneinfo import ZoneInfo
NY=ZoneInfo('America/New_York')
FEE=.001

def step(data,universe,dates,old=None):
    day=dates[-1]; prev=dates[-2]; ref=dates[-200:]
    if len(ref)!=200 or ref!=sorted(set(ref)): raise ValueError('calendar')
    for k in ['QQQ','SPY',*universe]:
        if any(t not in data[k] or len(data[k][t])!=4 or not all(math.isfinite(x) and x>0 for x in data[k][t]) for t in ref): raise ValueError('missing or bad bars: '+k)
    if old and old['date']!=prev: raise ValueError('journal gap')
    cash=old['cash'] if old else 10000.; p=dict(old['position']) if old and old['position'] else None
    trades=list(old['trades']) if old else []; pending=old['order'] if old else None
    if p and pending: raise ValueError('conflict')
    if p or pending:
        k=p['ticker'] if p else pending
        a,c,_,o=data[k][day]; op=o*a/c
        if p:
            p['units']*=p['last']/data[k][prev][0]
            if p['exit']:
                proceeds=p['units']*op*(1-FEE);cash+=proceeds
                trades.append(dict(ticker=k,start=p['start'],end=day,reason=p['exit'],pnl=proceeds-p['cost'],price=o));p=None
        else:
            cost=cash*.25;cash-=cost
            p=dict(ticker=k,start=day,cost=cost,units=cost/(op*(1+FEE)),entry=o,age=0,exit=None)
        if p:
            p['last']=a;p['age']+=1;p['value']=a*p['units'];p['openPL']=p['value']-p['cost']
            basis=p['cost']/(1+FEE)/p['units']*c/a;p['stop']=basis*.92;p['target']=basis*1.2
            p['exit']='Stop' if c<=p['stop'] else 'Target' if c>=p['target'] else 'Time' if p['age']>=15 else None
    q=[data['QQQ'][t][0] for t in ref];risk=q[-1]>st.mean(q)
    if p and not risk and not p['exit']:p['exit']='Trend lost'
    rows=[]
    for k in universe:
        z=data[k];v=[z[t][0] for t in ref];r=[v[-1]/v[-1-n]-1 for n in (5,10,20,60)]
        liquid=st.median(z[t][1]*z[t][2] for t in ref[-20:])>=20000000
        if not liquid:continue
        tests=[x>0 for x in r]+[r[2]>q[-1]/q[-21]-1]
        missing=[n for n,b in zip(['5D','10D','20D','60D','beat QQQ over 20D'],tests) if not b]
        if len(missing)<=1:rows.append(dict(ticker=k,score=20*sum(tests),missing=missing,r20=round(r[2]*100,2),ref=z[day][1]))
    rows.sort(key=lambda x:(-x['score'],-x['r20'],x['ticker']))
    order=rows[0]['ticker'] if risk and not p and rows and rows[0]['score']==100 else None
    eq=cash+(p['value'] if p else 0);real=sum(t['pnl'] for t in trades)
    if not math.isclose(eq,10000+real+(p['openPL'] if p else 0),abs_tol=.00001):raise ValueError('ledger imbalance')
    return dict(date=day,cash=cash,equity=eq,position=p,order=order,risk=risk,rows=rows,real=real,trades=trades)

def record(data,universe,folder,now):
    dates=sorted(data['SPY']);day=dates[-1];now=now.astimezone(NY)
    if day!=str(now.date()) or now.hour<17:raise ValueError('not current close')
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        files=sorted(folder.glob('????-??-??.json'));old=json.loads(files[-1].read_text()) if files else None
        if old and old['date']==day:return old
        state=step(data,universe,dates,old);state['stamp']=now.isoformat()
        tmp=folder/'pending';dest=folder/(day+'.json')
        with tmp.open('w') as f:json.dump(state,f,allow_nan=False);f.flush();os.fsync(f.fileno())
        os.link(tmp,dest);tmp.unlink();return state
