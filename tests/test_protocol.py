"""Offline protocol and rejection tests. No Windows registry or brokerage access."""
import io, time, json, struct, subprocess, sqlite3, os
from pathlib import Path
import pytest
import session
from host import packet, recv, parse
from core import Lab, demo, compare, validate, now


@pytest.fixture
def lab(tmp_path):
    x=Lab(tmp_path,'C')
    x.web({'stage':'idle','lease':''})
    x.pad('next',{})
    yield x
    x.db.close()


def arm(lab,i=None):
    i=i or demo()
    assert lab.put(i)
    r=lab.web(dict(stage='idle',lease=''))
    lease=r['lease']
    state=dict(stage='ready',lease=lease,submissions=0,strict=True,ticket=None,timing={'T6':now()})
    assert lab.web(state)['stage']=='active'
    claim=lab.pad('next',{})
    assert claim['lease']==lease and claim['intent']==i
    assert lab.pad('next',{})=={'stage':'idle'}
    assert lab.pad('check',dict(lease=lease))['stage']=='ready'
    return state

def filled(lab):
    s=arm(lab)
    i=lab.job['i']
    t={k:i[k] for k in 'symbol code expiration strike quantity order_type order_side option_type limit_price'.split()}
    t['account']='MOCK-1'
    t['limit_price']=1.23
    s.update(stage='draft',ticket=t)
    s['timing'].update(T7=now(),T8=now())
    assert lab.web(s)['stage']=='active'
    assert lab.pad('check',dict(lease=s['lease']))['stage']=='draft'
    s['ticket']['limit_price']=1.2
    s['timing'].update(T9=now(),T10=now())
    s.update(stage='verified',events=[dict(target=key.split('_')[0],name=key.split('_')[1],trusted=True) for key in
        ['bid_pointerdown','bid_click','limit_keydown','limit_input','limit_change']])
    assert lab.web(s)['stage']=='active'
    assert lab.pad('check',dict(lease=s['lease']))['stage']=='verified'
    assert not lab.rows
    return dict(lease=s['lease'],ticket={k:str(v) if k!='limit_price' else '1.20' for k,v in t.items()})


@pytest.mark.parametrize('delta',[
 {'quantity':3},{'quantity':True},{'symbol':'SPXW'},{'strike':722.001},{'option_type':'PUT'},
 {'expiration':'2027-01-22'},{'limit_price':0},{'limit_price':1.201},{'limit_price':float('nan')},
 {'reference_ask':1.1},{'code':'SPX270115C00722000'},{'strategy':'<bad>'},{'order_type':'MARKET'},
 {'order_side':'SELL TO OPEN'},{'created':False},{'expires':0},{'environment':'FUNDED'},{'trigger':1},
 {'url':'invalid'},{'source':'Unknown'},{'zone':'UTC'},{'evidence':'estimated'}, {'strategy':''},
 {'received':1},{'validated':1},{'symbol':'SOX'},{'id':'paper-test-0'}, {'reference_bid':False}
])
def test_invalid(lab,delta):
    assert not lab.put({**demo(),**delta})
    assert lab.job is None and lab.pad('next',{})['stage']=='idle'

@pytest.mark.parametrize('field','code expiration symbol strike option_type order_side account quantity order_type limit_price'.split())
def test_independent_readback(lab,field):
    d=filled(lab)
    d['ticket'][field]={'limit_price':'1.23','strike':'723','quantity':'2','order_side':'SELL TO OPEN'}.get(field,'OTHER')
    assert not lab.pad('finish',d)['ok'] and lab.job is None
    assert lab.pad('finish',d)['stage']=='blocked'
    assert all(not r['ok'] for r in lab.rows)


def test_commit_once(lab):
    d=filled(lab)
    assert lab.pad('finish',d)['ok']
    assert lab.pad('finish',d)['stage']=='blocked'
    assert len(lab.rows)==1 and lab.rows[0]['ok'] and lab.rows[0]['verified_limit']==1.20


def test_duplicate_restart(lab,tmp_path):
    i=demo()
    assert lab.put(i)
    lab.stop()
    other=Lab(tmp_path,'C')
    other.web({'stage':'idle'})
    other.pad('next',{})
    assert other.job is None and not other.put(i) and other.error=='DUPLICATE'
    other.db.close()


def test_stale(lab):
    i=demo()
    for k in ('created','validated','received','expires'): i[k]-=31000
    assert not lab.put(i) and lab.error=='EXPIRED'


def test_occupied(lab):
    i=demo()
    assert lab.put(i)
    assert not lab.put(demo()) and lab.error=='BUSY' and lab.job['i']==i
    assert not lab.put(i) and lab.error=='DUPLICATE'


def test_stop(lab):
    s=arm(lab)
    lab.stop()
    assert lab.job is None
    assert lab.pad('check',dict(lease=s['lease']))['stage']=='stopped'
    with pytest.raises(ValueError): lab.put(demo())
    assert lab.rows[-1]['reason']=='STOPPED'


def test_expiry_after_claim(lab):
    s=arm(lab)
    lab.job['deadline']=0
    assert lab.pad('check',dict(lease=s['lease']))['stage']=='blocked'
    assert lab.error=='EXPIRED'


def test_lost_heartbeat(lab):
    s=arm(lab)
    lab.web_at=0
    assert lab.status()['queue']==0 and lab.error=='TERMINAL_LOST'


@pytest.mark.parametrize('bad',[{'lease':'old'},{'submissions':1},{'strict':False},{'ticket':{'code':'other'}},
    {'stage':'blocked','reason':'VERIFIED'},{'stage':'verified','ticket':None}])
def test_web_fault(lab,bad):
    s=arm(lab)
    assert lab.web({**s,**bad})['stage']=='blocked'
    assert not lab.rows[-1]['ok']


def test_bad_lease(lab):
    d=filled(lab)
    assert lab.pad('finish',dict(d,lease='stale'))['stage']=='blocked'
    assert not lab.rows


@pytest.mark.parametrize('b',[b'[]',b'{"a":1,"a":2}',b'{"a":NaN}',b'{"b":Infinity}',b''])
def test_bad_messages(b):
    with pytest.raises(ValueError):recv(io.BytesIO(struct.pack('=I',len(b))+b))


def test_packet():
    assert recv(io.BytesIO(packet({'op':'status'})))=={'op':'status'}
    with pytest.raises(ValueError):recv(io.BytesIO(struct.pack('=I',65535)))


def test_ledger_projection(lab):
    x=json.loads(subprocess.check_output(['node',str(Path(__file__).with_name('paper.cjs')),'--fixture']))
    s=arm(lab,x)
    assert lab.job['i']['symbol']=='SPXW' and lab.job['i']['order_side']=='BUY TO OPEN'
    assert lab.web({**s,'stage':'blocked','reason':'SIDE_MISMATCH'})['reason']=='SIDE_MISMATCH'
    assert 'paper-test' not in json.dumps(lab.rows)


def test_learning(lab,tmp_path):
    from collect import transfer
    assert lab.pad('finish',filled(lab))['ok']
    target=tmp_path/'out'
    assert transfer(tmp_path,target)==1
    fact=json.loads((target/'learning-C-demo.json').read_text())
    assert fact['version']=='2.4.0' and fact['rows'][0]['outcome']=='match'
    assert 'MOCK-' not in str(fact) and 'SPY' not in str(fact)
    assert json.loads((target/'panel-C.json').read_text())['rows'][0]['verified_limit']==1.2
    with pytest.raises(FileExistsError):transfer(tmp_path,target)
