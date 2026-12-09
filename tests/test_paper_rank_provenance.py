from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import contract_recommendation as ranking
from contract_sources import BROKER_SOURCE_MISMATCH, SIMULATED_BROKER_QUOTE, contract_chain
from paper_evidence import stages
from paper_rank_audit import RankAttempt
from tests.test_contract_recommendation import NOW, PLAN, inputs, quote_feed
from tradytics_feed import Feed, Snapshot


def venue_book(ctx, source, *, row_fields=None, meta_fields=None):
    base = quote_feed(0, ctx, "call", source=source)
    row = {**base.rows[0], **(row_fields or {})}
    return Feed(Snapshot([row], {**base.snapshot.meta, **(meta_fields or {})}, NOW))


def paper_pair(inputs, monkeypatch):
    ctx, _ = inputs
    ctx.monitor_features = ("monitor", "paper")
    ctx.paper_risk_clock = lambda: NOW
    ctx.has_webull_options = True
    ctx.schwab_store = SimpleNamespace(get=Mock(return_value=Feed()))
    ctx.option_chain = Mock()
    expiry = ctx.session.isoformat()
    listing = Feed(Snapshot([{"symbol":"SPY", "expiry":expiry}], {"symbol":"SPY"}, NOW))
    monkeypatch.setattr(ranking, "contract_expirations", lambda _: listing)
    monkeypatch.setattr(ranking, "contract_chain", contract_chain)
    return ctx, expiry


@pytest.mark.parametrize("row_fields,meta_fields,gate", [
    ({}, {"source":"Tradytics"}, BROKER_SOURCE_MISMATCH),
    ({"source":"Schwab"}, {}, BROKER_SOURCE_MISMATCH),
    ({"source":"Preview"}, {}, SIMULATED_BROKER_QUOTE),
    ({"synthetic":True}, {}, SIMULATED_BROKER_QUOTE),
    ({"simulated":True}, {}, SIMULATED_BROKER_QUOTE),
    ({}, {"simulated":True}, SIMULATED_BROKER_QUOTE),
])
def test_paper_rejects_wrong_provenance_and_accepts_valid_secondary(inputs, monkeypatch, row_fields, meta_fields, gate):
    ctx, _ = paper_pair(inputs, monkeypatch)
    primary = venue_book(ctx, "Webull", row_fields=row_fields, meta_fields=meta_fields)
    ctx.option_chain.return_value = primary, "Webull"
    trace = RankAttempt(PLAN, None, ctx)
    rejected = ranking.recommend(ctx, PLAN, {}, remaining_loss=1000, trace=trace)
    assert rejected["selected"] is None and rejected["reason"] == gate
    assert stages({**PLAN, "contract_recommendation":rejected}, "SPY", NOW)["rank_gate"] == gate
    assert trace.rows[0]["reason"] == gate and not trace.rows[0]["eligible"]
    assert trace.listings[0]["provenance_gate"] == (gate if meta_fields else None)
    ctx.schwab_store.get.return_value = venue_book(ctx, "Schwab")
    selected = ranking.recommend(ctx, PLAN, {}, remaining_loss=1000)["selected"]
    assert selected["source"] == "Schwab" and selected["contract"] == primary.rows[0]["contract"]


@pytest.mark.parametrize("where", ["prior", "replacement"])
@pytest.mark.parametrize("fields", [{"synthetic":True}, {"simulated":True}, {"demo":True}, {"source":"Preview"}])
def test_cache_replacement_requires_two_native_books(inputs, monkeypatch, where, fields):
    ctx, expiry = paper_pair(inputs, monkeypatch)
    prior = venue_book(ctx, "Webull", row_fields=fields if where == "prior" else None)
    fresh = venue_book(ctx, "Webull", row_fields=fields if where == "replacement" else None)
    replacement = Feed(Snapshot(fresh.rows, fresh.snapshot.meta, NOW+timedelta(seconds=1)))
    ctx.option_chain.return_value = replacement, "Webull"
    ctx.paper_option_chain_at_cutoff = ("SPY", expiry, NOW, prior)
    rejected = ranking.recommend(ctx, PLAN, {}, remaining_loss=1000)
    assert rejected["selected"] is None
    ctx.schwab_store.get.return_value = venue_book(ctx, "Schwab")
    assert ranking.recommend(ctx, PLAN, {}, remaining_loss=1000)["selected"]["source"] == "Schwab"


def test_legacy_rows_without_optional_source_still_qualify(inputs, monkeypatch):
    ctx, _ = paper_pair(inputs, monkeypatch)
    primary = venue_book(ctx, "Webull")
    primary.snapshot.meta.pop("source")
    ctx.option_chain.return_value = primary, "Webull"
    assert ranking.recommend(ctx, PLAN, {}, remaining_loss=1000)["selected"]["source"] == "Webull"


def test_clean_row_in_mixed_paper_book_still_qualifies(inputs, monkeypatch):
    ctx, _ = paper_pair(inputs, monkeypatch)
    mixed = quote_feed(0, ctx, "call")
    flagged = mixed.rows[0]["contract"]
    mixed.rows[0]["sandbox"] = True
    ctx.option_chain.return_value = mixed, "Webull"
    ranked = ranking.recommend(ctx, PLAN, {}, remaining_loss=1000)
    assert ranked["selected"] and ranked["selected"]["contract"] != flagged
    assert next(r for r in ranked["candidates"] if r["contract"] == flagged)["reason"] == SIMULATED_BROKER_QUOTE


def test_workspace_and_comparison_routing_still_use_the_adapter_label(inputs, monkeypatch):
    ctx, _ = paper_pair(inputs, monkeypatch)
    ctx.option_chain.return_value = venue_book(ctx, "Webull", meta_fields={"source":"Schwab"}), "Webull"
    assert ranking.recommend(ctx, {**PLAN, "gemini":{}}, {}, remaining_loss=1000)["selected"]["source"] == "Webull"
    del ctx.paper_risk_clock
    assert ranking.recommend(ctx, PLAN, {}, remaining_loss=1000)["selected"]["source"] == "Webull"
