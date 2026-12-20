"""Version 8. No routing, pricing decisions or database clients."""
import datetime as dt, hashlib, hmac, json, os, re, time
from decimal import Decimal
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

def check(ok):
    if not ok: raise ValueError('inconsistent paper mirror')

def now(): return time.time_ns()//1000000
def ms(value):
    t=dt.datetime.fromisoformat(value.replace('Z','+00:00'))
    check(t.tzinfo is not None)
    return int(t.timestamp()*1000)
def raw(obj):
    return json.dumps(obj,allow_nan=False,separators=(',',':'),sort_keys=True).encode()
def digest(obj):return hashlib.sha256(raw(obj)).hexdigest()
def derive(secret,label):
    check(re.fullmatch('[a-f0-9]{64}',secret))
    return hmac.digest(bytes.fromhex(secret),b'QD8/'+label,'sha256')

def seal(obj,write,view):
    iv=os.urandom(12)
    data=iv+AESGCM(derive(view,b'content')).encrypt(iv,raw(obj),b'QD8')
    return Ed25519PrivateKey.from_private_bytes(derive(write,b'sign')).sign(data)+data
def decode(frame,pk,view):
    check(type(frame) is bytes and 92<=len(frame)<=524288)
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(pk)).verify(frame[:64],frame[64:])
    return json.loads(AESGCM(derive(view,b'content')).decrypt(frame[64:76],frame[76:],b'QD8'))

def take(r,fields):return {k:r.get(k) for k in fields.split()}
def project(r):
    plan=r['plan']
    rank=(plan.get('contract_recommendation') or {}).get('selected') or {}
    out=take(r,'id track symbol session origin state contract expiry strike multiplier qty remaining opened entry_ask entry_bid entry_quote_at exit_at exit_reason exit_qty exit_status closed')
    out['strategy']=take(plan,'setup strategy strategy_family direction')
    out['ranked']=take(rank,'contract expiry strike type quantity ask bid quote_at')
    out['fills']=[take(f,'at quote_at qty bid reason') for f in r['fills']]
    out['skip_reason']=r.get('reason') if r['state']=='SKIPPED' else None
    return json.loads(raw(out))

def validate(r):
    check(all(isinstance(r[k],str) and r[k] for k in ['id','track','origin','symbol','session']))
    check(r['state'] in ['PENDING','SKIPPED','OPEN','CLOSED'])
    ms(r['origin'])
    if r['state'] in ('PENDING','SKIPPED'):
        check(not r['fills'] and not r['opened'])
        return
    code=r['contract']
    m=re.fullmatch(r'([A-Z0-9.]{1,8})([0-9]{6})([CP])([0-9]{8})',code)
    rank=r['ranked']
    check(m and code==rank['contract'].replace(' ','').upper())
    check(dt.date.fromisoformat(r['expiry']).strftime('%y%m%d')==m[2] and rank['expiry']==r['expiry'])
    check(rank['strike']==r['strike'] and Decimal(str(r['strike']))*1000==int(m[4]))
    check(rank['type']==('call' if m[3]=='C' else 'put'))
    check(type(r['qty']) is int and 0<r['qty']<=rank['quantity'] and 0<r['entry_ask']<=rank['ask'])
    check(ms(r['opened'])>=ms(r['origin']))
    left=r['qty']
    for f in r['fills']:
        check(type(f['qty']) is int and 0<f['qty']<=left and f['bid']>=0 and f['reason'])
        ms(f['at']);ms(f['quote_at'])
        left-=f['qty']
    check(left==r['remaining'] and (left==0)==(r['state']=='CLOSED'))
    check(0<=(r['exit_qty'] or 0)<=left)

def events(old,r):
    validate(r)
    if old:
        check(old['state'] in ('OPEN','PENDING'))
        for key in 'id origin symbol session track strategy ranked'.split():check(raw(old[key])==raw(r[key]))
        if old['state']=='OPEN':
            check(r['state'] in ('OPEN','CLOSED'))
            for key in 'contract expiry strike multiplier qty opened entry_ask entry_bid entry_quote_at'.split():
                check(raw(old[key])==raw(r[key]))
    prior=(old or {}).get('fills',[])
    check(raw(prior)==raw(r['fills'][:len(prior)]))
    result=[]
    def add(kind,when,qty,price=None,reason=None,index=None):
        result.append(dict(kind=kind,side="SELL TO CLOSE" if "EXIT" in kind else "BUY TO OPEN" if kind!="SKIPPED" else None,at=when,qty=qty,price=price,reason=reason,index=index))
    if not old:
        add('ENTRY_DECISION',r['origin'],r['ranked']['quantity'],r['ranked']['ask'])
    if r['state']=='SKIPPED':add('SKIPPED',None,None,reason=r['skip_reason'])
    if r['opened'] and not (old or {}).get('opened'):
        add('ENTRY_FILL',r['opened'],r['qty'],r['entry_ask'])
    new=r['fills'][len(prior):]
    if r['exit_at'] and (r['exit_at'],r['exit_reason'])!=((old or {}).get('exit_at'),(old or {}).get('exit_reason')):
        add('EXIT_DECISION',r['exit_at'],(r['exit_qty'] or 0)+sum(f['qty'] for f in new),None,r['exit_reason'])
    for i,f in enumerate(new,len(prior)):
        add('FINAL_EXIT_FILL' if i+1==len(r['fills']) and r['remaining']==0 else 'PARTIAL_EXIT_FILL',
            f['at'],f['qty'],f['bid'],f['reason'],i)
    return result

def apply(state,p):
    if p['type']=='baseline':
        for k,r in p['rows'].items():
            validate(r)
            check(r['id']==k and r['state'] in ('OPEN','PENDING'))
        if state is not None:check(raw(state)==raw(p['rows']))
        return p['rows']
    check(p['type']=='change' and state is not None)
    r=p['row'];old=state.get(r['id'])
    check(digest(old)==p['prev'] and digest(r)==p['hash'] and raw(events(old,r))==raw(p['events']))
    if r['state'] in ('CLOSED','SKIPPED'):state.pop(r['id'],None)
    else:state[r['id']]=r
    return state
