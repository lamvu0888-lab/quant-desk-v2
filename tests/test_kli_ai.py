from datetime import timedelta

import pytest

from gemini_advisor import AdvisorQueue, OpenAIAdvisor, ResponseError
from kli_ai import assessment, observe, schema, validated
from market_session import rth_bounds
from research_journal import Journal
from test_openai_intelligence import response


NOW = rth_bounds("2026-11-20")[0] + timedelta(minutes=20)


def candidate():
    zone = {"id": "swing:100", "price": 100, "low":99.95,"high":100.05, "strength": 75, "explanation": "Prior high"}
    return dict(symbol="AMD", source="Webull", spot=100.01, zone=zone, zones=[zone], direction=1,
                status="REVERSAL WATCH", setup="KLI bounce", confirmations={"fresh flow": True},
                reasons=["Awaiting executable quotes"], trigger=100.1, stop=99.6, tp1=101, tp2=102, hold=10)


def answer(data):
    fields = schema(data)["properties"]
    result = {k:v["enum"][0] for k, v in fields.items()}
    result.update(reaction="bounce", bias="bullish", supporting="fresh flow", timing="developing")
    result.update({k:k for k in ("trigger","stop","tp1","tp2","hold")})
    return result


def test_paid_kli_requires_current_symbol_permission_and_restores_only_frozen_prices(tmp_path):
    import json
    journal = Journal(tmp_path/"kli",dsn="")
    queue = AdvisorQueue(journal)
    queue.start()
    plan = candidate()
    assert observe(journal, "AMD", NOW, plan) is None
    ident = observe(journal, "AMD", NOW, plan, ai_enabled=True)
    assert ident
    assert not observe(journal, "AMD", NOW+timedelta(seconds=5), dict(plan, spot=100.12), ai_enabled=True)
    drifting = dict(plan, zone=dict(plan["zone"], id="swing:100.02", price=100.02))
    assert not observe(journal, "AMD", NOW+timedelta(seconds=15), drifting, ai_enabled=True)
    with journal.connection() as db:
        frozen = json.loads(db.execute("SELECT input FROM qd_gemini_job").fetchone()[0])
    output = answer(frozen)
    with pytest.raises(ResponseError):
        validated(frozen, dict(output, trigger="invented price"))
    with pytest.raises(ResponseError):
        validated(frozen, dict(output, bias="neutral"))
    def post(url, **kw):
        assert kw["json"]["text"]["format"]["name"] == "kli"
        return response({"status":"completed","usage":{"input_tokens":75,"output_tokens":20},
                         "output":[{"content":[{"type":"output_text","text":json.dumps(output)}]}]})
    client = OpenAIAdvisor(journal, "kli-fixture", {}.get, post=post,
                           lookup=lambda *a,**k:response({"id":"gpt-6.2-sol","object":"model"}))
    assert not queue.process_one(client, lambda: NOW, plan_symbols=("SPY",))
    journal.insert("allowed", "DESK", "watch_permissions", "watchlist", NOW, {"ai":["AMD"]})
    assert queue.process_one(client, lambda: NOW, plan_symbols=("SPY",))
    current = assessment(journal,"AMD",NOW,plan)
    assert current["answer"]["selected_level"] == 100 and current["answer"]["stop"] == 99.6
    assert current["answer"]["supporting_evidence"] == "Confirmed: fresh flow"
    assert not assessment(journal,"AMD",NOW+timedelta(minutes=3),plan).get("answer")
    assert not assessment(journal,"AMD",NOW,dict(plan,status="AVOID")).get("answer")
    assert not observe(journal,"AMD",NOW,dict(plan,source="Sandbox"),ai_enabled=True)


def test_changed_thesis_expires_queued_review_and_deduplicates(tmp_path):
    import json
    journal = Journal(tmp_path/"changes",dsn="")
    queue = AdvisorQueue(journal)
    queue.start()
    plan = candidate()
    assert not observe(journal,"AMD",NOW,dict(plan,status="AVOID"),ai_enabled=True)
    first = observe(journal,"AMD",NOW,plan,ai_enabled=True)
    second = observe(journal,"AMD",NOW+timedelta(seconds=10),dict(plan,status="AVOID"),ai_enabled=True)
    assert first and second and first != second
    with journal.connection() as db:
        assert db.execute("SELECT state FROM qd_gemini_job WHERE id=?", (first,)).fetchone()[0] == "expired"
        data = json.loads(db.execute("SELECT input FROM qd_gemini_job WHERE id=?", (second,)).fetchone()[0])
        assert data["previous_thesis"]["event"] == "reversal"
    with pytest.raises(ResponseError):
        validated(data, answer(data))


def test_approach_and_posttrade_reviews_preserve_model_and_measurement_context():
    from gemini_advisor import evidence
    from kli_ai import snapshot
    plan = dict(candidate(), strategy_family="KLI",flow="Unavailable",cvd="Estimated",status="APPROACHING KEY LEVEL")
    original = {"symbol":"AMD","gex":500,"flow_confirmation":{"intervals":[{"close":"market-time","net":None}]},
                "model":{"ev_r":.15},"cvd_proxy":{"quality":"estimated"}}
    data = snapshot("AMD", NOW, plan,[{"track":"Key Level Intelligence","net_pnl_usd":-8}],original)
    assert data["workspace"]["dealer"]["gex"] == 500
    assert data["workspace"]["cvd"]["quality"] == "estimated"
    assert data["workspace"]["monte_carlo"]["ev_r"] == .15
    assert data["prior_settled_reviews"][0]["net_pnl_usd"] == -8
    assert evidence(plan)["key_level"]["price"] == 100
