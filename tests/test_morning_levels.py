"""Keep the original watch prices in the cards without a separate price table."""
from copy import deepcopy

import pytest

from gemini_advisor import LEGS
from morning_levels import Watch, watch_levels
from morning_overview import _scenario


def scenarios():
    return {name: {"setup": "Wait", "reason": "Wait for confirmation."} for name in LEGS}


def test_spx_retains_watch_prices_without_a_new_trade():
    prices = {"RTH open":7081.46, "RTH high":7126.60, "RTH low":6983.92, "RTH close":6984.49,
              "SPREADEX:SPX":7030, "ES":7050, "midpoint":7032.975}
    legs = scenarios()
    legs["B"]["setup"] = "Liquidity sweep rejection"
    before = deepcopy(legs)
    watches = watch_levels(prices, legs)
    assert watches == {"A": Watch(7081.46, 7126.6), "C support": Watch(6983.92, 6984.49),
                       "C resistance": Watch(7126.6, 7081.46)}
    body = _scenario("A", legs["A"], watches["A"])
    assert "Watch only" in body and "7,081.46" in body and "7,126.60" in body
    assert "Trigger" not in body and "Target" not in body and legs == before


@pytest.mark.parametrize("low,high,nearby", [(700.29,704.36,701.26), (634.40,640.04,634.6398)])
def test_etf_cards_keep_exact_adjacent_observations(low, high, nearby):
    cash = {"PRE high":high, "PRE low":low, "ATH close":nearby, "RTH low":low-1,
            "RTH high":high+1, "OVN high":float("nan")}
    legs = scenarios()
    watches = watch_levels(cash, legs)
    assert watches["C support"] == Watch(low, nearby)
    assert watches["C resistance"] == Watch(high, nearby)
    assert str(nearby) in _scenario("C support",legs["C support"],watches["C support"])


def test_deduplicate_prices_and_never_wrap_around_at_an_edge():
    legs = scenarios()
    prices = {"PRE low":95, "RTH low":95, "PRE close":100, "PRE high":107}
    watches = watch_levels(prices, legs)
    assert watches["C support"] == Watch(95,100)
    assert watches["A"] == Watch(107,None) and watches["B"] == Watch(95,None)
    legs["C support"]["setup"] = "Range reversal"
    assert "C support" not in watch_levels(prices, legs)
    assert watch_levels({"RTH high":None, "PRE low":-10, "OVN low":True, "ignored":101}, legs) == {}
