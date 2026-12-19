"""Ephemeral synthetic QD1 source for development testing, never a real account."""
import base64,os,secrets,time,json,threading
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from websockets.sync.server import serve
key=os.urandom(32)
def frame():
 t=int(time.time()*1000)
 exp=time.strftime('%Y-%m-%d',time.gmtime(t/1000+604800))
 code='SPY'+exp.replace('-','')[2:]+'C00722000'
 contract=dict(root='SPY',expiration=exp,strike=722,option_type='CALL',settlement='PHYSICAL',multiplier=100)
 raw=dict(schema_version='1.0',instrument_id=code,contract=contract,underlying='SPY',environment='MOCK',execution_mode='MOCK',signal_id='paper-fixture-'+secrets.token_hex(6)+'-1',strategy='EMA',action='ENTER_CALL',order_type='LIMIT',limit=1.26,quantity=1,permissions=['MOCK_LONG'],seq=1,created=t,market_time=t,_sent=t,signal_validity_seconds=5,reference_bid=1.23,reference_ask=1.26,maximum_entry_price=1.26,underlying_price=722,score=70,accounts=['MOCK-001'],source='Paper snapshot',regime='trend',stop=721,target=724)
 return dict(seq=1,source_ok=True,paper=True,connected=True,halt=False,mode='Observer',wall=t,now=t,targets=raw['accounts'],policy=dict(age=2500,ttl=5000,rr=1,adverse=.1,spread=.35,liquidity=1,fee=.65,score=60,contracts=2),accounts={'MOCK-001':dict(status='ACTIVE',cash=50000,room=2000,positions={},symbols=['SPY'],types=['LIMIT'],limits={})},book={code:dict(instrument_id=code,eligible=True,contract=contract,underlying='SPY',at=t,bid_size=2,ask_size=3,spot=722,regime='trend',bid=1.23,ask=1.26)},paused=[],orders=[],seen=[raw])
def handler(ws):
 challenge=secrets.token_hex(24);ws.send(challenge);aes=AESGCM(key)
 def receive(n):
  d=ws.recv(timeout=5)
  return json.loads(aes.decrypt(d[:12],d[12:],f'QD1/{challenge}/client/{n}'.encode()))
 assert receive(1)['op']=='hello'
 for n in range(1,4):
  state=frame()
  if n==1:state.update(seq=0,seen=[])
  nonce=os.urandom(12)
  ws.send(nonce+aes.encrypt(nonce,json.dumps(state).encode(),f'QD1/{challenge}/server/{n}'.encode()))
  if n==1:time.sleep(.2)
  else:break
 try:
  for i in range(2,7):assert receive(i)['op']=='ping'
 except Exception:pass
def start():
 server=serve(handler,'127.0.0.1',8769,origins=['http://127.0.0.1:8776'],compression=None)
 threading.Thread(target=server.serve_forever,daemon=True).start()
 return server,base64.b64encode(key).decode()
