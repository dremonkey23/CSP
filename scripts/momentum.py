"""Read-only research panel. Never import brokerage credentials or submit orders."""
import csv,datetime as dt,math,json,statistics as st,concurrent.futures as cf,requests,os
from pathlib import Path
from zoneinfo import ZoneInfo
HERE=Path(__file__).parent;NY=ZoneInfo('America/New_York');DATE=dt.date
funds='TQQQ TECL SOXL FAS TNA LABU NUGT JNUG ERX GUSH UPRO SPXL YINN BITX ETHU SQQQ SOXS SPXU TZA FAZ NVDL TSLL QLD'.split();inverse='SQQQ SOXS SPXU TZA FAZ'.split()
def bars(k,now):
 for host in (1,2):
  try:
   url=f'https://query{host}.finance.yahoo.com/v8/finance/chart/{k}?range=2y&interval=1d';r=requests.get(url,headers={'User-Agent':'Mozilla/5.0'},timeout=7).json()['chart']['result'][0];m=r['meta'];q=r['indicators']['quote'][0];a=r['indicators']['adjclose'][0]['adjclose']
   if m['symbol']!=k or m['currency']!='USD' or m['dataGranularity']!='1d':continue
   out={}
   for i,t in enumerate(r['timestamp']):
    d=dt.datetime.fromtimestamp(t,NY).date();p=[a[i],q['close'][i],q['volume'][i],q['open'][i]]
    if d>now.date() or (d==now.date() and now.hour<17):continue
    if all(x and math.isfinite(x) and x>0 for x in p):out[str(d)]=p
   if len(out)>60:return out
  except Exception:continue
 return {}
def snapshot(now,forward=False):
 keys=['SPY','QQQ']+funds
 with cf.ThreadPoolExecutor(8) as e:D=dict(zip(keys,e.map(lambda k:bars(k,now),keys)))
 dates=sorted(D['SPY']);d=dates[-1];ref=dates[-220:];q=D['QQQ'];w=D['QLD']
 if len(ref)!=220 or any(sorted(D[k])[-220:]!=ref for k in ['QLD','QQQ']) or (now.date()-DATE.fromisoformat(d)).days>4:raise ValueError('stale or mismatched index dates')
 a=[q[t][0] for t in ref];x=[w[t][0] for t in ref];fr=max(i for i,t in enumerate(ref) if DATE.fromisoformat(t).weekday()==4);ma=st.fmean(a[-200:]);v=st.stdev([x[j]/x[j-1]-1 for j in range(fr-19,fr+1)])*math.sqrt(252);target=min(1,.20/v) if a[fr]>st.fmean(a[fr-199:fr+1]) else 0
 rows=[]
 for k in funds:
  z=D[k]
  if sorted(z)[-61:]!=ref[-61:]:continue
  seq=[z[t][0] for t in ref[-61:]];turn=st.median(z[t][1]*z[t][2] for t in ref[-20:])/1e6
  rows.append([k,round(z[d][1],2),*[round(100*(seq[-1]/seq[-1-n]-1),2) for n in (5,10,20,60)],round(turn,1),k in inverse])
 if len(rows)<18:raise ValueError('low coverage')
 import swing
 universe=[k for k in funds if k not in inverse]
 try:
  if forward and str(now.date())==d:
   board=swing.record(D,universe,location()/'swing-v3',now)
  else:
   path=location()/'swing-v3'/(d+'.json')
   board=json.loads(path.read_text()) if path.exists() else dict(swing.step(D,universe,dates),preview=True)
 except (ValueError,KeyError,OSError) as ex:
  print('Swing paused:',type(ex).__name__);board=None
 return dict(swing=board,date=d,qqq=round(q[d][1],2),ma=round(ma*q[d][1]/q[d][0],2),week=ref[fr],target=target,vol=round(v*100,1),rows=rows,missing=sorted(set(funds)-{row[0] for row in rows}),history={t:w[t] for t in ref})
def journal(s,folder,now):
 # Timestamped research decisions. Missed Fridays are never reconstructed as forward calls.
 folder.mkdir(exist_ok=True,parents=True);d=s['date'];hist=s.pop('history');path=folder/(d+'.json');files=sorted(folder.glob('????-??-??.json'));old=json.loads(files[-1].read_text()) if files else None
 if old and old['date']>d:raise ValueError('out of order')
 if path.exists():return json.loads(path.read_text())
 eq=10000.;weight=0.;action='Start in cash';gap=False
 if old:
  prev=old['date'];dates=sorted(hist);i=dates.index(prev);opening=dates[i+1];eq=old['equity'];weight=old['weight'];gap=old['gap'] or opening!=d
  a,c,_,o=hist[opening];op=a*o/c;pos=weight*eq*op/hist[prev][0];eq=eq*(1-weight)+pos
  action='Hold'
  if old['week']==prev and dt.datetime.fromisoformat(old['stamp'])>=dt.datetime.combine(DATE.fromisoformat(opening),dt.time(9,30),NY):gap=True;action='Late signal skipped'
  if old['week']==prev and dt.datetime.fromisoformat(old['stamp'])<dt.datetime.combine(DATE.fromisoformat(opening),dt.time(9,30),NY):
   delta=min(eq*old['target']-pos,(eq-pos)/1.001);pos+=delta;eq-=abs(delta)*.001;action='Friday rule applied at next open'
  cash=eq-pos;pos*=hist[d][0]/op;eq=cash+pos;weight=pos/eq
 record=dict(date=d,stamp=now.isoformat(),week=s['week'],target=s['target'],equity=eq,weight=weight,action=action,gap=gap)
 with path.open('x') as f:json.dump(record,f)
 return record
def location():return Path(os.environ.get('MOMENTUM_JOURNAL',Path.home()/'.local/share/csp-momentum/paper-v2'))
def refresh(now):
 s=snapshot(now,True);folder=location();s['journal']=journal(s,folder/'records',now)
 temp=folder/('pending-'+str(os.getpid()));temp.write_text(json.dumps(s));temp.replace(folder/'latest.json');return s

def build(out,asof):
 now=dt.datetime.now(NY);out=Path(out);root=out/'index.html';html=root.read_text();nav='<nav style="padding:12px 4%;background:#101b2c;color:#eee">CSP Radar &nbsp; / &nbsp; <a style="color:#65e2c0" href="momentum.html">Momentum Radar</a> &nbsp; · &nbsp; CSP snapshot '+str(asof)+' · verify date before use</nav>'
 try:
  s=json.loads((location()/'latest.json').read_text())
  if (now.date()-DATE.fromisoformat(s['date'])).days>4:raise ValueError('stale')
 except Exception as err:
  print('Momentum unavailable:',type(err).__name__);s={'offline':True}
 s['built']=now.isoformat();s['study']=list(csv.reader((HERE/'momentum-study.csv').open()))[1:];s['csp']=str(asof)
 page=(HERE/'momentum.html').read_text().replace('__SNAPSHOT__',json.dumps(s).replace('<','\\u003c'));(out/'momentum.html').write_text(page)
 if 'href="momentum.html"' not in html:
  if '<body>' not in html:raise ValueError('no CSP body')
  root.write_text(html.replace('<body>','<body>'+nav,1))
if __name__=='__main__':
 import sys
 if sys.argv[1:]==['--record-close']:
  now=dt.datetime.now(NY)
  print(refresh(now)['journal'])
 else:build(sys.argv[1],sys.argv[2])