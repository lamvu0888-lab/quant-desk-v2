"""The level guide uses only that morning's recorded cash prices."""
from copy import deepcopy

import pytest

from gemini_advisor import LEGS, FLOW_CHOICES
from morning_levels import guide
from morning_overview import _guide_html, _scenario


def scenarios():
    return {name: {"setup": "Wait", "reason": "Wait for confirmation."} for name in LEGS}


def leg(trigger, invalidation, target, levels, setup="Breakout and retest"):
    result = {"setup": setup, "flow": FLOW_CHOICES[1], "reason": "Check the retest.", "hold_minutes": 15}
    for key, label in (("trigger",trigger), ("invalidation",invalidation), ("target",target)):
        result[key] = levels[label]
        result[key+"_label"] = label
    return result


def test_spx_paths_from_dec15_never_create_orders_or_use_indicative_prices():
    prices = {"RTH open":7081.46, "RTH high":7126.60, "RTH low":6983.92, "RTH close":6984.49,
              "SPREADEX:SPX":7030, "ES":7050, "midpoint":7032.975}
    legs = scenarios()
    legs["B"] = leg("RTH open", "RTH high", "RTH close", prices, "Liquidity sweep rejection")
    before = deepcopy(legs)
    rows, watches = guide(prices, legs)
    assert [r.price for r in rows] == [7126.6,7081.46,6984.49,6983.92]
    assert rows[0].higher is None and rows[-1].lower is None
    assert (rows[1].higher, rows[1].lower) == (7126.6,6984.49)
    assert watches == {"A":7081.46, "C support":6983.92, "C resistance":7126.6}
    assert "Sweep above first" in rows[1].notes[0] and "two aligned 5m flow closes" in rows[1].notes[0]
    assert "No intermediate level" in rows[1].notes[0]
    assert "B invalidation" in rows[0].notes[0] and "B target" in rows[2].notes[0]
    body = _scenario("A", legs["A"], rows[1])
    assert "Watch only" in body and "7,081.46" in body and "7,126.60" in body
    assert "Trigger" not in body and "Target" not in body and legs == before
    html = _guide_html(rows)
    assert "No higher level" in html and "No lower level" in html and "7,032" not in html
    assert html.count("Hold / break ↑") == html.count("Reject / break ↓") == len(rows)


@pytest.mark.parametrize("trigger, middle, target, route",[
    (700.29, 700.1101, 697.43, "Watch 700.1101 → target 697.43"),
    (634.40, 631.82, 631.80, "Watch 631.82 → target 631.80")])
def test_etf_bearish_route_preserves_nearby_distinct_levels(trigger, middle, target, route):
    cash = {"PRE high":trigger+4, "PRE low":trigger, "ATH close":middle, "RTH close":target,
            "RTH low":target-1, "OVN high":float("nan")}
    legs = scenarios()
    legs["B"] = leg("PRE low", "PRE high", "RTH close", cash)
    rows, watches = guide(cash,legs)
    assert len(rows)==5 and rows[1].lower==middle and rows[2].lower==target
    assert watches["C support"]==trigger and "B" not in watches
    assert route in rows[1].notes[0] and "retest" in rows[1].notes[0]
    assert "confirmed range" in rows[1].notes[1]


def test_upward_order_duplicate_labels_shared_roles_and_range_confirmation():
    prices = {"PRE low":95, "RTH low":95, "RTH open":98, "PRE open":100, "PRE high":107,
              "RTH close":102, "ATH low":93, "OVN open":105, "RTH high":110}
    legs = scenarios()
    legs["A"] = leg("PRE open","PRE low","PRE high",prices)
    legs["C support"] = leg("RTH low","ATH low","PRE open",prices,"Range reversal")
    rows, watches = guide(prices, legs)
    mapped = {r.price:r for r in rows}
    assert len(mapped) == len(rows) == 8
    assert set(mapped[95].labels) == {"Prior session low", "Premarket low"}
    assert "confirmed range reversal" in mapped[95].notes[0]
    assert "A invalidation" in " ".join(mapped[95].notes) and "C support" not in watches
    assert "102.00 → 105.00 → target 107.00" in mapped[100].notes[0]
    assert "C support target" in " ".join(mapped[100].notes)
    assert "110.00" not in mapped[100].notes[0]


def test_no_fabricated_checkpoint_when_data_is_missing():
    legs = scenarios()
    assert guide({"RTH high":None, "PRE low":-10, "OVN low":True, "ignored":101}, legs) == ([], {})
    assert "No verified" in _guide_html([])
    cash = {"PRE open":100,"PRE low":95,"PRE high":110}
    legs["A"] = leg("PRE open","PRE low","PRE high",cash)
    legs["A"]["target"]=120
    with pytest.raises(ValueError):
        guide(cash,legs)
