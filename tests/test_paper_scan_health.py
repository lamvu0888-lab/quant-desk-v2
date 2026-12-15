from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

from streamlit.testing.v1 import AppTest

import paper_abc_scheduler as scheduler
from decision_flow import apply_model_gate
from paper_scan_health import KIND, SCOPE, latest, save, summary
from research_journal import Journal


NOW = datetime(2026, 12, 4, 16, 10, tzinfo=timezone.utc)


def test_premium_review_and_missing_exact_quote_have_distinct_worker_status():
    plan = {"status": "ENTER SHORT", "premium_review_required": True, "blocks": [], "missing": []}
    model = {"p_tp1": .002, "ev_ci": [-.05, -.005], "baseline_ev_ci": [-.02, .009],
             "baseline_p_tp1": 0., "stress_p_tp1": .002}
    held = apply_model_gate(plan, model)
    assert held["status"] == "GET READY"
    assert summary("evaluated", evaluated=True, early=held)["original_reasons"] == [
        "Executable option premium requires review"]
    missing_quote = {"missing": ["Awaiting a current exact-expiry option quote."]}
    assert summary("evaluated", evaluated=True, early=missing_quote)["original_reasons"] == [
        "Executable exact-expiry quote required"]


def test_latest_only_cannot_be_overwritten_by_older_or_marked_recent_later(tmp_path):
    journal = Journal(path=tmp_path / "health.sqlite3", dsn="")
    missing = summary("no_prices")
    ready = summary("evaluated")
    save(journal, [("SPX", NOW, ready), ("SPX", NOW-timedelta(seconds=5), missing)])
    assert latest(journal, "SPX", NOW) == (NOW, ready, True)
    assert latest(journal, "SPX", NOW+timedelta(minutes=4)) == (NOW, ready, False)
    assert latest(journal, "SPX", NOW-timedelta(seconds=5)) == (None, None, False)
    assert len(journal.records("SPX", KIND, scope=SCOPE)) == 1
    assert not journal.records("SPX", "candidate")


def test_health_distinguishes_delayed_inputs_and_never_stores_raw_reasons():
    health = summary("evaluated", source="Schwab", attempts=[
        {"source":"Schwab", "reasons":["Waiting for fresh completed Schwab cash candles. fake-secret"],
         "minute_close":NOW.isoformat()},
        {"source":"Webull", "reasons":["Waiting for a fresh Webull price. private-error"]},
    ], plan={"feed_timing":{"flow_state":"Flow late", "flow_at":NOW.isoformat()}},
        early={"status":"WAIT", "confirmation_modes":{"status":"GET READY"}},
        kli={"status":"AVOID"}, evaluated=True)
    assert [row["status"] for row in health["cash"]] == [
        "Completed cash candles not verified", "Cash quote not verified"]
    assert health["flow"] == "Flow late" and health["original"] == "WAIT"
    assert health["early"] == "GET READY" and health["kli"] == "AVOID"
    assert "fake-secret" not in str(health) and "private-error" not in str(health)


def test_worker_saves_per_ticker_no_readable_pair_without_making_candidates(tmp_path, monkeypatch):
    journal = Journal(path=tmp_path / "health.sqlite3", dsn="")
    journal.insert("scopes", "DESK", "watch_permissions", "watchlist", NOW,
                   {"monitor":["SPX","SPY","QQQ"], "paper":["SPX","SPY","QQQ"]})
    monkeypatch.setattr(scheduler, "monitor_dte", lambda *args: 0)
    monkeypatch.setattr(scheduler, "Desk", lambda symbol,*args,**kw:
                        SimpleNamespace(ticker=symbol, now=NOW, price_provider="Webull"))
    monkeypatch.setattr(scheduler, "_pick_pair", lambda ctx,*args:
                        (ctx, None, [{"source":"Webull","reasons":["Waiting for a fresh Webull price."]}]))
    read = Mock()
    monkeypatch.setattr(scheduler, "read_workspace", read)
    from test_paper_abc_scheduler import fresh_watch
    for ready in (True, False):
        scheduler.scan_plans(None, None, None, None, now_fn=lambda:NOW, review_journal=journal,
                            watchlist=fresh_watch(ready=ready, paper=("SPX","SPY","QQQ"), ai=()))
        for symbol in ("SPX","SPY","QQQ"):
            _, payload, recent = latest(journal,symbol,NOW)
            assert recent and payload["phase"] == ("no_prices" if ready else "stale_watchlist")
            assert not journal.records(symbol,"candidate")
    read.assert_not_called()


