from tests.chart_helpers import charts
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

import chart_match_data as data
import market_board
from market_session import rth_bounds
from paper_learning import _cash_history
from research_journal import Journal
from tests.test_chart_match import DAY, PRIOR, bars
from tests.test_profile_context import feed, workspace
from warning_history import archive, archived_sessions

M = timedelta(minutes=1)
OPEN, CLOSE = rth_bounds(DAY)


def store(journal, symbol, day, at=None):
    now = at or rth_bounds(day)[1] + 16*M
    journal.insert(day, symbol, "paper_cash_history", day, now,
        dict(symbol=symbol, session=day, source="Schwab", complete=True, label_only=True,
             received_at=now.isoformat(), bars=bars(day)))


def live_inputs(tmp_path, symbol="QQQ"):
    ctx, read = workspace(symbol)
    ctx.journal = Journal(tmp_path/"sessions.db", dsn="")
    ctx.now = OPEN+62*M+timedelta(seconds=5)
    ctx.session = date.fromisoformat(DAY)
    ctx.scope, ctx.expiry, ctx.expiry_waiting = "0 DTE", DAY, False
    read.update(bars=feed([],symbol,ctx.now), bars_ready=True,
                minute_close=OPEN+62*M, candles=bars(DAY,63))
    read["candles"][-1]["forming"] = True
    store(ctx.journal, symbol, PRIOR)
    return ctx, read


@pytest.mark.parametrize("symbol", ("SPX", "SPY", "QQQ"))
@pytest.mark.parametrize("interval", (1,3))
def test_live_completed_only_no_reveal_or_write(tmp_path, symbol, interval):
    ctx, read = live_inputs(tmp_path, symbol)
    ctx.journal.insert = Mock(side_effect=AssertionError("research is read-only"))
    state = data.prepare(ctx, read, {})
    assert state["mode"] == "Live", state.get("reason")
    assert len(state["rows"]) == 62
    result = data.evaluate(state, PRIOR, 390, interval)
    assert result["current"]["minute"] == 62
    assert result["current"]["day"] == DAY
    assert "forward" not in result["current"]
    assert result["matches"][0]["day"] == PRIOR
    ctx.journal.insert.assert_not_called()


@pytest.mark.parametrize("bad", ["stale", "pause", "preview", "early", "late", "missing", "simulated", "duplicate"])
def test_market_hours_fail_closed_without_silent_replay(tmp_path, bad):
    ctx, read = live_inputs(tmp_path)
    if bad == "stale":
        read["bars_ready"] = False
    if bad == "pause":
        ctx.paused = True
    if bad == "preview":
        ctx.preview = True
    if bad == "early":
        ctx.now = OPEN+19*M
    if bad == "late":
        read["minute_close"] -= M
    if bad == "missing":
        del read["candles"][10]
    if bad == "duplicate":
        read["candles"].append(read["candles"][0])
    if bad == "simulated":
        read["bars"].snapshot.meta["sandbox"] = True
    ctx.journal.records = Mock(side_effect=AssertionError("no replay"))
    assert data.prepare(ctx,read,{})["mode"] == "Unavailable"
    ctx.journal.records.assert_not_called()


def test_replay_requires_prior_archive_as_of_selected_time(tmp_path, monkeypatch):
    ctx, _ = live_inputs(tmp_path)
    ctx.journal = Journal(tmp_path/"late.db", dsn="")
    ctx.now, ctx.scope = CLOSE + 20*M, "1 DTE"
    store(ctx.journal, ctx.ticker, DAY)
    store(ctx.journal, ctx.ticker, PRIOR, OPEN+100*M)
    stub = Mock(return_value={})
    monkeypatch.setattr(data.context,"saved",stub)
    state = data.prepare(ctx, {}, {})
    assert state["mode"] == "Replay"
    stub.assert_not_called()
    assert not data.evaluate(state,DAY,99,1)["matches"]
    assert stub.call_args.kwargs["scope"] == "0 DTE"
    assert stub.call_args.args[2] == (DAY,)
    result = data.evaluate(state,DAY,100,1)
    assert result["matches"] and len(result["current"]["forward"]) == 16
    assert "forward" not in data.evaluate(state,DAY,380,1)["current"]
    assert not data.evaluate(state,PRIOR,80,1)["matches"]


@pytest.mark.parametrize("symbol", ["SPY","QQQ","SPX"])
def test_weight_storage_is_separate_from_other_cash_studies(tmp_path, symbol):
    j = Journal(tmp_path/"cash.db", dsn="")
    rows = bars(DAY)
    for bar in rows:
        bar.update(volume=30, vwap=bar["close"])
    rows[-1]["vwap"] = -5
    now = CLOSE+20*M
    broker = Mock()
    broker.client.get.return_value = SimpleNamespace(meta=dict(source="Schwab",symbol=symbol),
                                         data=dict(candles=rows),received_at=now)
    saved, _, incomplete = _cash_history(j,symbol,DAY,"Schwab",now,broker,None)
    assert not incomplete and "volume" not in saved[0]
    assert archive(j,symbol,now)[DAY][1] == saved
    matched = archived_sessions(j,symbol,now)[DAY][1]
    if symbol == "SPX":
        assert "volume" not in matched[0]
    else:
        assert matched[0]["volume"] == 30 and matched[0]["vwap"] == matched[0]["close"]
        assert matched[-1]["vwap"] is None


