"""Separate authenticated futures research protocol. NO order or local strategy imports."""
from datetime import datetime,timezone,timedelta
from time import time_ns
import json, re, hashlib, os
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey,Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from .market import require,GateError

PROTO="QD-FUTURES-RESEARCH-1"
def now_ms():return time_ns()//1000000
def raw(x):return json.dumps(x,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
def secret(s):
    require(isinstance(s,str) and re.fullmatch("[a-f0-9]{64}",s),"invalid research credential")
    return bytes.fromhex(s)
def key(s): return hashlib.sha256(b"QD-futures-research-v1"+secret(s)).digest()
def pubkey(s): return Ed25519PrivateKey.from_private_bytes(secret(s)).public_key().public_bytes_raw().hex()
def seal(obj,write,view):
    nonce=os.urandom(12)
    data=nonce+AESGCM(key(view)).encrypt(nonce,raw(obj),PROTO.encode())
    return Ed25519PrivateKey.from_private_bytes(secret(write)).sign(data)+data
def unseal(data,public,view):
    require(type(data) is bytes and 92<len(data)<=65536,"invalid research frame")
    try:
        Ed25519PublicKey.from_public_bytes(secret(public)).verify(data[:64],data[64:])
        result=json.loads(AESGCM(key(view)).decrypt(data[64:76],data[76:],PROTO.encode()))
    except Exception: raise GateError("research signature/decryption failed") from None
    require(isinstance(result,dict),"bad research payload")
    return result

def projection(root,d):
    """Exact existing Futures Lab paper decision schema. Information only."""
    require(root in ("MES","MNQ") and isinstance(d,dict),"not a futures research decision")
    fields="signal_id name at state reason score side entry stop target contract bar".split()
    event={k:d[k] for k in fields}
    require(re.fullmatch("[a-f0-9]{64}",event["signal_id"]) and event["state"] in ("pending","rejected","filled"),"invalid research event")
    require(event["side"] in (-1,1) and isinstance(event["contract"],str),"invalid research direction/contract")
    require(event["contract"].lstrip("/").startswith(root),"research root mismatch")
    for k in ("at","bar"):
        x=datetime.fromisoformat(event[k].replace("Z","+00:00"));require(x.tzinfo is not None,"research time not UTC-aware")
    return dict(event,root=root,kind="RESEARCH_ONLY")
class Sender:
    def __init__(self,stream):
        self.stream=stream
        self.seq=0
    def envelope(self,event,hook=None):
        self.seq+=1
        return dict(protocol=PROTO,stream=self.stream,seq=self.seq,hook_ms=hook or now_ms(),published_ms=now_ms(),event=event)
class Receiver:
    def __init__(self,stream=None):
        self.stream=stream;self.last=0;self.stopped=False
    def verify(self,obj):
        try:
            require(not self.stopped and obj.get("protocol")==PROTO,"research protocol stopped")
            require(isinstance(obj["stream"],str) and bool(obj["stream"]),"bad stream")
            if self.stream is None:self.stream=obj["stream"]
            require(obj["stream"]==self.stream and type(obj["seq"]) is int and obj["seq"]==self.last+1,"research missing/duplicate sequence")
            require(type(obj["hook_ms"]) is int and type(obj["published_ms"]) is int and obj["hook_ms"]<=obj["published_ms"],"research timestamp mismatch")
            e=obj["event"]
            require(e.get("kind")=="RESEARCH_ONLY","nonresearch payload")
            event=projection(e["root"],e)
            self.last=obj["seq"]
            return event
        except Exception:
            self.stopped=True
            raise