def test_trade_plan_status_panel_renders_without_implying_a_fill(tmp_path):
    path = tmp_path / "ui.sqlite3"
    journal = Journal(path=path, dsn="")
    save(journal, [("SPX", NOW, summary("no_prices", attempts=[
        {"source":"Schwab","reasons":["Waiting for fresh completed Schwab cash candles."]}]))])
    app = AppTest.from_string(f'''
from datetime import datetime
from types import SimpleNamespace
import streamlit as st
from paper_scan_health import panel
from research_journal import Journal
st.session_state["paper_scan_health_view"] = True
panel(SimpleNamespace(preview=False, journal=Journal(path={str(path)!r}, dsn=""),
                      ticker="SPX", now=datetime.fromisoformat({NOW.isoformat()!r})))
''').run()
    assert not app.exception
    assert any("No provider returned readable" in m.value for m in app.markdown)
    assert any("not fills" in c.value for c in app.caption)


def test_cash_provider_states_receipts_and_denied_pressure_remain_distinct():
    from cash_pair import CASH_STATES
    for code in CASH_STATES:
        attempt = {"source":"Schwab", "quote_state":code, "candle_state":code,
                   "quote_at":NOW, "quote_received_at":NOW, "minute_close":NOW, "bar_received_at":NOW}
        record = summary("evaluated", attempts=[attempt])
        assert record["cash"][0]["quote_state"] == record["cash"][0]["candle_state"] == code
        assert record["cash"][0]["bar_received_at"] == record["cash"][0]["quote_received_at"] == NOW.isoformat()

    plan = {"symbol":"SPX", "bar":NOW, "flow_diagnostics":{"1m":{"source":"Tradytics", "status":"fresh",
            "confirmation":"contrary", "received_at":NOW}}, "pressure_diagnostics":{
            "ES":{"status":"denied", "source":"Webull"}, "MES":{"status":"unverified", "source":"Webull"}}}
    record = summary("evaluated", plan=plan, attempts=[{"source":"Schwab","cash_codes":["worker_source_unconfigured"]}])
    assert record["cash"][0]["status"] == "Cash source unconfigured on paper worker"
    assert record["feeds"]["1m"]["confirmation"] == "contrary"
    assert record["pressure"]["ES"]["state"] == "denied"
    assert record["pressure"]["MES"]["state"] == "unverified"


def test_queued_candidate_joins_only_its_own_ledger_and_carries_into_next_scan(tmp_path):
    import json
    from paper_engine import PaperLedger
    from paper_scan_health import INTENTS, worker_status

    journal = Journal(path=tmp_path/"health.sqlite", dsn="")
    PaperLedger(journal).start(NOW)
    ident = "entry:Schwab:0:SPX:2026-12-04T16:09:00+00:00:Breakout close"
    selected = {"status":"ENTER LONG", "paper_intent_id":ident}
    save(journal,[("SPX", NOW, summary("evaluated", early=selected, evaluated=True))])
    get = lambda t:worker_status(journal,"SPX",t)["families"]["original"]
    assert get(NOW)["phase"] == "candidate queued"

    def ledger(state, *, symbol="SPX", contract=None, ask=None, opened=None, key=ident, msg=""):
        trade = {"state":state, "track":"Original", "reason":msg, "entry_ask":ask, "contract":contract,
                 "opened":opened, "symbol":symbol}
        with journal.connection() as db:
            db.execute("INSERT OR REPLACE INTO qd_paper_trade VALUES(?,?,?,?,?,?)",
                (key,NOW.isoformat(),"2026-12-04",NOW.isoformat(),state,json.dumps(trade)))
    code = "SPXW261204C06000000"
    ledger("OPEN", key="another-intent", contract=code,ask=1,opened=NOW.isoformat())
    assert get(NOW)["phase"] == "candidate queued"
    for contract, ask, opened in ((code,-1,NOW),("SPY261204C06000000",1,NOW),
                                  (code,1,NOW+timedelta(minutes=2)),("private-content",1,NOW)):
        ledger("OPEN", contract=contract,ask=ask,opened=opened.isoformat())
        assert get(NOW)["last_intent"]["blocker"] == "Fill evidence unverified"
        assert contract not in str(get(NOW))
    ledger("SKIPPED", symbol="QQQ",msg="private-error")
    assert get(NOW)["phase"] == "candidate queued"
    ledger("SKIPPED", msg="private-error")
    assert get(NOW)["phase"] == "fill rejected" and "private-error" not in str(get(NOW))
    ledger("SKIPPED",msg="Fill window elapsed · Executable ask exceeds the ranked entry limit")
    assert get(NOW)["blockers"] == ["Fill window elapsed · Executable ask exceeds the ranked entry limit"]
    after = NOW+timedelta(minutes=1)
    save(journal,[("SPX",after,summary("evaluated",early={"status":"WAIT","missing":["ticker cooldown"]},evaluated=True))])
    assert get(after)["phase"] == "setup rejected" and get(after)["last_intent"]["phase"] == "fill rejected"
    ledger("OPEN",contract=code,ask=1,opened=NOW.isoformat())
    assert get(after)["last_intent"]["contract"] == code
    assert len(journal.records("SPX",INTENTS)) == 1
    assert get(after+timedelta(days=1))["last_intent"] is None


