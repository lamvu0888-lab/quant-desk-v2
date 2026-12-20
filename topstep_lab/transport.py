"""Official REST only. Read-only by default; no network execution route is exported."""
from datetime import timedelta
from getpass import getpass
from time import perf_counter_ns
import re
import requests
from .market import require, GateError, resolve

BASE="https://api.topstepx.com"
READ=frozenset(("/api/Auth/loginKey","/api/Auth/validate","/api/Account/search",
                "/api/Contract/search","/api/History/retrieveBars","/api/Position/searchOpen","/api/Order/searchOpen"))
class ReadOnlyAPI:
    def __init__(self, session=None):
        self.session=session if session is not None else requests.Session()
        self.session.trust_env=False
        self._token=None
        self.timings=[]
    def close(self):
        self._token=None
        self.session.close()
    def call(self, route, body):
        require(route in READ,"endpoint disabled: read-only")
        require(route=="/api/Auth/loginKey" or bool(self._token),"authenticate first")
        headers={"Accept":"application/json"}
        if route!="/api/Auth/loginKey": headers["Authorization"]="Bearer "+self._token
        start=perf_counter_ns()
        try:
            r=self.session.post(BASE+route,json=body,headers=headers,timeout=(3,8),allow_redirects=False)
            require(r.status_code==200,f"API HTTP {r.status_code}")
            result=r.json()
        except (requests.RequestException,ValueError):
            raise GateError("API request failed; no retry") from None
        finally:
            self.timings.append({"stage":"REST response","route":route,"ms":(perf_counter_ns()-start)/1e6})
        require(isinstance(result,dict) and result.get("success") is True and result.get("errorCode")==0,"API rejected response")
        return result
    def login(self, username, key):
        self._token=None
        require(bool(username.strip() and key.strip()),"missing credentials")
        token=self.call("/api/Auth/loginKey",dict(userName=username,apiKey=key))["token"]
        require(isinstance(token,str) and bool(token),"missing JWT")
        self._token=token
    def accounts(self):
        rows=self.call("/api/Account/search",{"onlyActiveAccounts":True})["accounts"]
        require(isinstance(rows,list),"account schema mismatch")
        return [r for r in rows if practice_label(r)]
    def contract(self,root):
        return resolve(root,self.call("/api/Contract/search",{"searchText":root,"live":False})["contracts"])
    def history(self,c,start,end):
        return self.call("/api/History/retrieveBars",dict(contractId=c.id,live=False,
            startTime=start.isoformat(),endTime=end.isoformat(),unit=2,unitNumber=1,limit=1500,includePartialBar=False))["bars"]
    def inspect(self, account):
        require(practice_label(account),"Practice identity not verified")
        i=account["id"]
        require(any(r["id"]==i and r["name"]==account["name"] for r in self.accounts()),"Practice account changed")
        positions=self.call("/api/Position/searchOpen",{"accountId":i})["positions"]
        orders=self.call("/api/Order/searchOpen",{"accountId":i})["orders"]
        require(isinstance(positions,list) and isinstance(orders,list),"account response invalid")
        require(all(isinstance(r,dict) and r.get("accountId")==i for r in positions+orders),"account response mismatch")
        return {"positions":len(positions),"orders":len(orders)}
def practice_label(r):
    return (isinstance(r,dict) and type(r.get("id")) is int and r["id"]>0
            and isinstance(r.get("name"),str) and bool(re.search(r"\bPRACTICE\b",r["name"],re.I))
            and not re.search(r"\b(COMBINE|EXPRESS|FUNDED|LIVE|EVALUATION)\b",r["name"],re.I)
            and r.get("isVisible") is True and r.get("simulated") is not False)
def confirmed_practice(rest,hub):
    """REST label alone cannot authorize an order. Hub explicitly documents simulated flag."""
    return (practice_label(rest) and practice_label(hub)
            and rest["id"]==hub["id"] and rest["name"]==hub["name"]
            and hub.get("simulated") is True and rest.get("canTrade") is True and hub.get("canTrade") is True)
