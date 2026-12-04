"""Authenticated refresh, freshness and throttle recovery use deterministic clocks."""
from datetime import datetime, timedelta, timezone
import base64
import json
from unittest.mock import Mock

import pytest

from paper_watchlist import HEALTH_KIND, MAX_BACKOFF, PaperWatchlist, watchlist_source
from research_journal import Journal


NOW = datetime(2026,12,4,14,31,tzinfo=timezone.utc)


def reply(status, body=None, **headers):
    out = Mock(status_code=status, headers=headers, text="")
    out.json.return_value = body
    return out


def policy(symbols, revision):
    values = {"enabled":True, "symbols":symbols, "features":{s:["monitor","paper"] for s in symbols}}
    return {"sha":revision,"encoding":"base64","content":base64.b64encode(json.dumps(values).encode()).decode()}


def make_watch(tmp_path, token="fixture"):
    config = {"MONITOR_GITHUB_REPO":"example/desk","MONITOR_GITHUB_TOKEN":token}
    src = watchlist_source(lambda k, default="":config.get(k,default))
    journal = Journal(tmp_path/"w.db",dsn="")
    tick = [0.]
    watch = PaperWatchlist(journal,src,ticking=lambda:tick[0])
    def check(seconds):
        tick[0] = seconds
        return watch.refresh(lambda: NOW+timedelta(seconds=seconds))
    def status():
        rows = journal.records("DESK",HEALTH_KIND,scope="watchlist")
        assert len(rows)==1
        return rows[0]["payload"]
    return watch,check,status


def test_conditional_revalidation_preserves_real_revision_and_expires_on_throttle(tmp_path,monkeypatch):
    watch,check,status=make_watch(tmp_path)
    http=Mock(side_effect=[reply(200,policy(["AMD"],"rev1"),ETag='"abc"'),reply(304),
                           reply(403,**{"Retry-After":"120"}),reply(200,policy(["NVDA"],"rev2"),ETag='"xyz"')])
    monkeypatch.setattr("paper_watchlist.requests.get",http)
    assert check(0) and watch.allows("AMD")
    assert http.call_args.kwargs["headers"]["Authorization"]=="Bearer fixture"
    assert "If-None-Match" not in http.call_args.kwargs["headers"]
    assert check(30) and http.call_args.kwargs["headers"]["If-None-Match"]=='"abc"'
    assert status()["revision"]=="rev1" and status()["last_success_at"]==(NOW+timedelta(seconds=30)).isoformat()
    assert not check(60) and status()["status"]=="retrying" and watch.allows("AMD")
    assert not check(121) and not watch.permissions() and http.call_count==3
    assert check(180) and watch.symbols("paper")==("NVDA",) and http.call_count==4
    assert status()["revision"]=="rev2" and watch.next_attempt==210


@pytest.mark.parametrize("status_code", [401,403,404,302])
def test_revocation_clears_cached_grant_and_validator_immediately(tmp_path,monkeypatch,status_code):
    watch,check,status=make_watch(tmp_path)
    http=Mock(side_effect=[reply(200,policy(["SPY"],"old"),ETag='"cached"'),reply(status_code),
                           reply(200,policy(["IWM"],"new"),ETag='"resumed"')])
    monkeypatch.setattr("paper_watchlist.requests.get",http)
    assert check(0)
    assert not check(30) and not watch.ready() and not status()["valid_until"]
    assert check(60) and "If-None-Match" not in http.call_args.kwargs["headers"]
    assert watch.allows("IWM") and not watch.allows("SPY")


def test_missing_auth_and_restart_do_not_restore_permissions(tmp_path, monkeypatch):
    watch,check,status=make_watch(tmp_path)
    http=Mock(return_value=reply(200,policy(["SPY"],"saved"),ETag='"tag"'))
    monkeypatch.setattr("paper_watchlist.requests.get",http)
    assert check(0) and watch.ready()
    fresh,check_again,status=make_watch(tmp_path,token="")
    assert not check_again(5) and not fresh.ready() and not fresh.permissions()
    assert http.call_count==1
    assert status()["revision"]=="saved" and status()["last_success_at"]==NOW.isoformat() and not status()["authenticated"]


def test_transient_backoff_is_bounded_and_short_poll_never_fetches(tmp_path,monkeypatch):
    watch,check,_=make_watch(tmp_path)
    http=Mock(return_value=reply(503))
    monkeypatch.setattr("paper_watchlist.requests.get",http)
    for expected in (30,60,120,240,MAX_BACKOFF,MAX_BACKOFF):
        mark=watch.next_attempt
        assert not check(mark) and watch.next_attempt-mark==expected
        n=http.call_count
        assert not check(mark+1) and http.call_count==n