def test_public_band_conditions_do_not_trigger_on_continuously_high_price():
    closes = [{"close":1.} for _ in range(36)]
    assert data._breakout(closes[:-1]) is None
    closes[-1]["close"] = 2.
    assert data._breakout(closes) == dict(crossed=True, trend=True)
    assert not data._breakout(closes+[closes[-1]])["crossed"]


def test_board_shortcut_checks_symbol(monkeypatch):
    state = dict(desk_page="Overview", desk_ticker="QQQ",
                 overview_board=dict(action="chart_matches", ticker="SPX"))
    monkeypatch.setattr(market_board.st, "session_state", state)
    market_board._chart_changed()
    assert state["desk_page"] == "Overview"
    state["overview_board"]["ticker"] = "QQQ"
    market_board._chart_changed()
    assert state["desk_page"] == "Chart Matches"


def test_actual_workspace_through_sqlite_replay(tmp_path):
    ctx, _ = live_inputs(tmp_path)
    store(ctx.journal,ctx.ticker,DAY)
    app = AppTest.from_string(f"""
from types import SimpleNamespace
from datetime import datetime
from terminal_views import PAGES
from research_journal import Journal
ctx = SimpleNamespace(ticker="QQQ", scope="All DTE", paused=False, preview=False,
                      now=datetime.fromisoformat("{(CLOSE+20*M).isoformat()}"), session="{DAY}",
                      journal=Journal({str(ctx.journal.path)!r}, dsn=""))
PAGES["Chart Matches"](ctx)
""", default_timeout=20).run()
    assert not app.exception
    assert len(charts(app)) == 2
    assert any("Replay" in item.value and "13:36" in item.value for item in app.caption)
    assert any("Breakout comparison" in e.label for e in app.expander)
    app.toggle[0].set_value(True).run()
    assert not app.exception and any("Replay outcome" in item.value for item in app.caption)


@pytest.mark.parametrize("minute, fresh", [(25, True), (62, True), (62, False)])
def test_live_route_checks_quote_and_respects_opening_exclusion(tmp_path, monkeypatch, minute, fresh):
    import terminal_views as views
    import chart_match_view
    ctx, read = live_inputs(tmp_path)
    ctx.now = OPEN + minute*M + timedelta(seconds=5)
    ctx.price_provider = "Webull"
    ctx.quote = Mock(return_value={})
    ctx.webull_quality = {"quote_ready": fresh}
    read.update(minute_close=OPEN+minute*M, candles=bars(DAY,minute),
                bars=feed([],ctx.ticker,ctx.now))
    monkeypatch.setattr(views, "read_price", lambda c: read.copy())
    if fresh:
        monkeypatch.setattr(views, "price_quote_issues", lambda *a, **k: [])
    full = Mock(side_effect=lambda c, prices: prices)
    monkeypatch.setattr(views, "read_workspace", full)
    render = Mock(return_value=None)
    monkeypatch.setattr(chart_match_view, "render", render)
    views.chart_matches_page(ctx)
    ctx.quote.assert_called_once()
    assert full.called == (minute >= 30 and fresh)
    assert render.call_args.args[1]["bars_ready"] is fresh


def test_session_context_uses_only_eligible_range_and_reuses_nearby_minutes(tmp_path, monkeypatch):
    ctx, _ = live_inputs(tmp_path)
    store(ctx.journal, ctx.ticker, DAY)
    ctx.now = CLOSE + 20*M
    stub = Mock(return_value={DAY:{246:dict(cvd=.7)}, PRIOR:{246:dict(cvd=.7)}})
    monkeypatch.setattr(data.context, "saved", stub)
    state = data.prepare(ctx, {}, {})
    stub.assert_not_called()
    assert "cvd" in data.evaluate(state,DAY,246,1)["matches"][0]["shared"]
    assert stub.call_args.kwargs["window"] == (210,285)
    for minute in (240,254):
        data.evaluate(state,DAY,minute,3)
    assert stub.call_count == 1
    data.evaluate(state,DAY,255,1)
    assert stub.call_args.kwargs["window"] == (225,300)
    assert stub.call_count == 2
    # A different reference date cannot reuse newer evidence.
    data.evaluate(state,PRIOR,255,1)
    assert stub.call_args.args[2] == (PRIOR,)
    assert stub.call_count == 3


def test_timeout_preserves_price_chart_and_recovers_without_session_restart(tmp_path, monkeypatch):
    ctx, read = live_inputs(tmp_path)
    clock = Mock(return_value=10.)
    monkeypatch.setattr(data, "monotonic", clock)
    stub = Mock(side_effect=[TimeoutError(), {PRIOR:{62:dict(gamma=-1)}}])
    monkeypatch.setattr(data.context,"saved",stub)
    state = data.prepare(ctx, read, {})
    result = data.evaluate(state, DAY, 62, 1)
    assert "unavailable" in result["note"] and result["available"]
    assert stub.call_args.args[2] == (PRIOR,)
    clock.return_value = 26.
    again = data.evaluate(state, DAY, 62, 1)
    assert again["matches"][0]["features"]["gamma"] == -1
    assert "unavailable" not in again["note"]
