"""Offline only. Nothing in this module needs a journal, broker, OAuth or model."""
import asyncio
import copy
import sys
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from market_session import ET
from tradytics_advisory import AdvisoryReader, cached_notes, review_changes
import tradytics_advisory_mcp as mcp

NOW = datetime(2026, 12, 11, 11, 0, 5, tzinfo=ET)
MIN = timedelta(minutes=1)


def snapshot(data, at=NOW):
    return {"data": data, "meta": {}, "received_at": at.isoformat()}


def test_story_and_fund_eligibility_and_plaintext():
    story = {"time": (NOW - MIN).isoformat(), "title": "First\nline", "summary": "Short"}
    cache = {"insights_market": snapshot(story),
             "insights_movers": snapshot([dict(story, symbol="NVDA"), dict(story, delayed=True, symbol="B"),
                                           dict(story, time=(NOW + MIN).isoformat(), symbol="C")]),
             "fund": snapshot({"exposure": {"net_delta": -0.12}, "posts": [{"markdown": "untrusted markdown"}]})}
    notes = cached_notes(cache, NOW)
    assert [x.label for x in notes] == ["Market digest", "Company sample · NVDA", "AI Fund"]
    assert "First line" in notes[0].text and "-12.0%" in notes[-1].text
    assert notes[-1].written_at is None and "untrusted" not in str(notes)
    assert cached_notes(cache, NOW + 41*MIN) == [notes[-1]]
    assert cached_notes(cache, NOW + 66*MIN) == []


@pytest.mark.parametrize("change", [
    {"meta": {"as_of": (NOW + MIN).isoformat()}}, {"meta": {"stale": True}}, {"meta": {"delay_minutes": 15}}, {"meta": {"preview": True}},
    {"received_at": (NOW + MIN).isoformat()}, {"received_at": (NOW - 3*MIN).isoformat()},
    {"received_at": NOW.replace(tzinfo=None).isoformat()}, {"error": "unauthorized"},
])
def test_cache_cannot_publish_backdated_or_stale_research(change):
    item = snapshot({"time": (NOW - MIN).isoformat(), "title": "story"})
    assert cached_notes({"insights_market": {**item, **change}}, NOW) == []


def test_nonblocking_cache_lookups_are_coalesced_and_errors_isolated():
    release, entered = threading.Event(), threading.Event()
    calls = []

    def read():
        calls.append(1)
        entered.set()
        assert release.wait(3)
        raise RuntimeError("sensitive")

    reader = AdvisoryReader(read)
    try:
        assert reader.poll() == {}
        assert entered.wait(2)
        for _ in range(20):
            assert reader.poll() == {}
        release.set()
        assert isinstance(reader._future.exception(timeout=2), RuntimeError)
        assert reader.poll() == {} and len(calls) == 1
    finally:
        release.set()
        reader.close()


def plan(at, regime="Expanding", gamma=20, **kwargs):
    bar = at.replace(second=0).isoformat()
    record = dict(symbol="SPX", source="Schwab", session="2026-12-11", entry_bar=bar, detected=at.isoformat(),
                  regime=regime, gex=gamma, gamma_at=bar, price_context_ready=True, **kwargs)
    record["movement_v3"] = {k: record[k] for k in ("symbol", "source", "session")}
    record["movement_v3"].update(at=bar, processed=at.isoformat(), preview=False, freshness={"cvd": bar, "netflow": bar},
                                 features={"velocity": 1, "footprint_pressure": -1, "net_acceleration": 25})
    return record


def advance(previous, at, **kwargs):
    return review_changes(previous, plan(at, **kwargs), "SPX", at, "v1")


