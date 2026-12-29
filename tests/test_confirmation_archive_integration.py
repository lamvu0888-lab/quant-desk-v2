"""Real journal/immutable scan persistence; PostgreSQL only on disposable localhost."""
import os
import uuid
from copy import deepcopy
import pytest

from test_entry_context_archive import fixture,get,NOW
from paper_scan_health import save,KIND,SCOPE
from paper_evidence import EVENT
from research_journal import Journal

def exercise(journal):
    p,s,m=fixture(); base=deepcopy(s)
    s["_entry_context_v1"]=get(p,s,m)
    save(journal,[("SPX",NOW,s)])
    latest=journal.records("SPX",KIND,scope=SCOPE)[0]["payload"]
    assert "entry_context_v1" not in latest and "_entry_context_v1" not in latest
    assert latest==base
    events=journal.records("SPX",EVENT,scope="2026-12-29")
    assert len(events)==1
    ctx=events[0]["payload"]["entry_context_v1"]
    assert ctx["gamma"]["value"]==100000.
    assert ctx["candidate_refs"]==["entry:SPX:one","rotation:SPX:two"]
    assert not journal.records("SPX","candidate")
    assert not journal.records("SPX","early_paper_entry")
    # A duplicate scan cannot replace already archived context.
    s["_entry_context_v1"]["gamma"]["value"]=99999.
    save(journal,[("SPX",NOW,s)])
    assert journal.records("SPX",EVENT,scope="2026-12-29")[0]["payload"]["entry_context_v1"]["gamma"]["value"]==100000.

def test_sqlite(tmp_path):
    exercise(Journal(tmp_path/"isolated.db",dsn=""))

def test_postgres(tmp_path):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict,make_conninfo
    from psycopg import sql
    dsn=os.getenv("QUANT_DESK_TEST_PG_DSN")
    if not dsn:pytest.skip("requires disposable PostgreSQL")
    config=conninfo_to_dict(dsn)
    if config.get("host") not in ("localhost","127.0.0.1","::1") or config.get("dbname")!="qd_test":
        pytest.skip("requires isolated local qd_test")
    database="qd_context_"+uuid.uuid4().hex
    with psycopg.connect(dsn,autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:exercise(Journal(tmp_path/"unused.db",dsn=make_conninfo(dsn,dbname=database)))
        finally:admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
