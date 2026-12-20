"""Local-only SignalR JSON protocol, fixed official user/market hosts. Read-only subscription.
The implementation is fixture tested; actual gateway handshake must be validated on Windows.
"""
import json
from time import monotonic
from urllib.parse import quote
from websockets.sync.client import connect
from .market import GateError,require

SEP="\x1e"
METHODS={
    "user":{"SubscribeAccounts","SubscribeOrders","SubscribePositions","SubscribeTrades"},
    "market":{"SubscribeContractQuotes","SubscribeContractTrades"},
}
def records(raw):
    require(isinstance(raw,str) and len(raw)<=1048576 and raw.endswith(SEP),"invalid SignalR frame")
    try: result=[json.loads(x) for x in raw[:-1].split(SEP)]
    except (ValueError,TypeError): raise GateError("invalid SignalR JSON") from None
    require(all(isinstance(x,dict) for x in result),"invalid SignalR record")
    return result

class Hub:
    def __init__(self,which,token,connector=connect):
        require(which in METHODS and bool(token),"hub configuration invalid")
        self.which=which
        self.socket=None
        self.pending=[]
        self.invocations={}
        self.serial=0
        try:
            url="wss://rtc.topstepx.com/hubs/"+which+"?access_token="+quote(token,safe="")
            self.socket=connector(url,additional_headers={"Authorization":"Bearer "+token},proxy=None,
                                 open_timeout=8,close_timeout=1,ping_interval=15,ping_timeout=10,max_size=1048576)
            self.socket.send(json.dumps({"protocol":"json","version":1})+SEP)
            message=records(self.socket.recv(timeout=8))
            require(message[0]=={},"SignalR handshake refused")
            self.pending.extend(message[1:])
        except Exception:
            self.close()
            raise GateError("SignalR connection/handshake failed; no retry") from None
    def close(self):
        if self.socket:
            try:self.socket.close()
            except Exception:pass
            self.socket=None
    def subscribe(self,method,*args):
        require(method in METHODS[self.which],"not a read-only subscription")
        self.serial+=1
        i=str(self.serial)
        self.invocations[i]=method
        self.socket.send(json.dumps(dict(type=1,invocationId=i,target=method,arguments=list(args)))+SEP)
    def next(self,timeout=5):
        if not self.pending:
            try:self.pending.extend(records(self.socket.recv(timeout=timeout)))
            except TimeoutError: return None
            except Exception: raise GateError("SignalR transport stopped") from None
        msg=self.pending.pop(0)
        t=msg.get("type")
        if t==3:
            i=msg.get("invocationId")
            require(i in self.invocations and not msg.get("error"),"subscription rejected")
            # Gateway may return a result enum; nonzero means failure.
            result=msg.get("result")
            require(result is None or (type(result) is int and result==0),"subscription result unverified")
            del self.invocations[i]
            return None
        if t==6:
            self.socket.send('{"type":6}'+SEP)
            return None
        if t==7 or msg.get("target")=="GatewayMarketDataReplaced":
            raise GateError("hub closed or market session replaced")
        require(t==1 and isinstance(msg.get("target"),str) and isinstance(msg.get("arguments"),list),"unexpected SignalR message")
        return msg["target"],msg["arguments"]
