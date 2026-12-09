"""A failed plan revision must leave its predecessor visible only as history."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from gemini_advisor import AdvisorQueue, FLOW_CHOICES, LEGS
from market_session import ET
from paper_scan_health import worker_status
from research_journal import Journal


DAY = "2026-12-09"
PUBLISHED = datetime(2026, 12, 9, 15, 16, 38, tzinfo=ET)
FAILED = PUBLISHED.replace(minute=39)


def record(queue, symbol, at, revision, state, *, invalid=False):
    day = at.date().isoformat()
    request = {"symbol": symbol, "session": day, "source": "Schwab",
               "as_of": at.isoformat(), "revision": revision, "levels": {"S": 700, "Mid": 701, "R": 702}}
    legs = {name: {"setup": "Wait", "flow": FLOW_CHOICES[0], "reason": "Await a completed trigger."}
            for name in LEGS}
    legs["A"].update(setup="Breakout close", invalidation=700, invalidation_label="S",
                     trigger=702 if invalid else 701, trigger_label="Mid", target=702, target_label="R")
    ident = f"plan:{day}:{symbol}:v{revision}"
    with queue.journal.connection() as db:
        queue.enqueue(db, ident, "plan", symbol, day, at, request)
        db.execute("UPDATE qd_gemini_job SET state=?,result=? WHERE id=?",
                   (state, json.dumps(legs) if state == "ready" else None, ident))


def test_failed_revision_keeps_verified_legs_in_both_displays_only(tmp_path):
    journal = Journal(tmp_path/"plans.sqlite", dsn="")
    queue = AdvisorQueue(journal)
    queue.start()
    record(queue, "SPY", PUBLISHED, 14, "ready")
    record(queue, "SPY", FAILED, 15, "failed")
    record(queue, "QQQ", FAILED, 19, "ready")
    state = worker_status(journal, "SPY", FAILED)["abc"]
    assert state["state"] == "failed" and state["historical"]
    assert state["attempt_revision"] == 15 and state["published_revision"] == 14
    assert state["published_session"] == DAY and state["legs"]["A"]["trigger"] == 701
    with journal.connection() as db:
        assert queue.session_plan(db, "SPY", DAY)["state"] == "failed"
    app = AppTest.from_string(
        "from gemini_views import scenario_panel\nimport streamlit as st\nscenario_panel(st.session_state.ctx)")
    app.session_state["ctx"] = SimpleNamespace(ticker="SPY", session=DAY, now=FAILED, preview=False, journal=journal)
    app.run()
    assert not app.exception
    copy = " ".join(x.value for x in [*app.caption, *app.info, *app.markdown])
    assert "Latest attempt" in copy and "failed" in copy and "03:39" in copy
    assert "Historical" in copy and "03:16" in copy
    assert set(app.dataframe[0].value["Scenario"]) == set(LEGS)


def test_display_skips_corrupt_publication_future_rows_and_other_symbols(tmp_path):
    journal = Journal(tmp_path/"plans.sqlite", dsn="")
    queue = AdvisorQueue(journal)
    queue.start()
    prior = PUBLISHED - timedelta(days=1)
    record(queue, "SPX", prior, 4, "ready")
    record(queue, "SPY", PUBLISHED, 14, "ready")
    record(queue, "SPX", PUBLISHED, 1, "ready", invalid=True)
    record(queue, "SPX", FAILED, 2, "ready")
    state = worker_status(journal, "SPX", PUBLISHED)["abc"]
    assert state["state"] == "unverified" and state["historical"]
    assert state["published_session"] == "2026-12-08" and state["published_revision"] == 4
    state = worker_status(journal, "SPX", FAILED)["abc"]
    assert state["state"] == "published" and not state["historical"] and state["published_revision"] == 2
    assert worker_status(journal, "SPX", FAILED + timedelta(hours=1))["abc"]["historical"]


def test_search_passes_a_page_of_invalid_rows_for_a_valid_openai_plan(tmp_path):
    journal = Journal(tmp_path/"plans.sqlite", dsn="")
    queue = AdvisorQueue(journal)
    queue.start()
    record(queue, "QQQ", PUBLISHED, 10, "ready")
    with journal.connection() as db:
        legs = json.loads(db.execute("SELECT result FROM qd_gemini_job").fetchone()[0])
        for leg in legs.values():
            leg["hold_minutes"] = 5
        answer = {"bias": "Bullish", "regime": "Trend", "risk_factor": "Reversal", "legs": legs}
        db.execute("UPDATE qd_gemini_job SET result=?", (json.dumps(answer),))
    for i in range(1, 11):
        record(queue, "QQQ", PUBLISHED + timedelta(minutes=i), 10+i, "ready", invalid=True)
    state = worker_status(journal, "QQQ", FAILED)["abc"]
    assert state["state"] == "unverified" and state["attempt_revision"] == 20
    assert state["published_revision"] == 10 and state["historical"]


def test_snapshot_after_creation_and_before_completion_exposes_only_known_attempt_and_observations(tmp_path):
    from gemini_views import session_view, view_cutoff
    journal = Journal(tmp_path/"plans.sqlite", dsn="")
    queue = AdvisorQueue(journal)
    queue.start()
    record(queue, "SPY", PUBLISHED, 14, "ready")
    created = FAILED - timedelta(seconds=6)
    cutoff = created + timedelta(seconds=1)
    record(queue, "SPY", created, 15, "failed")
    with journal.connection() as db:
        db.execute("UPDATE qd_gemini_job SET updated=?,issue=? WHERE state='failed'",
                   (FAILED.timestamp(), "future validation detail"))
    kinds = ("gemini_scan", "abc_plan_gate", "abc_etf_reference")
    for kind in kinds:
        journal.insert(f"before:{kind}", "SPY", kind, DAY, created, {"id": "before"})
        for i in range(61):
            journal.insert(f"later:{kind}:{i}", "SPY", kind, DAY, cutoff + timedelta(seconds=i+1),
                           {"id": "later"})
    attempt, published, scans, versions, gates, refs = session_view("SPY", DAY, str(journal.path), journal, cutoff)
    assert attempt["state"] == "unknown at cutoff" and attempt["at"] == created
    assert attempt["revision"] == 15 and not attempt["issue"]
    assert published["id"].endswith(":v14") and len(versions) == 2
    assert versions[0][1:] == ("unknown at cutoff", None, None)
    assert [r["payload"]["id"] for r in scans] == ["before"]
    assert [r["payload"]["id"] for r in gates] == ["before"] and refs == [{"id": "before"}]
    status = worker_status(journal, "SPY", cutoff)["abc"]
    assert status["state"] == "unknown at cutoff" and status["historical"]
    assert status["published_revision"] == 14 and status["attempt_revision"] == 15
    assert status["gate_at"] == created.astimezone(timezone.utc).isoformat()
    assert "future validation detail" not in str(status)
    assert view_cutoff(created, True) == view_cutoff(cutoff, True) <= created
    assert view_cutoff(cutoff, False) == cutoff
    assert session_view("SPY", DAY, str(journal.path), journal, FAILED)[0]["issue"] == "future validation detail"


def test_unstamped_supersession_and_expiration_do_not_leak_terminal_state(tmp_path):
    from gemini_views import session_view
    journal = Journal(tmp_path/"legacy.sqlite", dsn="")
    queue = AdvisorQueue(journal)
    queue.start()
    for symbol, state in (("SPY", "superseded"), ("QQQ", "expired")):
        record(queue, symbol, PUBLISHED, 14, "ready")
        created = PUBLISHED + timedelta(minutes=1)
        record(queue, symbol, created, 15, state)
        with journal.connection() as db:
            db.execute("UPDATE qd_gemini_job SET issue=?,deadline=? WHERE state=?",
                       ("later terminal detail", FAILED.timestamp(), state))
        before = FAILED - timedelta(seconds=1)
        attempt, published, _, versions, _, _ = session_view(symbol, DAY, str(journal.path), journal, before)
        assert attempt["state"] == "unknown at cutoff" and attempt["issue"] is None and attempt["at"] == created
        assert published["id"].endswith(":v14") and versions[0][1:] == ("unknown at cutoff", None, None)
        status = worker_status(journal, symbol, before)["abc"]
        assert status["state"] == "unknown at cutoff" and status["historical"]
    record(queue, "SPY", FAILED, 16, "queued")
    with journal.connection() as db:
        ident = f"plan:{DAY}:SPY:v16"
        raw = json.loads(db.execute("SELECT input FROM qd_gemini_job WHERE id=?", (ident,)).fetchone()[0])
        raw["replaces"] = f"plan:{DAY}:SPY:v15"
        db.execute("UPDATE qd_gemini_job SET input=? WHERE id=?", (json.dumps(raw), ident))
    attempt, _, _, versions, _, _ = session_view("SPY", DAY, str(journal.path), journal, FAILED)
    assert attempt["state"] == "queued" and versions[1][1] == "superseded"
    attempt, _, _, versions, _, _ = session_view("QQQ", DAY, str(journal.path), journal, FAILED)
    assert attempt["state"] == "deadline elapsed" and attempt["at"] == FAILED and attempt["issue"] is None
    assert versions[0][1:] == ("deadline elapsed", None, None)
