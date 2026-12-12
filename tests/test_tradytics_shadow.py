"""No network. Fixed, artificial private export shapes exercise attribution and time boundaries."""
import json
import sys
from copy import deepcopy
from datetime import timedelta

import pytest

from market_session import rth_bounds
from tradytics_shadow import MINUTE, main, run_replay


DAY = "2026-11-27"  # shortened session
OPEN, CLOSE = rth_bounds(DAY)
NOW = OPEN + 20 * MINUTE + timedelta(seconds=20)


def scan(symbol="SPX", at=NOW, state="BULLISH PRESSURE", side=1):
    close = at.replace(second=0)
    signal = dict(processed=at.isoformat(), at=close.isoformat(), version="3.0-shadow.3", mode="Balanced",
                  preview=False, symbol=symbol, session=DAY, source="Schwab", side=side, price=100., state=state,
                  features=dict(net_acceleration=5., velocity=2., footprint_value=-3., relative_volume=1.25, gex=52),
                  freshness=dict(cvd=close.isoformat(), netflow=close.isoformat(), gamma=(at-4*MINUTE).isoformat()),
                  forecasts={"5": dict(lower=99., upper=101.)})
    return dict(symbol=symbol, kind="v3_scan", scope=DAY, origin=at.isoformat(),
                payload=dict(signal=signal, scope="All", received=close.isoformat()))


