import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from market_session import rth_bounds
from profile_context import EXACT, ESTIMATE, build, build_from_bars, cash_minutes
from tradytics_feed import Feed, Snapshot

DAY = date(2026, 11, 30)
OPEN, CLOSE = rth_bounds(DAY)
PRIOR, EARLY = rth_bounds("2026-11-27")
M = timedelta(minutes=1)
NOW = OPEN + 10*M


def candles(symbol="SPY", n=10, start=OPEN, bump=0):
    return [dict(symbol=symbol, time_utc=start+i*M, received_at=start+(i+1)*M,
                 open=100+bump, low=99+bump, high=101+bump, close=100+bump, volume=10)
            for i in range(n)]


def feed(data, symbol="SPY", at=NOW, **meta):
    return Feed(Snapshot(data, {"symbol": symbol, "delay_minutes": 0, **meta}, at))


def workspace(symbol="SPY"):
    ctx = SimpleNamespace(ticker=symbol, now=NOW, session=DAY, price_provider="Schwab",
                          paused=False, preview=False, webull_store=None, journal=None)
    read = dict(bars_usable=True, bars=feed([], symbol), minute_close=NOW, candles=candles(symbol))
    return ctx, read


@pytest.mark.parametrize("symbol", ["QQQ", "SPY"])
def test_profiles_freeze_before_setup_and_measure_poc_migration_on_one_grid(symbol):
    rows = candles(symbol, 11)
    for i, row in enumerate(rows):
        price = 100 if i < 3 else 101
        row.update(open=price, high=price, low=price, close=price)
    result = build_from_bars(rows, DAY, NOW, symbol)
    assert result["developing"]["through"] == (NOW-2*M).isoformat()
    assert result["developing"]["minutes"] == 8 and result["developing"]["volume"] == 80
    assert result["current"]["minutes"] == 10 and result["migration"] == 1
    assert result["instrument"] == symbol and result["current"]["method"] == ESTIMATE
    assert result["prior"] is None and result["current"]["low_volume_nodes"] == []
    rows[-1].update(high=900, volume=10**7)  # future
    assert build_from_bars(rows, DAY, NOW, symbol) == result
    for row in rows[-3:-1]:
        row.update(high=400, volume=20000)
    changed = build_from_bars(rows, DAY, NOW, symbol)
    assert changed["developing"] == result["developing"] and changed["migration"] == result["migration"]
    assert changed["current"] != result["current"]
    json.dumps(result, allow_nan=False)


def test_estimate_uses_minute_range_and_conserves_volume():
    profile = build_from_bars(candles(), DAY, NOW, "SPY")["current"]
    assert 20 < len(profile["bins"]) <= 50
    assert all(v > 0 for _, v in profile["bins"])
    assert sum(v for _, v in profile["bins"]) == pytest.approx(100)
    assert sum(v for p, v in profile["bins"] if profile["val"] <= p <= profile["vah"]) >= 70
    assert profile["low"] == 99 and profile["high"] == 101


def test_half_day_prior_and_holiday_and_historical_close():
    bars = candles(n=211, start=PRIOR)
    bars[-1].update(volume=10000)  # exclude extended hours
    result = build_from_bars(bars+candles(), DAY, NOW, "SPY")
    assert result["prior"]["through"] == EARLY.isoformat()
    assert result["prior"]["minutes"] == 210 and result["prior"]["volume"] == 2100
    assert not build_from_bars(bars, "2026-11-26", NOW, "SPY")["available"]
    assert not build_from_bars(bars, DAY, OPEN, "SPY")["available"]
    ctx, read = workspace()
    ctx.now = CLOSE + M*120
    read.update(candles=candles(n=390), minute_close=CLOSE, bars=feed([], at=CLOSE))
    assert build(ctx, read, chart=True)["current"]["minutes"] == 390


@pytest.mark.parametrize("fault", [
    dict(symbol="QQQ"), dict(received_at=NOW+M), dict(received_at=OPEN), dict(closed=False),
    dict(forming=True), dict(sandbox=True), dict(delayed=True), dict(volume=None), dict(low=200),
])
def test_incomplete_or_conflicting_minutes_cannot_make_a_full_distribution(fault):
    rows = candles()
    rows[2].update(fault)
    result = build_from_bars(rows, DAY, NOW, "SPY")
    assert not result["current"] and not result["developing"]
    assert not build_from_bars(rows+[rows[-1]], DAY, NOW, "SPY")["available"]


