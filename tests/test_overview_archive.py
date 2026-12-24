"""Offline read-only dashboard projection. No decision helpers or remote calls."""
import json
import pytest
from research_journal import Journal
from overview_archive import days,project,stamp,archive,rth_bounds

DAY="2026-12-23"
MODEL=DAY+"T17:20:21+00:00"
RECEIVED=DAY+"T17:24:28.955396+00:00"
AT=DAY+"T17:25:27.495110+00:00"


def sample(symbol="SPX", scope="0 DTE · "+DAY):
    signal=dict(symbol=symbol,session=DAY,processed=AT,version="3.0-shadow.3",preview=False,
                freshness={"gamma":MODEL},quality={"gamma":"modeled"},features={"gex":-4590000000})
    return dict(signal=signal,model="2.8.6",scope=scope,context={"gex":-4590000000}),dict(
        state="Verified",model_at=MODEL,received_at=RECEIVED)


@pytest.mark.parametrize("symbol",["SPX","SPY","QQQ"])
@pytest.mark.parametrize("scope",["0 DTE · "+DAY,"All DTE","1 DTE · 2026-12-24"])
def test_cutoff(symbol,scope):
    row,receipt=sample(symbol,scope)
    def view(cut=stamp(AT)):
        return project(symbol,DAY,[(AT,row)],[(AT,receipt)],cut)["events"]
    assert not view(stamp(AT)-1)
    event,=view()
    assert event[1]==scope and event[3]==-4590000000
    assert [round((event[0]-event[i])/1000) for i in (2,4)]==[306,59]
    for key,value in (("state","Unknown"),("model_at",AT),("received_at",None),
                      ("received_at",DAY+"T17:25:28Z"),("received_at",DAY+"T17:00:00Z")):
        original=receipt[key]
        receipt[key]=value
        assert view()[0][2:5]==[None]*3
        receipt[key]=original
    row["context"]["gex"]=1
    assert view()[0][2] is None
    row["model"]="unknown"
    assert not view()


def test_cash_calendar():
    assert rth_bounds("2026-12-24")[1].isoformat()=="2026-12-24T18:00:00+00:00"
    assert rth_bounds("2026-12-25") is None
    assert days("2026-12-28")[1:3]==["2026-12-24",DAY]
    assert len(days(DAY))==20


def test_sql_readonly(tmp_path):
    db=Journal(tmp_path/"test.sqlite",dsn="")
    row,receipt=sample()
    with db.connection() as c:
        for kind,payload in [("v3_scan",row),("paper_scan_event",{"dealer":receipt})]:
            c.execute("INSERT INTO qd25_observation VALUES (?,?,?,?,?,?,NULL)",
                      (kind,"SPX",kind,DAY,AT,json.dumps(payload)))
    before=db.path.read_bytes()
    result=archive(db,str(db.path),"SPX",DAY)
    assert result["events"][0][4]==stamp(RECEIVED)
    assert db.path.read_bytes()==before
    class Down:
        def connection(self):
            raise RuntimeError("never expose DSN")
    assert list(archive(Down(),"down","SPX",DAY))==["issue"]