def test_review_needs_two_independent_observations_and_resets_at_revision_or_gap():
    first = advance(None, NOW)
    assert first.readings["Delta and price"][0] == "diverging"
    assert not first.stable
    assert advance(first, NOW) == first
    baseline = advance(first, NOW + MIN)
    assert baseline.stable["Flow acceleration"] == "positive"
    one = advance(baseline, NOW + 2*MIN, regime="Compressing", gamma=-20)
    assert not one.changes
    repeated = plan(NOW + 3*MIN, "Compressing", -20)
    repeated["gamma_at"] = (NOW + 2*MIN).replace(second=0).isoformat()
    two = review_changes(one, repeated, "SPX", NOW + 3*MIN, "v1")
    assert two.changes == ("Regime · Expanding → Compressing",)
    three = advance(two, NOW + 4*MIN, regime="Compressing", gamma=-20)
    assert three.changes == ("Dealer gamma · positive → negative",)
    assert not advance(three, NOW + 5*MIN, regime="Compressing", gamma=-20).changes
    assert not advance(three, NOW + 8*MIN).stable
    assert not review_changes(one, repeated, "SPX", NOW + 3*MIN, "v2").stable


def test_signal_excludes_future_wrong_symbol_stale_simulated_and_unknown_delta():
    original = plan(NOW)
    for fields in ({"symbol": "SPY"}, {"session": "2026-12-10"}, {"demo": True},
                   {"detected": (NOW + MIN).isoformat()}, {"entry_bar": (NOW - 3*MIN).isoformat()}):
        assert review_changes(None, {**original, **fields}, "SPX", NOW, "v1") is None
    original["movement_v3"]["freshness"]["cvd"] = None
    frozen = copy.deepcopy(original)
    assert "Delta and price" not in review_changes(None, original, "SPX", NOW, "v1").readings
    assert original == frozen


def test_mcp_explicit_read_allowlist_discovery_and_scoped_access():
    def page(names, cursor=None):
        return NS(tools=[NS(name=n) for n in names], nextCursor=cursor)

    session = NS(initialize=AsyncMock(), call_tool=AsyncMock(),
                 list_tools=AsyncMock(side_effect=[page(["report_feedback", "get_my_portfolio"], "next"),
                                                   page(["get_insights"])]))
    result = asyncio.run(mcp.lookup(session, "list"))
    assert result["available_views"] == ["market", "movers"]
    session.call_tool.assert_not_called()
    with pytest.raises(ValueError):
        asyncio.run(mcp.lookup(session, "report_feedback"))
    session.list_tools = AsyncMock(return_value=page(["get_insights"]))
    with pytest.raises(ValueError):
        asyncio.run(mcp.lookup(session, "fund"))
    session.call_tool.assert_not_called()
    session.call_tool.return_value = NS(isError=False, structuredContent=None, content=[
        NS(type="text", text='{"columns":["title","symbol","auth"],"rows":[["Story","ABC","secret"]]}')])
    result = asyncio.run(mcp.lookup(session, "movers"))
    assert result["preview"] == [{"title": "Story", "symbol": "ABC"}]
    session.call_tool.assert_awaited_once_with("get_insights", arguments={"view": "movers", "limit": 20})


def test_cli_disabled_and_sanitized(monkeypatch, capsys):
    run = AsyncMock(side_effect=ValueError("secret"))
    monkeypatch.setattr(mcp, "_run", run)
    monkeypatch.setenv("TRADYTICS_MCP_ACCESS_TOKEN", "secret")
    monkeypatch.setattr(sys, "argv", ["lookup", "market"])
    with pytest.raises(SystemExit):
        mcp.main()
    run.assert_not_called()
    monkeypatch.setattr(sys, "argv", ["lookup", "market", "--online"])
    with pytest.raises(SystemExit):
        mcp.main()
    captured = capsys.readouterr()
    assert "secret" not in captured.err + captured.out


