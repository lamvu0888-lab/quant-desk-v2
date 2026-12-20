"""Manual, local Practice-account snapshot. Fixed read-only ProjectX API allowlist.

No remote listener, order route, background scheduler, credential persistence, or
cloud signal input. The API key itself can trade; this client deliberately cannot.
"""
from getpass import getpass
from math import isfinite
import json
import re

import requests

BASE = "https://api.topstepx.com"
_ALLOWED = frozenset((
    "/api/Auth/loginKey",
    "/api/Account/search",
    "/api/Contract/search",
    "/api/Position/searchOpen",
))

class ObserverError(RuntimeError):
    pass


def _number(value, *, integral=False):
    if isinstance(value,bool) or not isinstance(value,(float,int)) or not isfinite(value):
        raise ObserverError("Invalid response number")
    if integral and (value<=0 or not float(value).is_integer()):
        raise ObserverError("Invalid response quantity or identifier")
    return int(value) if integral else float(value)


class PracticeObserver:
    def __init__(self, session=None):
        self._http = session if session is not None else requests.Session()
        self._http.trust_env = False
        self._token = None

    def close(self):
        self._token=None
        self._http.close()

    def _request(self, route, payload):
        if route not in _ALLOWED:
            raise ObserverError("Endpoint not allowed by read-only observer")
        if route != "/api/Auth/loginKey" and not self._token:
            raise ObserverError("Authenticate first")
        headers = {"Accept":"application/json"}
        if route != "/api/Auth/loginKey":
            headers["Authorization"]="Bearer "+self._token
        try:
            response=self._http.post(BASE+route,json=payload,headers=headers,
                                     timeout=(3,8),allow_redirects=False)
            if response.status_code!=200:
                raise ObserverError(f"ProjectX request failed (HTTP {response.status_code})")
            body=response.json()
        except (requests.RequestException, ValueError):
            raise ObserverError("ProjectX request unavailable or invalid JSON") from None
        if not isinstance(body,dict) or body.get("success") is not True or body.get("errorCode")!=0:
            raise ObserverError("ProjectX refused request")
        return body

    def login(self, username, api_key):
        self._token=None
        if not username.strip() or not api_key.strip():
            raise ObserverError("Missing credentials")
        body=self._request("/api/Auth/loginKey",{"userName":username,"apiKey":api_key})
        token=body.get("token")
        if not isinstance(token,str) or not token:
            raise ObserverError("Missing session token")
        self._token=token

    def practice_accounts(self):
        body=self._request("/api/Account/search",{"onlyActiveAccounts":True})
        accounts=body.get("accounts")
        if not isinstance(accounts,list):
            raise ObserverError("Invalid account list")
        # Official Practice label plus explicit rejection of a returned live flag.
        # This is not an order authorization check; it is a read-only scope filter.
        return [{"id":_number(a["id"],integral=True),"name":a["name"]}
                for a in accounts if isinstance(a,dict) and isinstance(a.get("name"),str)
                and re.search(r"\bPRACTICE\b",a["name"],re.I)
                and a.get("simulated") is not False and a.get("isVisible") is True]

    def snapshot(self, practice_id):
        practice_id=_number(practice_id,integral=True)
        if practice_id not in {a["id"] for a in self.practice_accounts()}:
            raise ObserverError("Account is not a verified visible Practice account")
        contracts={}
        for root in ("MES","MNQ"):
            response=self._request("/api/Contract/search",{"searchText":root,"live":False})
            rows=response.get("contracts")
            if not isinstance(rows,list):
                raise ObserverError("Invalid contract list")
            for c in rows:
                if not isinstance(c,dict):
                    continue
                name=c.get("name")
                cid=c.get("id")
                if isinstance(name,str) and isinstance(cid,str) and re.fullmatch(root+r"[HMUZ]\d{1,2}",name.upper()):
                    if cid in contracts and contracts[cid]!=(root,name):
                        raise ObserverError("Ambiguous contract identity")
                    contracts[cid]=(root,name)
        body=self._request("/api/Position/searchOpen",{"accountId":practice_id})
        positions=body.get("positions")
        if not isinstance(positions,list):
            raise ObserverError("Invalid position list")
        result=[]
        unmatched=0
        for p in positions:
            if not isinstance(p,dict) or p.get("accountId")!=practice_id:
                raise ObserverError("Position account mismatch")
            contract=contracts.get(p.get("contractId"))
            if not contract:
                unmatched+=1
                continue
            side={1:"LONG",2:"SHORT"}.get(p.get("type"))
            if not side:
                raise ObserverError("Unknown position side")
            price=_number(p.get("averagePrice"))
            if price<=0:
                raise ObserverError("Invalid average price")
            result.append({"root":contract[0],"contract":contract[1],"side":side,
                           "qty":_number(p.get("size"),integral=True),"average_price":price})
        return {"mode":"PRACTICE_READ_ONLY","positions":result,"unmatched_positions":unmatched}


def main():
    observer=PracticeObserver()
    try:
        username=input("TopstepX username: ").strip()
        observer.login(username,getpass("TopstepX API key (hidden): "))
        accounts=observer.practice_accounts()
        if not accounts:
            raise ObserverError("No visible Practice account found")
        print("Practice accounts (local only):")
        for i,a in enumerate(accounts,1):
            print(f"{i}. {a['name']}")
        index=int(input("Select Practice account number: "))
        if not 1<=index<=len(accounts):
            raise ObserverError("Invalid account selection")
        print(json.dumps(observer.snapshot(accounts[index-1]["id"]),indent=2))
    except (ObserverError, ValueError, KeyError, KeyboardInterrupt) as exc:
        print(str(exc) if isinstance(exc,ObserverError) else "Observation stopped",flush=True)
        return 1
    finally:
        observer.close()
    return 0


if __name__=="__main__":
    raise SystemExit(main())
