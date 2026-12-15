"""Dec 15 production shape: Webull 403 and Schwab REST missing active symbol."""
from concurrent.futures import Future
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from data_utils import DataError
from decision_flow import build_decision
from footprint_policy import DISABLED
from futures_proxy import webull_price_denial
from market_session import rth_bounds
from paper_learning import _futures_probe
from paper_scan_health import summary
from research_journal import Journal
from schwab_futures import context, fetch_context, stream_return, parse_quote
from schwab_stream import CHART, LEVEL, FuturesStream, StreamBook
from settings import Settings
from tests.test_schwab_futures import quotes
from tests.test_schwab_stream import DAY, OPEN, CLOSE, M, ms
from tradytics_feed import Feed, FeedError, Snapshot
from webull_feed import WebullFeedStore

NOW = OPEN+3*M


def streamed(now=NOW, *, size=1, volume=5, seconds=180):
    book = StreamBook(now.date())
    for sec in range(-seconds,1,5):
        at = now+timedelta(seconds=sec)
        row = {"key":"/ES","3":7000+sec/20,"8":10000+(sec+seconds)//5*volume,"11":ms(at)}
        if size is not None:
            row["9"] = size
        if sec == -seconds:
            row.update({"34":"/ESH27","delayed":False,"31":50,"32":True})
        book.consume(dict(service=LEVEL,content=[row]),at)
        if not sec%60 and sec != -seconds:
            chart = {"key":"/ES","1":ms(at-M),"2":6990,"3":7000,"4":6980,"5":row["3"],"6":100}
            book.consume(dict(service=CHART,content=[chart]),at)
    return book


def pinned(book, now=NOW):
    stream = FuturesStream(None)
    stream.book = book
    return SimpleNamespace(session=now.date(), ticker="SPX", now=now, preview=False, paused=False,
        schwab_store=Mock(), futures_stream_feed=stream.sampled_feed(now),
        profile_quotes=Feed(Snapshot({},{"source":"Schwab","futures_issues":{"ES":"active symbol unverified"}},now)))


def test_spx_degraded_webull_resumes_price_and_estimated_flow_without_scoring(monkeypatch):
    from test_range_reversal import schwab_workspace
    from movement_command import checklist
    monkeypatch.delenv("QD_FOOTPRINT_ENABLED",raising=False)
    ctx, read, _ = schwab_workspace()
    denied = Feed(error=FeedError("FUTURES ACCESS DENIED","Futures snapshot: HTTP 403."))
    ctx.webull_store = SimpleNamespace(settings=Settings(),futures_activity=lambda *a,**kw:denied,options=lambda *a,**kw:Feed())
    before, _ = build_decision(ctx, read)
    source = pinned(streamed(ctx.now),ctx.now)
    ctx.profile_quotes = source.profile_quotes
    ctx.futures_stream_feed = source.futures_stream_feed
    result, _ = build_decision(ctx, read)
    sig = result["movement_v3"]
    assert sig["cross_market"]["source"] == "Schwab" and sig["cross_market"]["shadow"]
    assert sig["cross_market"]["direction"] == 1
    assert result["futures_cvd"]["transport"] == "Level One"
    leg = result["futures_cvd"]["legs"]["ES"]
    assert leg["cvd"] == 33 and leg["classified"] == 11 and leg["observed_volume"] == 55
    assert result["cvd_proxy"] is None and result["cvd"]["delta"] is None
    assert (result["status"], result["score"], result["price"]) == (before["status"], before["score"], before["price"])
    assert sig["scores"] == before["movement_v3"]["scores"]
    assert "research only" in checklist(sig,result)[2].meaning
    health = summary("evaluated",plan=result,now=ctx.now)
    assert health["cvd_quality"] == "sampled" and health["cvd_at"] == ctx.now.isoformat()
    assert health["schwab_peer"]["price"] == "streamed futures bars"
    assert health["footprint"]["ES"] == {"price":"Webull HTTP 403 · snapshot","footprint":DISABLED}
    assert summary("evaluated",plan=before,now=ctx.now)["cvd_quality"] == "unavailable"


@pytest.mark.parametrize("change",[{"delayed":True},{"34":"/ESM27"},{"11":ms(OPEN)},{"8":1},{"31":5},{"32":False}])
def test_stream_discontinuity_invalidates_return_and_estimate(change):
    book = streamed()
    at = NOW+timedelta(seconds=1)
    book.consume(dict(service=LEVEL,content=[{"key":"/ES","3":7001,"8":11000,"11":ms(at),**change}]),at)
    ctx = pinned(book,at)
    assert not stream_return(ctx,NOW)
    assert not fetch_context(ctx,NOW)


@pytest.mark.parametrize("size,volume",[(None,5),(False,5),(5.5,10),(25,5),(1,100),(1,0)])
def test_bars_are_not_signed_when_trade_size_or_coverage_is_inadequate(size,volume):
    ctx = pinned(streamed(size=size,volume=volume))
    assert stream_return(ctx,NOW)["symbol"] == "/ESH27"
    assert not fetch_context(ctx,NOW)


def test_reject_late_snapshot_or_paused_context_and_reuse_only_valid_rest():
    ctx = pinned(streamed())
    assert fetch_context(ctx,NOW)
    for cutoff in (NOW+timedelta(seconds=13),NOW-timedelta(seconds=1)):
        ctx.now = cutoff
        assert not stream_return(ctx,NOW) and not fetch_context(ctx,NOW)
    ctx.now = NOW
    for k in ("paused","preview"):
        setattr(ctx,k,True)
        assert not stream_return(ctx,NOW) and not fetch_context(ctx,NOW)
        setattr(ctx,k,False)
    saved = ctx.futures_stream_feed.snapshot
    ctx.profile_quotes = Feed(replace(saved, meta={"source":"Schwab","delay_minutes":0}))
    ctx.futures_stream_feed = Feed(replace(saved,meta={**saved.meta,"sandbox":True}))
    assert not stream_return(ctx,NOW) and fetch_context(ctx,NOW)["transport"] == "REST"
    ctx.schwab_store.get.assert_not_called()


def test_no_closing_chart_lookahead_or_cross_minute_cvd_carry():
    book = streamed(seconds=175)
    assert not stream_return(pinned(book,NOW-timedelta(seconds=1)),NOW)
    assert not context(book.sampled_feed(NOW),NOW-M,NOW)
    assert not context(book.sampled_feed(CLOSE),CLOSE,CLOSE)
    assert not context(book.sampled_feed(NOW+timedelta(seconds=13)),NOW,NOW+timedelta(seconds=13))


def test_rest_quarterly_identity_is_verified_independently_of_alias():
    payload = quotes(OPEN,500)
    ref = payload["/ES"]["reference"]
    ref["futureActiveSymbol"] = "ESH27"
    assert parse_quote(payload,"ES",OPEN,rth_bounds(DAY))["contract"] == "/ESH27"
    del ref["futureActiveSymbol"]
    assert not parse_quote(payload,"ES",OPEN,rth_bounds(DAY))
    payload["/ES"]["symbol"] = "/ESH27"
    assert not parse_quote(payload,"ES",OPEN,rth_bounds(DAY))
    ref["futureIsActive"] = True
    assert parse_quote(payload,"ES",OPEN,rth_bounds(DAY))["contract"] == "/ESH27"
    ref["futureIsActive"] = False
    assert not parse_quote(payload,"ES",OPEN,rth_bounds(DAY))


def test_only_futures_http_403_has_extended_backoff(monkeypatch):
    store = WebullFeedStore(Settings())
    monkeypatch.setattr("webull_feed.time.monotonic",lambda:100.)
    try:
        for kind,status,delay in (("futures",403,900),("options",403,20),("futures",500,20)):
            key = "ES",str(DAY)
            entry = store._entry(kind,key)
            request = Future()
            request.set_exception(DataError(f"Futures candles: HTTP {status}."))
            store._pending[kind] += 1
            store._finish(kind,{key:entry},request)
            assert entry.due == 100+delay and entry.feed.error
            assert webull_price_denial(entry.feed.error) == ("candles" if status==403 else None)
        assert store._entry("futures",("MES",str(DAY))).due == 0
        assert not webull_price_denial(DataError("HTTP 4030"))
    finally:
        store.close()


def test_daily_probe_preserves_denial_and_separate_schwab_evidence(tmp_path,monkeypatch):
    monkeypatch.delenv("QD_FOOTPRINT_ENABLED",raising=False)
    journal = Journal(tmp_path/"desk.sqlite",dsn="")
    store = Mock()
    store._read_futures.side_effect = DataError("Futures contracts: HTTP 403. Private details")
    scans = [(NOW,dict(schwab_peer=dict(cvd="Level One",price="streamed futures bars"),
                     profile_shadow=dict(volume_source="Schwab streamed ES/MES bars"))),(NOW+M,{})]
    report = _futures_probe(journal,store,str(DAY),CLOSE+16*M,scans)
    assert report["ES"]["http_status"] == 403 and report["ES"]["request"] == "contracts"
    assert report["MES"]["footprint"] == DISABLED and not report["retry"]
    assert report["schwab_session"] == dict(scans=2,peer_price={"streamed futures bars":1},
        estimated_cvd={"Level One":1},volume_profile={"Schwab streamed ES/MES bars":1})
    assert "Private" not in str(report)
    store._read_futures_footprint.assert_not_called()
