from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

from streamlit.testing.v1 import AppTest

import paper_abc_scheduler as scheduler
from paper_scan_health import KIND, SCOPE, latest, save, summary
from research_journal import Journal


NOW = datetime(2026, 12, 4, 16, 10, tzinfo=timezone.utc)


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
    for ready in (True, False):
        scheduler.scan_plans(None, None, None, None, now_fn=lambda:NOW, review_journal=journal,
                            watchlist=SimpleNamespace(ready=lambda:ready, allows=lambda _:ready))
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