def test_exact_footprint_or_entire_estimate_never_blended_or_refreshed():
    ctx, read = workspace()
    points = [dict(time=OPEN+(i+1)*M, volume=10, volume_at_price={"99": 1, "100": 8, "101": 1})
              for i in range(10)]
    cached = Mock(return_value=feed({"points": points}))
    ctx.webull_store = SimpleNamespace(stock_footprint=cached)
    result = build(ctx, read)
    cached.assert_called_once_with("SPY", paused=True)
    assert result["developing"]["method"] == result["current"]["method"] == EXACT
    assert result["source"] == "Schwab" and result["current"]["volume_source"] == "Webull"
    assert result["current"]["poc"] == 100 and result["current"]["volume"] == 100
    points[-1]["volume_at_price"] = {"999": 10}
    changed = build(ctx, read)
    assert changed["current"]["method"] == ESTIMATE and changed["developing"] == result["developing"]
    points[-1]["volume_at_price"] = {"100": 10}
    for bad in (feed({"points": points}, "QQQ"), feed({"points": points}, at=NOW+M),
                feed({"points": points}, sandbox=True), feed({"points": points}, delay_minutes=15)):
        cached.return_value = bad
        assert build(ctx, read)["current"]["method"] == ESTIMATE


def test_spx_never_uses_cash_volume_or_continuous_or_unsynchronized_future():
    cash = candles("SPX")
    future = candles("ESZ26", bump=15)
    for contract in (None, "ES", "SPY", "ES1!", "ESZ6", "MESZ26"):
        assert not build_from_bars(cash, DAY, NOW, "SPX", futures_bars=future, contract=contract)["available"]
    for rows in (future[:-1], future[:-3]+future[-2:]):
        assert not build_from_bars(cash, DAY, NOW, "SPX", futures_bars=rows, contract="ESZ26")["available"]
    cash[-1].update(volume=9000, low=98, close=98)
    result = build_from_bars(cash, DAY, NOW, "SPX", futures_bars=future, contract="ESZ26")
    assert result["basis"] == 15 and result["basis_at"] == (NOW-2*M).isoformat()
    assert result["current"]["volume"] == 100 and result["current"]["high"] == 101
    assert result["current"]["bin_width"] == .25 and result["instrument"] == "ESZ26"


def test_cache_only_spx_matching_mes_after_delayed_es_and_different_footprint_contract():
    ctx, read = workspace("SPX")
    points = [{**row, "time": row["time_utc"]+M} for row in candles("MESZ6", bump=15)]
    cached = Mock(return_value=feed(dict(contract="MESZ6", points=points), "MESZ6"))
    bad = feed(dict(contract="ESZ6", points=points), "ESZ6", delay_minutes=15)
    read["paper_futures_bars"] = {"ES": bad}
    ctx.webull_store = SimpleNamespace(futures_activity=cached,
                                        cached_futures_footprint=Mock(return_value=("ESZ6", bad)))
    result = build(ctx, read, chart=True)
    cached.assert_called_once_with("MES", NOW, DAY, paused=True)
    assert result["instrument"] == "MESZ6" and result["current"]["method"] == ESTIMATE
    points[-1].update(symbol="ESZ6")
    assert not build(ctx, read)["available"]