def test_health_authorization_expires_without_a_later_worker_scan(tmp_path):
    from paper_scan_health import worker_status
    journal = Journal(path=tmp_path/"health.sqlite",dsn="")
    journal.insert("allow","DESK","watch_permissions","watchlist",NOW,{"paper":["SPX"],"monitor":["SPX"]})
    journal.insert("verified","DESK","paper_watchlist_health","watchlist",NOW,
                   {"status":"ready","authenticated":True,"revision":"a"*40,"checked_at":NOW.isoformat(),
                    "grants":{"monitor":["SPX"],"paper":["SPX"]},"worker_revision":"b"*40,
                    "last_success_at":NOW.isoformat(),"valid_until":(NOW+timedelta(minutes=1)).isoformat()})
    save(journal,[("SPX",NOW,{**summary("stale_watchlist"), "scan_grants":["monitor","bogus"],
                             "scan_watchlist_revision":"9"*40,"scan_worker_revision":"8"*40,
                             "scan_started_at":NOW.isoformat()})])
    state=worker_status(journal,"SPX",NOW)
    assert state["scan_grants"] == ["monitor"]
    assert state["scan_watchlist_revision"] == "9"*40
    assert state["scan_worker_revision"] == "8"*40 and state["permissions"]["worker_revision"] == "b"*40
    assert state["permissions"]["paper_allowed"] is True
    assert state["permissions"]["revision"] == "a"*40
    assert state["families"]["original"]["phase"] == "not scanned"
    stale=worker_status(journal,"SPX",NOW+timedelta(minutes=2))["permissions"]
    assert stale["status"] == "stale" and stale["verified"] is False and stale["paper_allowed"] is None


def test_abc_job_identity_and_real_publication_are_independent_of_trading_phase(tmp_path):
    import json
    from gemini_advisor import AdvisorQueue
    from paper_scan_health import worker_status
    from tests.test_gemini_paper import daily_plan, inputs
    journal=Journal(path=tmp_path/"health.sqlite",dsn="")
    queue=AdvisorQueue(journal)
    queue.start()
    plan, read, now=inputs()
    record=daily_plan(plan,read,now,"A")
    symbol,day=plan["symbol"],plan["session"]
    source=plan["source"]
    get=lambda:worker_status(journal,symbol,now)["abc"]["state"]
    save(journal,[(symbol,now,summary("evaluated",source=source))])
    with journal.connection() as db:
        queue.enqueue(db,"job","plan",symbol,day,now,record["input"])
    assert get() == "queued"
    def update(state,result=None,data=None):
        with journal.connection() as db:
            db.execute("UPDATE qd_gemini_job SET state=?,result=?,input=?",
                       (state,json.dumps(result) if result is not None else None,json.dumps(data or record["input"])))
    update("failed")
    assert get() == "failed"
    update("ready",{})
    assert get() == "unverified"
    update("ready",record["legs"],{**record["input"],"symbol":"SPX"})
    assert get() == "unverified"
    update("ready",record["legs"],{**record["input"],"as_of":(now+timedelta(seconds=1)).isoformat()})
    assert get() == "unverified"
    update("ready",{**record["legs"],"B":{**record["legs"]["B"],"trigger":123}})
    assert get() == "unverified"
    update("ready",record["legs"])
    assert get() == "published"
    save(journal,[(symbol,now,summary("evaluated",source="Schwab"))])
    routed=worker_status(journal,symbol,now)["abc"]
    assert routed["state"] == "published" and routed["published_source"] == source
    assert routed["matches_current_cash_source"] is False
    future=worker_status(journal,symbol,now+timedelta(days=1))
    assert future["abc"]["state"] == "no job observed"


def test_cold_scan_publishes_specific_screening_reasons_and_native_flow_alignment():
    record = summary("evaluated", evaluated=True,
        plan={"flow_diagnostics": {"5m": {"source": "Tradytics", "required": 2, "available": 2,
            "status": "mismatched", "confirmation": "not_evaluated"}}},
        early={"missing": ["Waiting for the nearest listed expiration."]},
        kli={"data_reasons": ["KLI cash quote exceeds 30 seconds.", "Waiting for the nearest listed expiration."],
             "reasons": ["KLI cash quote exceeds 30 seconds. private-error", "Waiting for the nearest listed expiration."]})
    assert record["original_reasons"] == ["Nearest listed option expiration unavailable"]
    assert record["families"]["kli"] == "data not ready"
    assert record["kli_reasons"] == ["KLI cash quote exceeds 30 seconds", "Nearest listed option expiration unavailable"]
    assert record["feeds"]["5m"]["confirmation"] == "not_evaluated"
    assert "private-error" not in str(record)