def history(symbol="SPX", hit=22):
    bars = [dict(time_utc=(OPEN+i*MINUTE).isoformat(), open=100, high=101 if i == hit else 100.2,
                 low=99.8, close=100.1, closed=True) for i in range((CLOSE-OPEN)//MINUTE)]
    return dict(symbol=symbol, scope=DAY, kind="paper_cash_history", origin=(CLOSE+16*MINUTE).isoformat(),
                payload=dict(complete=True, label_only=True, session=DAY, source="Schwab", symbol=symbol,
                             received_at=(CLOSE+15*MINUTE).isoformat(), bars=bars))


def gamma(offset=-5, lag=2, **changes):
    stamp = NOW + timedelta(seconds=offset)
    data = dict(symbol="SPX", view="strikes", date=DAY, time=stamp.isoformat(), spot_at=stamp.isoformat(),
                spot=100.5, unit="usd_per_1pct_move", total=12,
                levels=dict(put_wall=99.0, flip=100., call_wall=100.7))
    return dict(received_at=(stamp+timedelta(seconds=lag)).isoformat(), data={**data, **changes}, meta={})


def test_cli_frozen_inputs_and_paired_warning_times(tmp_path, monkeypatch, capsys):
    journal = tmp_path/"events.jsonl"
    frames = tmp_path/"gamma.jsonl"
    baseline = scan(at=NOW+MINUTE, state="BULLISH IGNITION")
    baseline["payload"] = json.dumps(baseline["payload"])
    journal.write_text("\n".join(json.dumps(x) for x in (history(), baseline, scan(), scan())))
    frames.write_text(json.dumps(gamma()))
    monkeypatch.setattr(sys, "argv", ["tradytics_shadow.py", str(journal), "--gamma", str(frames), "--details"])
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["promotion"] is False and report["option_profitability"] == "unverified"
    assert report["coverage"] == {"scans": 3, "duplicate_minute": 1}
    result = report["comparison"]
    assert result["baseline"]["correct"] == result["extra"]["correct"] == 1
    assert result["combined"]["correct"] == 2 and result["combined"]["precision"] == 1
    assert result["approximate_warning_pairs"]["median_lead_s"] == 60
    assert report["daily"][0]["origins"] == 2
    assert report["cases"][0]["touch_bar_end_et"].endswith("09:53:00-05:00")
    assert report["gamma"]["matched"] == 1


def test_prior_flip_level_and_gamma_sign_do_not_control_warning_direction():
    before = gamma(-35, spot=99.5, total=20)
    now = gamma(total=-10, levels=dict(put_wall=99., flip=101., call_wall=100.5))
    streamed = dict(gamma(lag=1), data={**now["data"], "dte": 0}, transport="stream")
    fixed = [scan(), history()]
    original = deepcopy(fixed)
    report = run_replay(fixed, [now, streamed, before, now], details=True)
    assert fixed == original
    case = report["cases"][0]
    assert case["extra"] == 1 and case["baseline"] == 0 and case["first_touch"] == 1
    assert case["fast"]["cross"] == 1 and case["fast"]["gex_change"] == -30
    assert case["fast"]["gex_sign_change"] and case["fast"]["room_in_bands"] == .5
    assert report["gamma"]["paired_runs"] == 1 and report["gamma"]["median_rest_minus_stream_s"] == 1
    assert report["gamma"]["median_saved_age_s"] == 240
    assert report["gamma"]["median_fast_age_s"] == 5
    assert report["context"]["gex_-1"]["median_abs_move_bp"] == pytest.approx(10)
    assert report["context"]["gex_-1"]["up_first"] == 1
    assert report["context"]["wall_inside_band"]["origins"] == 1
    assert case["cvd_divergence"] is True and case["sampled_divergence"] is None


@pytest.mark.parametrize("bad", [
    gamma(lag=6), gamma(offset=-62), gamma(offset=5), gamma(offset=-5, lag=-1),
    gamma(dte=1), dict(gamma(), transport="stream"), dict(gamma(dte=0), stale=True),
    gamma(stale=True), dict(gamma(), meta={"delay_minutes": 15}), gamma(symbol="SPY"), gamma(view="timeline"),
    gamma(unit="shares"), gamma(date="2026-11-25"), gamma(spot_at=None), gamma(spot_at=NOW.isoformat()),
    gamma(spot_at=(NOW-2*MINUTE).isoformat()), gamma(demo=True), gamma(greek="vanna"),
])
def test_unavailable_gamma_is_unknown_and_keeps_both_baselines(bad):
    report = run_replay([scan(), history()], [bad], details=True)
    assert report["comparison"]["extra"]["correct"] == 1
    assert report["gamma"]["matched"] == 0 and report["cases"][0]["fast"] == {}


def test_no_future_revisions_duplicate_model_runs_or_cross_ticker_leaks():
    fixed = [scan(), history(), scan("SPY"), history("SPY")]
    a = run_replay(fixed, [gamma(), gamma(lag=4), gamma(lag=6, total=-20)], details=True)
    assert a["gamma"]["matched"] == 1 and a["cases"][1]["fast"] == {}
    assert "cross" not in a["cases"][0]["fast"] and a["cases"][0]["fast"]["gex"] == 12
    assert run_replay(fixed, [gamma(), gamma(lag=4, total=-20)])["gamma"]["matched"] == 0
    assert "cross" not in run_replay(fixed, [gamma(-80), gamma()], details=True)["cases"][0]["fast"]


def test_partial_flow_unknown_sampled_cvd_and_price_neither():
    row = scan()
    sig = row["payload"]["signal"]
    sig["freshness"].update(cvd=None, netflow=(NOW+MINUTE).isoformat())
    sig["futures_cvd"] = dict(at=sig["at"], shadow=True, composite=-0.5, agreement="Aligned")
    report = run_replay([row, history(hit=20)], details=True)
    case = report["cases"][0]
    assert case["cvd_divergence"] is None and case["sampled_divergence"] is True
    assert case["flow_available"] is False and report["comparison"]["combined"]["alerts"] == 0
    assert report["comparison"]["unflagged_neither"] == 1
    assert report["context"]["volume_above_median"]["origins"] == 1


def test_complete_same_provider_bars_only_and_half_day_exclusions():
    cash = history()
    cash["payload"]["source"] = "Webull"
    wrong = run_replay([scan(), cash])
    assert wrong["coverage"]["no_matching_history"] == 1
    cash["payload"]["bars"].pop()
    assert run_replay([scan(), cash])["coverage"]["invalid_history"] == 1
    assert run_replay([scan(at=CLOSE-5*MINUTE), history()])["coverage"]["short_horizon"] == 1
    a, b = history(), history(hit=23)
    assert run_replay([scan(), a, b])["coverage"]["conflicting_history"] == 1
    a["payload"]["bars"][22]["low"] = 99
    assert run_replay([scan(), a])["coverage"]["ambiguous"] == 1
    b["payload"]["bars"][21].update(open=101, high=101)
    assert run_replay([scan(), b])["coverage"]["gap"] == 1


def test_first_source_selected_before_label_and_opposite_counts():
    later = scan(at=NOW+timedelta(seconds=1))
    first = scan()
    first["payload"]["signal"]["source"] = "Webull"
    report = run_replay([later, history(), first])
    assert report["comparison"]["origins"] == 0 and report["coverage"]["duplicate_minute"] == 1
    assert report["coverage"]["no_matching_history"] == 1
    wrong = scan(state="BEARISH EXPANSION", side=-1)
    assert run_replay([wrong, history()])["comparison"]["combined"]["opposite"] == 1


def test_nonlive_missing_or_future_origins_fail_closed():
    a, b, c, d = [scan() for _ in range(4)]
    a["payload"]["received"] = (NOW+MINUTE).isoformat()
    b["payload"]["signal"]["preview"] = True
    c["payload"]["received"] = None
    d["symbol"] = "QQQ"
    result = run_replay([a, b, c, d, history()])
    assert result["coverage"]["invalid_scan"] == 4 and result["comparison"]["origins"] == 0


def test_flip_uses_prior_level_and_compares_on_paired_origins_only():
    before = gamma(-35, spot=99.5)
    now = gamma()
    spx = scan()
    spx["payload"]["signal"]["features"].pop("net_acceleration")
    report = run_replay([spx, history(), scan("QQQ"), history("QQQ")], [before, now])
    comparison = report["comparison"]["flip_comparison"]
    assert comparison["observable"] == 1
    assert comparison["baseline"]["alerts"] == comparison["pressure"]["alerts"] == 0
    assert comparison["crossing"]["alerts"] == comparison["crossing"]["correct"] == 1
    away = run_replay([spx, history()], [gamma(-35, spot=100.8), now])
    assert away["comparison"]["flip_comparison"]["crossing"]["alerts"] == 0
    assert run_replay([spx])["daily"][0]["excluded"] == {"no_matching_history": 1}


def test_native_record_and_journal_are_replayable_and_unchanged(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from research_journal import Journal
    from tradytics_feed import Feed, Snapshot
    from v3_movement import record, signal

    journal = Journal(tmp_path/"paper.sqlite3", dsn="")
    monkeypatch.setenv("QD_V3_MODE", "Balanced")
    ctx = SimpleNamespace(ticker="SPY", price_provider="Schwab", preview=False, paused=False, now=NOW,
                          session=OPEN.date(), expiry=None, scope="All")
    cash = history("SPY")
    candles = deepcopy(cash["payload"]["bars"][:20])
    candles[-1].update(low=99.5, close=100.)
    cash["payload"]["bars"][21].update(low=99.99)
    close = OPEN + 20*MINUTE
    read = dict(bars_ready=True, candles=candles, minute_close=close, bars=Feed(Snapshot({}, {}, close)))
    plan = dict(status="WAIT", score=0)
    plan["movement_v3"] = signal(ctx, read, plan, Feed(), [], "unavailable", {})
    assert record(journal, ctx, read, plan, paper_review=True)
    assert journal.insert("close", "SPY", cash["kind"], DAY, cash["origin"], cash["payload"])

    def exported():
        with journal.connection() as db:
            return [dict(zip(("id", "symbol", "kind", "scope", "origin", "payload"), r)) for r in
                    db.execute("SELECT id,symbol,kind,scope,origin,payload FROM qd25_observation")]

    frozen = exported()
    first = run_replay(frozen)
    assert first == run_replay(reversed(frozen))
    assert first["comparison"]["origins"] == 1 and first["comparison"]["flip_comparison"]["observable"] == 0
    assert exported() == frozen and len(frozen) == 2


def test_fixed_window_cash_move_with_and_without_scans():
    cash = history()
    cash["payload"]["bars"][24].update(high=101., close=101.)
    prior = scan(at=NOW-MINUTE)
    seen = [scan(at=NOW+i*MINUTE, state="QUIET") for i in range(5)]
    partial = run_replay([cash, prior, *seen[:-1]])["independent_windows"][0]
    assert partial["windows"] == 42 and partial["large_moves"] == 1
    assert partial["incomplete"] == 1 and partial["unflagged"] == 0
    assert partial["largest"]["prior_baseline"] == 0 and partial["largest"]["prior_challenger"] == 1
    whole = run_replay([cash, *seen])["independent_windows"][0]
    assert whole["largest"]["prior_baseline"] is None and whole["unflagged"] == 1
    assert run_replay([cash])["independent_windows"][0]["largest"]["unflagged"] is None
