"""Offline fake-transport tests: never contact ProjectX."""
from types import SimpleNamespace
import pytest
from topstep_lab.readonly import PracticeObserver, ObserverError, BASE

class Session:
    def __init__(self, answers):
        self.answers=iter(answers)
        self.calls=[]
    def post(self,url,**kw):
        self.calls.append((url,kw))
        ans=next(self.answers)
        return SimpleNamespace(status_code=ans[0],json=lambda:ans[1])
    def close(self):
        pass

def ok(**fields):
    return (200,dict(success=True,errorCode=0,**fields))

def accounts():
    return [dict(id=1,name="PRACTICE",isVisible=True,simulated=True),
            dict(id=2,name="Express Funded",isVisible=True,simulated=True),
            dict(id=3,name="PRACTICE",isVisible=True,simulated=False)]

def test_practice_snapshot_and_no_writes():
    http=Session([ok(token="fixture-token"),ok(accounts=accounts()),
                  ok(contracts=[dict(id="mes-id",name="MESH27")]),
                  ok(contracts=[dict(id="mnq-id",name="MNQH27")]),
                  ok(positions=[dict(accountId=1,contractId="mes-id",type=1,size=1,averagePrice=6000),
                                dict(accountId=1,contractId="mnq-id",type=2,size=2,averagePrice=25000),
                                dict(accountId=1,contractId="other",type=1,size=1,averagePrice=1)])])
    client=PracticeObserver(http)
    client.login("fixture-user","fixture-key")
    snapshot=client.snapshot(1)
    assert snapshot["mode"]=="PRACTICE_READ_ONLY"
    assert [x["root"] for x in snapshot["positions"]]==["MES","MNQ"]
    assert snapshot["positions"][1]["side"]=="SHORT" and snapshot["unmatched_positions"]==1
    assert all(not kw["allow_redirects"] for _,kw in http.calls)
    assert all(url.startswith(BASE) for url,_ in http.calls)
    assert not any("/Order/" in url for url,_ in http.calls)
    with pytest.raises(ObserverError, match="not allowed"):
        client._request("/api/Order/place",{})
    assert len(http.calls)==5

@pytest.mark.parametrize("account_id",[2,3,99])
def test_refuse_nonpractice(account_id):
    http=Session([ok(token="fixture-token"),ok(accounts=accounts())])
    client=PracticeObserver(http)
    client.login("fixture","key")
    with pytest.raises(ObserverError,match="not a verified"):
        client.snapshot(account_id)
    assert len(http.calls)==2

def test_redirect_and_refusal():
    http=Session([(302,{})])
    client=PracticeObserver(http)
    with pytest.raises(ObserverError,match="HTTP 302"):
        client.login("fixture","key")
    assert client._token is None