def test_abc_dashboard_uses_only_local_cached_notes_after_opt_in(monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("TRADYTICS_CACHE_NAMESPACE", "offline-test")
    monkeypatch.delenv("TRADYTICS_RESEARCH_ENABLED", raising=False)
    source = """
import streamlit as st
from unittest.mock import patch
from gemini_views import scenario_panel
ctx=st.session_state.ctx
with patch("gemini_views.session_view",return_value=(None,None,[],[],[],[])), patch("gemini_views._advisory_reader") as reader:
    reader.return_value.poll.return_value = st.session_state.cache
    scenario_panel(ctx,st.session_state.plan,live=True)
    st.session_state["calls"] = reader.call_count
"""
    app = AppTest.from_string(source)
    app.session_state["ctx"] = NS(preview=False, journal=NS(dsn="",path="sample"), ticker="SPX",
                                 now=NOW, session="2026-12-11")
    app.session_state["plan"] = plan(NOW)
    app.session_state["cache"] = {"insights_market": snapshot({"time": NOW.isoformat(), "title": "**Untrusted**"})}
    app.run()
    assert not app.exception and app.session_state.calls == 0
    monkeypatch.setenv("TRADYTICS_RESEARCH_ENABLED", "1")
    app.run()
    assert not app.exception and app.session_state.calls == 1
    assert any("**Untrusted**" in row.value for row in app.text)
    assert not any("Untrusted" in row.value for row in app.markdown)


def test_optional_sdk_handshake_without_external_requests(monkeypatch):
    """Run the real optional SDK over a mock https transport if installed."""
    if not hasattr(pytest.importorskip("mcp.client.streamable_http"), "streamable_http_client"):
        pytest.skip("Requires the optional Streamable HTTP client")
    import httpx
    import json

    requests = []

    def handle(req):
        assert str(req.url) == mcp.MCP_URL and req.headers["Authorization"] == "Bearer fake"
        packet = json.loads(req.content)
        method = packet["method"]
        requests.append(method)
        if method == "initialize":
            result = {"protocolVersion": packet["params"]["protocolVersion"],
                      "capabilities": {"tools": {}}, "serverInfo": {"name": "local", "version": "1"}}
        elif method == "notifications/initialized":
            return httpx.Response(202)
        elif method == "tools/list":
            result = {"tools": [{"name": "get_insights", "inputSchema": {"type": "object"}}]}
        elif method == "tools/call":
            assert packet["params"] == {"name": "get_insights", "arguments": {"view": "market"}}
            result = {"content": [{"type": "text", "text": '{"title":"Local sample"}'}]}
        else:
            pytest.fail("Unexpected MCP method")
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": packet["id"], "result": result})

    http_client = httpx.AsyncClient

    def local(**kwargs):
        assert not kwargs["follow_redirects"] and not kwargs["trust_env"]
        return http_client(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", local)
    result = asyncio.run(mcp._run("market", "fake"))
    assert result["preview"] == {"title": "Local sample"}
    assert requests.count("tools/call") == 1


def test_optional_cache_reads_only_private_namespace_offline(tmp_path, monkeypatch):
    import tradytics_shared
    from tradytics_feed import Snapshot

    monkeypatch.delenv("TRADYTICS_CACHE_DSN", raising=False)
    monkeypatch.setenv("TRADYTICS_CACHE_PATH", str(tmp_path / "notes.sqlite"))
    monkeypatch.setenv("TRADYTICS_CACHE_NAMESPACE", "private-a")
    monkeypatch.delenv("TRADYTICS_RESEARCH_ENABLED", raising=False)
    monkeypatch.setattr(tradytics_shared.time, "time", lambda: NOW.timestamp())
    store = tradytics_shared.SharedCache.from_env()
    store.initialize()
    client = NS(budget=lambda: {"daily_reserve": 1000, "vendor_day_remaining": 48091},
                _request=lambda *a, **kw: Snapshot({"time": NOW.isoformat(), "title": "Local"}, {}, NOW))
    store.fetch(client, "insights_market", {})
    assert not tradytics_shared.cached_advisory()
    monkeypatch.setenv("TRADYTICS_RESEARCH_ENABLED", "1")
    notes = cached_notes(tradytics_shared.cached_advisory(), NOW)
    assert notes[0].text == "Local"
    monkeypatch.setenv("TRADYTICS_CACHE_NAMESPACE", "private-b")
    assert not tradytics_shared.cached_advisory()


def test_fund_open_position_mentions_never_imply_market_direction():
    position = dict(status="open", symbols=["QQQ", "SPY"], opened_at=(NOW - MIN).isoformat())
    book = {"exposure": {"net_delta": 0.13},
            "positions": [position, dict(position, status="closed"),
                          dict(position, opened_at=(NOW + MIN).isoformat())]}
    note = cached_notes({"fund": snapshot(book)}, NOW)[0]
    assert "open position mentions SPY 1, QQQ 1" in note.text
    assert "Bullish" not in note.text and "Bearish" not in note.text