def test_archive_fallback_keeps_legacy_summary_only_and_checks_provenance():
    ctx, read = workspace()
    read["candles"][0]["volume"] = None
    p = dict(val=98, poc=100, vah=101, nodes=[99], low_volume_nodes=[100.25], method=ESTIMATE,
             through=EARLY.isoformat(), minutes=210, volume=150)
    row = dict(scope="2026-11-27", origin=EARLY.isoformat(),
               payload=dict(profile=p, source="Schwab", instrument="SPY"))
    records = Mock(return_value=[row])
    ctx.journal = SimpleNamespace(records=records)
    result = build(ctx, read)
    records.assert_called_once_with("SPY", "paper_rth_profile", scope="2026-11-27", limit=16)
    assert not result["current"] and not result["developing"]
    assert result["prior"] == dict(p, archive=True, bins=[], bin_width=None, volume_source="Schwab")
    records.return_value = [
        dict(row, scope="2026-11-26"), dict(row, origin=NOW+M),
        dict(row, payload=dict(row["payload"], instrument="QQQ")),
        dict(row, payload=dict(row["payload"], source="Webull")),
        dict(row, payload=dict(row["payload"], profile=dict(p, through=EARLY-M))),
        dict(row, payload=dict(row["payload"], profile=dict(p, nodes=[float("nan")])))]
    assert build(ctx, read)["prior"] is None


def test_demo_is_chart_only_and_never_reads_live_volume_or_archive():
    ctx, read = workspace()
    ctx.preview, ctx.webull_store, ctx.journal = True, Mock(), Mock()
    read["bars"] = feed([], synthetic=True)
    assert not build(ctx, read)["available"]
    demo = build(ctx, read, chart=True)
    assert demo["preview"] and demo["current"]["method"] == ESTIMATE
    assert not ctx.webull_store.mock_calls and not ctx.journal.mock_calls
    ctx.preview = False
    assert not build(ctx, read, chart=True)["available"]
    read["bars"] = feed([], at=NOW+M)
    assert not build(ctx, read, chart=True)["available"]


def test_cash_minutes_original_rows_sorted_cross_provider_and_clock_checks():
    ctx, read = workspace()
    prior = candles(n=210, start=PRIOR)
    current = read["candles"]
    read["candles"] = current[::-1] + prior + candles(n=1, start=NOW)
    assert cash_minutes(ctx, read) == prior + current
    ctx.now += timedelta(seconds=20)
    current[3]["received_at"] = NOW + timedelta(seconds=10)  # after feed receipt
    prior[2].update(source="Webull")
    current[2].update(stale=True)
    read["candles"].append(current[1])
    assert cash_minutes(ctx, read) == prior[:2] + prior[3:] + current[:1] + current[4:]
    result = build(ctx, read, chart=True)
    assert not result["prior"] and not result["current"]
    read["bars"] = feed([], source="Webull")
    assert cash_minutes(ctx, read) == []


@pytest.mark.parametrize("symbol", ["SPX", "SPY"])
def test_paused_does_not_touch_any_cache_or_journal(symbol):
    ctx, read = workspace(symbol)
    ctx.paused, ctx.webull_store, ctx.journal = True, Mock(), Mock()
    assert cash_minutes(ctx, read) == []
    assert not build(ctx, read, chart=True)["available"]
    assert not build(ctx, read)["available"]
    assert not ctx.webull_store.mock_calls and not ctx.journal.mock_calls


def test_print_receipts_fall_back_by_profile_and_untraded_bins_are_not_nodes():
    ctx, read = workspace()
    points = [dict(time=OPEN+(i+1)*M, volume=10, volume_at_price={"100": 7, "100.10": 3})
              for i in range(10)]
    points[-1]["received_at"] = NOW+M
    cached = Mock(return_value=feed({"points": points}))
    ctx.webull_store = SimpleNamespace(stock_footprint=cached)
    result = build(ctx, read)
    assert result["developing"]["method"] == EXACT and result["current"]["method"] == ESTIMATE
    assert result["developing"]["low_volume_nodes"] == []
    points[2].update(symbol="QQQ")
    assert build(ctx, read)["developing"]["method"] == ESTIMATE


def test_spx_legacy_prior_requires_matching_contract_and_maps_native_levels_once():
    ctx, read = workspace("SPX")
    points = [{**row, "time": row["time_utc"]+M} for row in candles("ESZ6", bump=15)]
    read["paper_futures_bars"] = {"ES": feed(dict(contract="ESZ6", points=points), "ESZ6")}
    p = dict(val=113, poc=115, vah=116, nodes=[114], low_volume_nodes=[115.25],
             method=EXACT, through=EARLY.isoformat(), minutes=210, volume=150)
    row = dict(scope="2026-11-27", origin=EARLY.isoformat(),
               payload=dict(profile=p, source="Webull", instrument="ESZ6"))
    ctx.journal = SimpleNamespace(records=Mock(return_value=[row]))
    result = build(ctx, read)
    assert result["prior"]["poc"] == 100 and result["prior"]["low_volume_nodes"] == [100.25]
    assert p["poc"] == 115 and p["nodes"] == [114]
    row["payload"]["instrument"] = "ESH7"
    assert build(ctx, read)["prior"] is None


