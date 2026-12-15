"""Price-only timing diagnostics cannot change standalone paper entries."""
from research.flow_timing import EARLY_FLOW, EARLY_MOVE, ORIGINAL_WAIT, report, signals


def observation(**changes):
    row = dict(family="original", matched=True, possibilities=1, score=75, side=-1,
               symbol="SPX", t="2026-12-15T12:13:42-05:00", hold=15, outcome="neither",
               origin="2026-12-15T17:13:42.001000+00:00", bar="2026-12-15T17:13:00+00:00",
               phase="setup rejected", gate=ORIGINAL_WAIT, floor5=500, net5=-510,
               close5="2026-12-15T17:10:00+00:00", close1="2026-12-15T17:13:00+00:00",
               net1=-130, change1=-29, velocity=-1.2, accel=-.5)
    return {**row, **changes}


def test_keep_score_other_blockers_and_exact_scan_identity():
    for field, value in (("score", 59), ("gate", "Opposing trend · " + ORIGINAL_WAIT),
                         ("phase", "data not ready"), ("possibilities", 2), ("matched", None),
                         ("floor5", 0), ("origin", "2026-12-15T17:12:59+00:00"),
                         ("origin", "2026-12-15T17:14:00+00:00")):
        assert not signals(observation(**{field: value}))


def test_original_changes_only_the_required_flow_closes():
    assert set(signals(observation())) == {"original_1x5m", "original_2x1m", "original_1x1m"}
    assert signals(observation(close1=None)) == ("original_1x5m",)
    assert signals(observation(net5=-499, change1=-31)) == ("original_1x1m",)
    assert not signals(observation(close5="2026-12-15T17:15:00+00:00", net1=105))
    assert not signals(observation(net5=-490, close1="2026-12-15T17:12:00+00:00"))


def test_early_needs_directional_price_and_flow_per_minute():
    row = observation(family="early", gate=EARLY_FLOW + " · " + EARLY_MOVE,
                      side=1, net1=120, change1=18, velocity=1.1, accel=.8)
    assert set(signals(row)) == {"early_1x1m", "early_2x1m"}
    assert signals({**row, "change1": 24}) == ("early_1x1m",)
    assert signals({**row, "accel": 1.2}) == ("early_1x1m",)
    assert not signals({**row, "velocity": -.2})
    assert not signals({**row, "net1": -200})


def test_unresolved_first_signal_blocks_later_winner_across_providers():
    first = observation(source="Schwab", outcome="ambiguous partial minute")
    second = observation(source="Webull", t="2026-12-15T12:14:02-05:00",
                         origin="2026-12-15T17:14:02+00:00", bar="2026-12-15T17:14:00+00:00",
                         phase="option ranking rejected", outcome="target_first")
    result = report([second, first, observation(matched=False)])
    assert result["unmatched_rows"] == 1
    assert result["baseline_pre_rank"] == {"option ranking rejected": 1}
    assert result["rules"]["original"]["paths"] == {"target_first": 1}
    assert result["rules"]["original_1x5m"] == {
        "observations": 2, "windows": 1, "paths": {"ambiguous partial minute": 1}}
    assert signals(first) == signals({**first, "outcome": "stop_first"})