@pytest.mark.parametrize("state", ["disabled", "superseded", "permission_removed_during_quote"])
def test_standalone_comparison_rechecks_intent_at_fill(tmp_path, monkeypatch, state):
    import paper_engine as pe
    from tests.test_paper_dashboard import PLAN, START
    j=Journal(tmp_path/"paper.db",dsn="")
    advisor=Mock()
    advisor.session_plan.return_value={"state":"ready","id":"new" if state=="superseded" else "first"}
    book=pe.PaperLedger(j,comparison_advisor=advisor)
    book.start(START)
    plan=dict(PLAN,standalone_abc=True, gemini={"plan_id":"first"})
    j.insert("compare","SPY","gemini_entry",str(START.date()),START,{"plan":plan})
    with j.connection() as db:
        book.ingest(db)
        trade,=book.rows(db)
        assert trade["state"]=="PENDING"
    if state=="disabled":
        book.comparison_advisor=None
    allowed=[True]
    def attempt(row,*args,**kwargs):
        assert state!="disabled"
        row.update(state="OPEN",mark_bid=2.,entry_ask=2.05,qty=1)
        if state=="permission_removed_during_quote":
            allowed[0]=False
    monkeypatch.setattr(pe,"attempt_entry",attempt)
    monkeypatch.setattr(pe,"Desk",lambda *args,**kwargs:None)
    pe.PaperWorker(book,None,None,lambda:START,permission_check=lambda symbol,feature:allowed[0]).poll()
    with j.connection() as db:
        row,=book.rows(db)
    assert row["state"]=="SKIPPED" and not row["fills"]
    assert {"disabled":"disabled","superseded":"superseded","permission_removed_during_quote":"permission changed"}[state] in row["reason"]


@pytest.mark.parametrize("commit,expected", [("B" * 40, "b" * 40), ("abcdef0", None),
                                            ("private-value", None), ("", None)])
def test_heartbeat_reports_only_full_worker_commit_even_on_failure(tmp_path, monkeypatch, commit, expected):
    monkeypatch.setenv("RENDER_GIT_COMMIT", commit)
    watch, check, status = make_watch(tmp_path)
    monkeypatch.setattr("paper_watchlist.requests.get", Mock(side_effect=[
        reply(200, policy(["SPY"], "a" * 40)), reply(401)]))
    assert check(0) and status()["worker_revision"] == expected
    assert status()["grants"]["paper"] == ["SPY"]
    assert not check(30) and status()["worker_revision"] == expected and status()["grants"] is None
    assert not watch.current(watch.capture("SPY"))


@pytest.mark.parametrize("change", ["same_revision", "new_revision", "expired_and_restored"])
def test_scan_binds_revision_and_grants_before_slow_reads(tmp_path, monkeypatch, change):
    import paper_abc_scheduler as scheduler
    from paper_scan_health import latest

    first, new = "a" * 40, "b" * 40
    monkeypatch.setenv("RENDER_GIT_COMMIT", "c" * 40)
    watch, check, status = make_watch(tmp_path)
    restored = change == "expired_and_restored"
    response = reply(200, policy(["SPY"], new)) if change == "new_revision" else reply(304)
    monkeypatch.setattr("paper_watchlist.requests.get", Mock(side_effect=[
        reply(200, policy(["SPY"], first), ETag='"policy"'), response]))
    assert check(0)

    clock = [NOW]

    def load_workspace(ctx, **kwargs):
        elapsed = 91 if restored else 30
        clock[0] = NOW + timedelta(seconds=elapsed)
        assert check(elapsed)
        return {}

    run = Mock(return_value={"symbol":"SPY","status":"WAIT"})
    monkeypatch.setattr(scheduler, "monitor_dte", lambda *args:0)
    monkeypatch.setattr(scheduler, "_pick_pair", lambda ctx,*args:(ctx,{},[]))
    monkeypatch.setattr(scheduler, "read_workspace", load_workspace)
    monkeypatch.setattr(scheduler, "build_decision", lambda *args,**kwargs:({"symbol":"SPY"},))
    monkeypatch.setattr("monitor_engine.process_paper_scan", run)
    monkeypatch.setattr("kli_worker.record_scan", Mock(return_value={}))
    scheduler.scan_plans(None, None, None, None, now_fn=lambda:clock[0], review_journal=watch.journal, watchlist=watch)
    _, scan, _ = latest(watch.journal, "SPY", clock[0])
    assert scan["scan_watchlist_revision"] == first and scan["scan_started_at"] == NOW.isoformat()
    assert scan["scan_worker_revision"] == "c" * 40 and scan["scan_grants"] == ["monitor", "paper"]
    if change == "same_revision":
        run.assert_called_once()
        assert scan["phase"] == "evaluated"
    else:
        run.assert_not_called()
        assert scan["phase"] == "stale_watchlist" and not scan["refs"]
    assert status()["revision"] == (new if change == "new_revision" else first)