def _profile_scan(coverage):
    return {"phase":"evaluated", "source":"Schwab", "scan_grants":["monitor","paper","history"],
            "refs":{}, "_profile_view":{"instrument":"ESH27", "volume_source":"Schwab streamed ES/MES bars",
                "coverage":coverage, "basis":65.36, "developing":{"poc":6959.64,"vah":6969.64,"val":6924.64}}}


def test_profile_view_survives_later_scan_and_input_is_unchanged(tmp_path):
    import copy
    journal = Journal(path=tmp_path / "profiles.sqlite3", dsn="")
    first = _profile_scan("302 consecutive streamed minutes from 09:31 ET")
    original = copy.deepcopy(first)
    save(journal, [("SPX", NOW, first)])
    later = _profile_scan("No synchronized ES/MES volume")
    save(journal, [("SPX", NOW+timedelta(minutes=1), later)])
    events = sorted(journal.records("SPX", "paper_scan_event", scope=str(NOW.date())), key=lambda r:r["origin"])
    assert len(events)==2
    assert events[0]["payload"]["profile_view"]==original["_profile_view"]
    assert events[1]["payload"]["profile_view"]==later["_profile_view"]
    assert latest(journal,"SPX",NOW+timedelta(minutes=1))[1]["profile_view"]==later["_profile_view"]
    assert first==original and "_profile_view" not in events[0]["payload"]
    assert not journal.records("SPX", "candidate")


def test_profile_view_cannot_replace_an_existing_immutable_scan(tmp_path):
    journal = Journal(path=tmp_path / "duplicate.sqlite3", dsn="")
    first = _profile_scan("10 consecutive streamed minutes")
    save(journal, [("SPX", NOW, first)])
    save(journal, [("SPX", NOW, _profile_scan("No synchronized ES/MES volume"))])
    saved, = journal.records("SPX", "paper_scan_event", scope=str(NOW.date()))
    assert saved["payload"]["profile_view"]==first["_profile_view"]


def test_profile_view_respects_paper_permission_and_stale_watchlist(tmp_path):
    for n,changes in enumerate(({"scan_grants":["monitor","history"]}, {"phase":"stale_watchlist"})):
        journal = Journal(path=tmp_path / f"permission-{n}.sqlite3", dsn="")
        scan = dict(_profile_scan("10 consecutive streamed minutes"), **changes)
        save(journal, [("SPX", NOW, scan)])
        assert latest(journal,"SPX",NOW)[1]["profile_view"]==scan["_profile_view"]
        assert not journal.records("SPX", "paper_scan_event")
        assert not journal.records("SPX", "candidate")


def test_profile_view_and_shadow_remain_separate(tmp_path):
    journal = Journal(path=tmp_path / "shadow.sqlite3", dsn="")
    scan = _profile_scan("10 consecutive streamed minutes")
    scan["_profile_shadow"]={"instrument":"ESH27", "method":"minute-bar approximation"}
    save(journal, [("SPX", NOW, scan)])
    saved, = journal.records("SPX", "paper_scan_event", scope=str(NOW.date()))
    assert saved["payload"]["profile_view"]==scan["_profile_view"]
    assert saved["payload"]["profile_shadow"]==scan["_profile_shadow"]
    assert "_profile_shadow" not in saved["payload"]


def test_absent_profile_view_is_not_reconstructed(tmp_path):
    journal = Journal(path=tmp_path / "absent.sqlite3", dsn="")
    scan = _profile_scan("10 consecutive streamed minutes")
    del scan["_profile_view"]
    save(journal, [("SPX", NOW, scan)])
    saved, = journal.records("SPX", "paper_scan_event", scope=str(NOW.date()))
    assert "profile_view" not in saved["payload"]


def test_older_profile_scan_preserves_both_times_without_replacing_latest(tmp_path):
    journal = Journal(path=tmp_path / "ordered.sqlite3", dsn="")
    newer = _profile_scan("10 consecutive streamed minutes")
    older = _profile_scan("9 consecutive streamed minutes")
    save(journal, [("SPX", NOW, newer), ("SPX", NOW-timedelta(minutes=1), older)])
    assert latest(journal,"SPX",NOW)[1]["profile_view"]==newer["_profile_view"]
    events = sorted(journal.records("SPX", "paper_scan_event", scope=str(NOW.date())), key=lambda r:r["origin"])
    assert [e["payload"]["profile_view"] for e in events]==[older["_profile_view"],newer["_profile_view"]]
