from datetime import datetime, timezone, timedelta
from unittest.mock import Mock
from types import SimpleNamespace
import sqlite3
import pytest
from futures_lab import worker, evidence_store_r5 as S
from research_journal import Journal

@pytest.mark.parametrize("mode",["normal","disabled","clock_error","commit_failure","autocommit","close_failure"])
def test_commit_bound(tmp_path,monkeypatch,mode):
    j=Journal(tmp_path/"test.db",dsn="")
    base=datetime.now(timezone.utc)
    time=[0]
    class DB(sqlite3.Connection):
        def execute(self,*a,**k):
            time[0]+=800
            return super().execute(*a,**k)
        def commit(self):
            if mode=="commit_failure": raise RuntimeError("commit")
            time[0]+=12
            super().commit()
        def close(self):
            super().close()
            if mode=="close_failure": raise RuntimeError("close")
    connect=sqlite3.connect
    def sample():
        if mode=="clock_error": raise RuntimeError("clock")
        return base+timedelta(milliseconds=time[0]),time[0]*1000000
    mgr=Mock()
    with monkeypatch.context() as m:
        m.setattr(sqlite3,"connect",lambda *a,**kw:connect(*a,**kw,factory=DB,isolation_level=None if mode=="autocommit" else ""))
        m.setattr(S,"stamp",Mock(side_effect=sample))
        m.setattr(S,"active",lambda _:None)
        def run():worker.save(j,"MES","2037-03-02",base,{},evidence_ticket=None if mode=="disabled" else (mgr,{}))
        if mode in ("commit_failure","close_failure"):
            with pytest.raises(RuntimeError):run()
        else:run()
        if mode=="disabled": S.stamp.assert_not_called()
    with j.connection() as db:
        assert db.execute("select count(*) from qd25_observation").fetchone()[0]==int(mode!="commit_failure")
    if mode=="normal":
        lo,hi=mgr.submit.call_args.args[-2:]
        assert (lo[1],hi[1])==(800000000,812000000)
        mgr.fail.assert_not_called()
    else:
        mgr.submit.assert_not_called()
        if mode!="disabled":mgr.fail.assert_called()

@pytest.mark.parametrize("autocommit,status,accepted",[(False,"INTRANS",True),(True,"INTRANS",False),(False,"IDLE",False),(False,"INERROR",False)])
def test_psycopg_status_contract(autocommit,status,accepted):
    db=SimpleNamespace(autocommit=autocommit,info=SimpleNamespace(transaction_status=SimpleNamespace(name=status)))
    manager=Mock()
    def synthetic(*args,commit_probe,**kwargs):
        commit_probe(db)
        manager.submit.assert_not_called()
        return 'saved'
    assert S.record_save(synthetic,None,'MNQ','day',None,{},verified_receipt=False,ticket=(manager,{}),worker_file='')=='saved'
    assert manager.submit.called==accepted
    assert manager.fail.called!=accepted