def sampled_workspace(skip=(), start=OPEN):
    from schwab_futures import SampledFutures
    book = SampledFutures()
    ctx, read = workspace("SPX")
    for sec in range(0, 601, 5):
        if sec in skip:
            continue
        at = start + timedelta(seconds=sec)
        body = {"/"+root: dict(symbol="/"+root, realtime=True, assetMainType="FUTURE",
                reference=dict(futureActiveSymbol="/"+root+"Z26"),
                quote=dict(tradeTime=int(at.timestamp()*1000), lastPrice=110+(sec%20)*.25,
                           totalVolume=1000+sec, lastSize=1)) for root in ("ES","MES")}
        data = book.observe(body, at)
    snap = Snapshot(data, {"source":"Schwab","delay_minutes":0}, at)
    ctx.schwab_store = SimpleNamespace(client=SimpleNamespace(supports_futures_proxy=True),
                                       get=Mock(return_value=Feed(snap)))
    return ctx, read, snap


def test_sampled_fallback_freezes_basis_and_volume_then_yields_to_webull():
    ctx, read, snap = sampled_workspace()
    data = build(ctx,read)
    assert data["instrument"] == "ESZ26" and data["basis"] == 13.75
    assert data["source"] == "Schwab sampled ES/MES" and not data["prior"]
    assert data["developing"]["minutes"] == 8 and data["developing"]["volume"] == 8*55
    assert data["current"]["volume"] == 10*55 and data["current"]["method"] == "Sampled quote estimate"
    ctx.schwab_store.get.assert_called_once_with("futures_proxy",paused=True)
    snap.data["ES"]["profile_bars"].pop()
    assert build(ctx,read)["instrument"] == "MESZ26"
    points = [{**row,"time":row["time_utc"]+M} for row in candles("ESZ6",bump=5)]
    read["paper_futures_bars"] = {"ES":feed(dict(contract="ESZ6",points=points),"ESZ6")}
    assert build(ctx,read)["source"] == "Webull"


def test_sampled_fallback_rejects_gaps_delay_future_receipt_and_stale_data():
    ctx,read,snap = sampled_workspace(skip=(300,305,310))
    assert not build(ctx,read)["available"]
    ctx,read,snap = sampled_workspace()
    snap.meta["delay_minutes"] = 15
    assert not build(ctx,read)["available"]
    snap.meta["delay_minutes"] = 0
    for seconds in (-13,1):
        ctx.schwab_store.get.return_value = Feed(Snapshot(snap.data,snap.meta,NOW+timedelta(seconds=seconds)))
        assert not build(ctx,read)["available"]


def test_midday_restart_discloses_partial_window():
    ctx, read, snap = sampled_workspace(start=OPEN+60*M)
    ctx.now = NOW+60*M
    read.update(minute_close=ctx.now, bars=feed([], "SPX",at=ctx.now), candles=candles("SPX",70))
    result = build(ctx, read)
    assert "10:30 ET" in result["coverage"] and result["developing"]["minutes"] == 8


def test_worker_keeps_frozen_sample_when_new_quote_arrives_and_never_archives_partial():
    from paper_session_profile import capture
    ctx,read,snap = sampled_workspace()
    ctx.journal = Mock()
    ctx.journal.records.return_value = []
    ctx.profile_quotes = Feed(snap)
    ctx.schwab_store.get.return_value = Feed()
    result = capture(ctx,read,{})
    assert result["source"] == "Schwab sampled ES/MES"
    assert result["developing"]["volume"] == 440 and result["prior"] is None
    assert build(ctx,read)["instrument"] == "ESZ26"
    capture(ctx,read,{},archive=True)
    ctx.journal.insert.assert_not_called()
