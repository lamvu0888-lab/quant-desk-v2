"""Isolated option draft protocol. No order transport or command execution."""
import datetime as dt
import hashlib
import json
import math
import re
import secrets
import sqlite3
import threading
import time
from decimal import Decimal
from pathlib import Path


def now():
    return time.time_ns()/1e6


def steady():
    return time.perf_counter_ns()/1e6


def require(ok, code='INVALID'):
    if not ok:
        raise ValueError(code)


def number(x):
    return type(x) in (float, int) and math.isfinite(x)


def units(n, scale):
    return number(n) and 0 < n < 100000 and Decimal(str(n))*scale == int(Decimal(str(n))*scale)


FIELDS = set('id created expires strategy symbol code expiration strike option_type order_side quantity order_type limit_price reference_bid reference_ask environment source zone evidence received validated'.split())
LABELS = 'code symbol expiration strike option_type order_side quantity order_type limit_price'.split()
def validate(i, t):
    require(type(i) is dict and set(i)==FIELDS, 'SCHEMA')
    require(i['environment']=='MOCK' and i['source'] in ('Demo','Paper snapshot') and
            i['zone']=='America/New_York' and i['evidence']=='OCC+terms', 'ENVIRONMENT')
    demo=i['source']=='Demo'
    require(isinstance(i['id'],str) and re.fullmatch(r'demo-[\w.:-]{1,90}' if demo else r'paper-[\w+.:-]{1,160}-\d{1,8}',i['id'],re.ASCII))
    require(isinstance(i['strategy'],str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._/+()&:-]{0,99}', i['strategy']))
    require(all(type(i[k]) is int for k in ('created','received','validated','expires')))
    require(0 < i['created']<=i['received']<=i['validated']<=t+1 and
            i['validated']<i['expires']<=i['created']+(30000 if demo else 5000), 'CLOCK')
    require(t < i['expires'], 'EXPIRED')
    require(i['symbol'] in ('SPY','QQQ','SPX','SPXW') and i['option_type'] in ('CALL','PUT') and units(i['strike'],1000),'CONTRACT')
    require(isinstance(i['expiration'],str) and re.fullmatch('20[0-9]{2}-[0-9]{2}-[0-9]{2}',i['expiration']),'EXPIRY')
    exp=dt.date.fromisoformat(i['expiration'])
    # Conservative fallback on Windows without an IANA tz database. Paper expiry
    # and session eligibility are checked by QDFlow + the gateway before dispatch.
    require(exp >= dt.datetime.fromtimestamp(t/1000,dt.timezone.utc).date(),'EXPIRY')
    code=f"{i['symbol']}{exp:%y%m%d}{i['option_type'][0]}{round(i['strike']*1000):08}"
    require(i['code']==code,'CONTRACT')
    require(i['order_side'] in ('SELL TO CLOSE','BUY TO OPEN') and type(i['quantity']) is int and
            1<=i['quantity']<=2 and i['order_type']=='LIMIT','TERMS')
    require(units(i['limit_price'],100) and units(i['reference_bid'],100) and
            units(i['reference_ask'],100) and i['reference_ask']>=i['reference_bid'],'PRICE')
    if not demo and i['order_side']=='BUY TO OPEN':
        require(i['limit_price']<=i['reference_ask'],'CEILING')


def compare(ticket, i, strings=False, before=False):
    require(type(ticket) is dict and set(ticket)==set(LABELS+['account']) and ticket['account']=='MOCK-1','ACCOUNT')
    for k in LABELS:
        v=ticket[k]
        if strings:
            require(type(v) is str and len(v)<=40,'READBACK')
            if k in ('strike','quantity','limit_price'):
                digits={'quantity':r'[12]','strike':r'\d{1,5}(?:\.\d{1,3})?','limit_price':r'\d{1,5}\.\d{2}'}[k]
                require(re.fullmatch(digits,v,re.ASCII),'READBACK')
                v=float(v)
        if k=='limit_price' and before:
            require(units(v,100),'PRICE')
            continue
        require(type(v) is not bool and v==i[k],{
            'order_side':'SIDE','quantity':'QUANTITY','order_type':'TYPE','limit_price':'LIMIT'
        }.get(k,'CONTRACT'))


def demo(root='SPY',exp='2027-01-15',strike=722,right='CALL',side='SELL TO CLOSE',qty=1,limit=1.20):
    t=int(now())
    return dict(id='demo-'+secrets.token_hex(16),created=t,received=t,validated=t,expires=t+30000,
        strategy='Bid rehearsal',symbol=root,expiration=exp,strike=strike,option_type=right,
        code=root+exp.replace('-','')[2:]+right[0]+f'{round(strike*1000):08}',order_side=side,
        quantity=qty,order_type='LIMIT',limit_price=limit,reference_bid=1.23,reference_ask=1.26,
        environment='MOCK',source='Demo',zone='America/New_York',evidence='OCC+terms')


class Lab:
    """Single slot, single lease, no retries. All public operations run under lock."""
    def __init__(self, folder, mode):
        self.lock=threading.RLock()
        self.mode=mode
        self.path=Path(folder)
        self.path.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.db=sqlite3.connect(self.path/'rehearsal.sqlite3',check_same_thread=False)
        self.db.execute('CREATE TABLE IF NOT EXISTS seen (digest TEXT PRIMARY KEY, at INTEGER)')
        self.db.execute('CREATE TABLE IF NOT EXISTS evidence (n INTEGER PRIMARY KEY, data TEXT NOT NULL)')
        self.db.commit()
        self.job=None
        self.stopped=False
        self.pad_at=self.web_at=-1e15
        self.web_stage='offline'
        self.rows=[]
        self.error=''
        self.n=0

    def save(self, reason, job=None):
        i=job['i'] if job else {}
        ok=reason=='VERIFIED'
        timing=job['timing'] if job else {}
        if job:
            timing['host_end']=now()
        duration=round(timing['T10']-timing['T2'],3) if ok and self.mode=='C' else None
        if ok and self.mode=='B':
            duration=round(timing['T10']-timing['T5'],3)
        row=dict(mode=self.mode,id=i.get('id','') if i.get('source')=='Demo' else (job['digest'][:16] if job else ''),
            code=i.get('code',''),limit_price=i.get('limit_price'),verified_code=i.get('code') if ok else '',
            verified_limit=i.get('limit_price') if ok else None,ok=ok,reason=reason,ms=duration,
            timing=timing,method='isolated-browser-events',retries=0,
            host_ms=round(steady()-job['mono'],3) if job else None,
            symbol=i.get('symbol',''),strategy=i.get('strategy',''),source=i.get('source',''),
            event_counts=job.get('counts',{}) if job else {}, sequence=self.n+1)
        with self.db:
            self.db.execute('INSERT INTO evidence(data) VALUES(?)',(json.dumps(row,allow_nan=False),))
            self.db.execute('DELETE FROM evidence WHERE n <= (SELECT MAX(n)-10000 FROM evidence)')
        self.n+=1
        self.rows=(self.rows+[row])[-300:]
        self.error='' if ok else reason
        return row

    def end(self, reason):
        j,self.job=self.job,None
        if j:
            self.save(reason,j)
            self.web_stage='reset'
        return {'stage':'complete' if reason=='VERIFIED' else 'blocked','ok':reason=='VERIFIED','reason':reason}

    def stop(self):
        self.stopped=True
        self.end('STOPPED')
        return {'stage':'stopped'}

    def expire(self):
        if self.job:
            j=self.job
            if now()>=j['i']['expires'] or steady()>=j['deadline']:
                self.end('EXPIRED')
            elif steady()-self.web_at>1200:
                self.end('TERMINAL_LOST')
            elif abs(now()-j['timing']['T4']-(steady()-j['mono']))>150:
                self.end('CLOCK')

    def status(self):
        self.expire()
        return dict(stage='stopped' if self.stopped else self.job['stage'] if self.job else self.web_stage,
                    terminal=steady()-self.web_at<1200,pad=steady()-self.pad_at<3500,
                    queue=int(bool(self.job)),error=self.error,n=self.n,latest=self.rows[-1] if self.rows else None)

    def put(self,i,sent=None):
        self.expire()
        t,mono=now(),steady()
        require(not self.stopped,'STOPPED')
        try:
            validate(i,t)
            if sent is not None:
                require(type(sent) is int and i['created']<=sent<=i['received']+3500,'CLOCK')
            digest=hashlib.sha256(i['id'].encode()).hexdigest()
            # Consume IDs even when the single slot is busy or the terminal is absent.
            with self.db:
                self.db.execute('DELETE FROM seen WHERE at<?',(t-86400000,))
                self.db.execute('INSERT INTO seen VALUES(?,?)',(digest,int(t)))
            require(not self.job,'BUSY')
            require(self.web_stage=='idle' and steady()-self.web_at<1200,'EMPTY_TERMINAL_REQUIRED')
            require(steady()-self.pad_at<3500,'PAD_OFFLINE')
        except (ValueError,TypeError,OverflowError,sqlite3.IntegrityError) as ex:
            code='DUPLICATE' if isinstance(ex,sqlite3.IntegrityError) else str(ex)
            self.save(code if re.fullmatch('[A-Z_]{2,35}',code) else 'INVALID')
            return False
        timing={'T0':i['created'],'T4':t}
        if self.mode=='C':
            timing.update(T2=i['received'],T3=i['validated'])
            if sent is not None: timing['gateway_sent']=sent
        else:
            timing.update(T1=t)
        self.job=dict(i=i.copy(),digest=digest,lease=secrets.token_hex(16),stage='pending',claimed=False,
                      timing=timing,mono=mono,deadline=mono+i['expires']-t,ticket=None,checked=set())
        self.error=''
        return True

    def web(self, data):
        self.expire()
        self.web_at=steady()
        if self.stopped: return {'stage':'stopped'}
        if not self.job:
            if data.get('stage')=='idle' and not data.get('lease'):
                self.web_stage='idle'
            else:
                self.web_stage='reset'
            return {'stage':self.web_stage}
        j=self.job
        if data.get('stage')=='idle' and j['stage']=='pending' and not data.get('lease'):
            return {'stage':'arm','lease':j['lease'],'intent':j['i']}
        try:
            require(data.get('lease')==j['lease'],'WRONG_WINDOW')
            stage=data.get('stage')
            if stage=='blocked':
                r=data.get('reason','')
                return self.end(r if type(r)==str and r!='VERIFIED' and re.fullmatch('[A-Z_]{2,50}',r) else 'BLOCKED')
            require(data.get('submissions')==0 and data.get('strict') is True,'UNSAFE')
            require(stage in {'pending':['ready'],'ready':['ready','draft'],'draft':['draft','verified'],'verified':['verified']}[j['stage']],'SEQUENCE')
            if stage=='ready':
                require(data.get('ticket') is None,'OCCUPIED')
            else:
                require(j['claimed'] and 'ready' in j['checked'],'UNCLAIMED')
                if stage=='verified': require('draft' in j['checked'],'UNCLAIMED')
                compare(data.get('ticket'),j['i'],before=stage=='draft')
                j['ticket']=data['ticket']
            if stage!=j['stage']:
                times=data['timing']
                for k in {'ready':['T6'],'draft':['T7','T8'],'verified':['T9','T10']}[stage]:
                    v=times.get(k)
                    require(number(v) and max(j['timing'].get('T'+str(x),0) for x in range(4,int(k[1:])))<=v+2 and v<now()+50,'TIMING')
                    j['timing'][k]=v
                if stage=='verified':
                    events=data['events']
                    require(type(events)==list and len(events)<=80,'EVENTS')
                    counts={}
                    for e in events:
                        if e.get('trusted') is True:
                            key=e.get('target','')+'_'+e.get('name','')
                            if re.fullmatch(r'(bid|limit)_[a-z]{2,20}',key): counts[key]=counts.get(key,0)+1
                    require(counts.get('bid_click')==1 and all(counts.get(k) for k in
                            ('bid_pointerdown','limit_keydown','limit_input','limit_change')),'EVENTS')
                    j['counts']=counts
                j['stage']=stage
            return {'stage':'active'}
        except (TypeError,KeyError,ValueError,AttributeError) as exc:
            return self.end(str(exc) if re.fullmatch('[A-Z_]{2,35}',str(exc)) else 'READBACK')

    def pad(self, op, data):
        self.expire()
        if self.stopped or op=='stop': return self.stop()
        self.pad_at=steady()
        j=self.job
        if op=='next':
            require(not data,'SCHEMA')
            if not j or j['stage']!='ready' or j['claimed']: return {'stage':'idle'}
            j['claimed']=True
            j['timing']['T5']=now()
            if self.mode=='B': j['timing']['T2']=j['timing']['T5']
            return {'stage':'ready','lease':j['lease'],'intent':j['i'],'price':format(j['i']['limit_price'],'.2f')}
        if not j or not j['claimed'] or data.get('lease')!=j['lease']:
            return {'stage':'blocked','reason':'LEASE'}
        if op=='abort': return self.end('ABORT')
        if op=='check':
            j['checked'].add(j['stage'])
            if j['stage']=='ready': j['timing'].setdefault('target_recheck',now())
            return {'stage':j['stage'],'ticket':j['ticket'],'reason':''}
        if op=='finish':
            try:
                require(j['stage']=='verified' and 'verified' in j['checked'],'SEQUENCE')
                compare(data.get('ticket'),j['i'],strings=True)
                require(now()<j['i']['expires'] and steady()<j['deadline'],'EXPIRED')
            except (ValueError,TypeError) as exc:
                return self.end(str(exc) if re.fullmatch('[A-Z_]{2,35}',str(exc)) else 'READBACK')
            return self.end('VERIFIED')
        raise ValueError('OP')
