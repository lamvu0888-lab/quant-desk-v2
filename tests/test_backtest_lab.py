from copy import deepcopy
from datetime import timedelta
from threading import Event
from types import SimpleNamespace

import pytest

import rotation
from backtest_lab import catalog, execution, metrics, store
from backtest_lab import replay as r
from backtest_lab import vendor as v
from backtest_lab.cycle import cycle
from research_journal import Journal
from tests.test_cash_replay import MIN, NOW, OPEN, SESSION, history
from tests.test_openai_postgres import worker_journals as worker_journals


def test_additive_postgres(worker_journals):
    a, b = worker_journals[:2]
    store.migrate(a)
    store.migrate(b)
    assert store.save(a, "audit", SESSION, "SPY", {"v": 1})
    assert not store.save(b, "audit", SESSION, "SPY", {"v": 1})
    assert len(store.fetch(b, "audit")) == 1


@pytest.fixture
def j(tmp_path):
    j = Journal(tmp_path / "lab.db", dsn="")
    store.migrate(j)
    return j


def test_assisted(j):
    p = catalog.prompt(rotation.FAIL, "SPY", SESSION)
    assert p["id"] in p["text"] and len(catalog.inventory()) >= 150
    ids = {p["id"]: dict(day=SESSION, symbol="SPY")}
    response = dict(
        id=9, title=p["id"], messages=[], runs=[dict(run_id="a", stats={"round_trips": 1}, code="never run me")]
    )
    assert not v.import_detail(j, response, {})
    assert v.import_detail(j, response, ids) == 1
    assert not v.import_detail(j, response, ids)
    assert store.fetch(j, "vendor_run")[0]["body"]["parity"] == "Unverified"
    response["runs"][0]["code"] = "apiKey=secret"
    assert not v.import_detail(j, response, ids)


def test_auth_quota(j):
    def get(url, **kw):
        assert not kw["allow_redirects"] and kw["headers"]["Authorization"] == "Bearer secret"
        return SimpleNamespace(
            status_code=403 if "account" in url else 429, headers={"X-RateLimit-Limit-Day": "50000"}
        )

    client = v.Reader("secret", "bearer", get, lambda _: None)
    v.sync(j, SESSION, client)
    v.sync(j, SESSION, client)
    assert [r["status"] for r in client.calls] == [403, 429]
    assert client.limits["Limit-Day"] == 50000
    assert "secret" not in str(store.fetch(j, "audit"))
    with pytest.raises(ValueError):
        client.read("account/backtests/1?override")
    client = v.Reader(
        "secret",
        "query",
        lambda *a, **kw: SimpleNamespace(status_code=200, headers={}, json=lambda: dict(data=[])),
        lambda _: None,
    )
    for _ in range(50):
        client.read("files")
    assert len(client.calls) == 24


def test_asof():
    at = OPEN + 37 * MIN
    data = dict(symbol="SPX", time=at.isoformat(), requested=at.isoformat(), total=5)
    assert v.safe_snapshot(data, "SPX", at)
    for when in (at - MIN, at + 7 * MIN, at + timedelta(days=1)):
        assert not v.safe_snapshot(data, "SPX", when)
    assert not v.safe_snapshot(dict(data, spot_at=(at + MIN).isoformat()), "SPX", at)
    assert not v.safe_snapshot(data, "SPY", at)
    assert not r.context([data], {at: 1}, at, "SPX")[0]["regime"]
    assert r.context([data], {at: 1}, at + 2 * MIN, "SPX")[1] == 1


def test_prefix_parity():
    bars = history()["payload"]["bars"]
    hist = {s: {SESSION: ("Schwab", deepcopy(bars), NOW)} for s in v.SYMBOLS}
    rows, _ = r.replay("SPY", SESSION, hist)
    direct = rotation.evaluate("SPY", bars[:35], 35, 175, 100, pair=(0.0, 0.0))
    assert rows[34]["books"] == {k: v["reason"] for k, v in direct["rows"].items()}
    hist["SPY"][SESSION][1][35]["close"] = 200
    assert rows[:35] == r.replay("SPY", SESSION, hist)[0][:35]
    hist["SPY"][SESSION][1][35]["closed"] = False
    with pytest.raises(ValueError):
        r.replay("SPY", SESSION, hist)


def test_ambiguous():
    bars = history()["payload"]["bars"]
    assert r.cash_path(bars, 0, 1, 99, 101)["move"] is None
    assert not r.cash_path(bars, 200, 1, 99, 101)
    bars[1]["open"] = 98
    assert r.cash_path(bars, 0, 1, 99, 101)["move"] == -2


def test_fills():
    code = "SPXW261127C06000000"
    c = dict(contract=code, expiry=SESSION, strike=6000, type="call", selected_at=OPEN)
    intent = dict(symbol="SPX", signal=OPEN, side=1, stop=5990, target=6020)

    def q(t, bid):
        at = OPEN + timedelta(seconds=t)
        return dict(
            time=at,
            received=at,
            contract=code,
            source="test",
            bid=bid,
            ask=bid + 0.1,
            evidence="Real quotes",
            bid_size=1,
            ask_size=1,
        )

    events = [q(0, 1.7), q(1, 1.9), q(3, 1.40), q(4, 1.2)]
    assert execution.simulate(intent, c, events)["pnl"] == -81.30
    assert execution.simulate(intent, c, events, slip=0.02)["pnl"] < -81.3
    assert execution.simulate(intent, c, events, size=2)["status"] == "Missing entry quote"
    assert execution.simulate(intent, c, events[:-1])["status"] == "Missing exit quote"
    assert execution.simulate(intent, c, events, evidence="Estimated")["status"] == "Missing entry quote"
    assert execution.simulate(intent, dict(c, contract=code.replace("W", "")), events)["status"].startswith(
        "Ineligible"
    )
    t = OPEN + timedelta(seconds=2)
    events.append(dict(underlying="SPX", source="test", price=5989, time=t, received=t))
    assert execution.simulate(intent, c, events)["reason"] == "Structure"


def test_holdout():
    assert metrics.recommendation([], [])["choice"] == "NO TRADE"
    samples = [dict(day=f"{i:04}", variant="a", pnl=1) for i in range(101) for _ in range(3)]
    assert metrics.walk(samples)[0]["variant"] == "a"
    assert metrics.walk(samples) == metrics.walk(
        [dict(r, pnl=-900) if int(r["day"]) >= 81 else r for r in samples]
    )
    assert metrics.interval(samples[:10]) is None


def populate(j):
    from gemini_advisor import AdvisorQueue
    from paper_engine import PaperLedger

    AdvisorQueue(j).start()
    PaperLedger(j).start(NOW)
    for s in v.SYMBOLS:
        item = history()["payload"]
        item["symbol"] = s
        item["chart_weights"] = {b["time_utc"]: [1, None] for b in item["bars"]}
        j.insert(s, s, "paper_cash_history", SESSION, NOW, item)
    cycle(j, NOW + 30 * MIN, "", "query", Event())
    assert not store.fetch(j, "failure"), store.fetch(j, "failure")
    assert len(store.fetch(j, "study")) == 3
    assert len(store.fetch(j, "prompt")) == 24
    assert store.fetch(j, "daily")[0]["body"]["decision"]["choice"] == "NO TRADE"


def test_cycle(j):
    populate(j)
    cycle(j, NOW + 31 * MIN, "", "query", Event())
    assert len(store.fetch(j, "daily")) == 1


def test_app(j):
    from streamlit.testing.v1 import AppTest

    from backtest_lab.view import SECTIONS

    populate(j)
    app = AppTest.from_string(
        f"""from research_journal import Journal
from backtest_lab.view import render
render(Journal(path={str(j.path)!r},dsn=""))
""",
        default_timeout=20,
    ).run()
    assert not app.exception
    for mode in app.selectbox[1].options:
        app.selectbox[1].select(mode).run()
        assert not app.exception
    for section in SECTIONS:
        app.segmented_control[0].set_value(section).run()
        assert not app.exception


def test_paired_missing():
    from backtest_lab.studies import paired

    common = dict(symbol="SPY", strategy="S", day=SESSION, signal="09:50")
    rows = [
        dict(common, variant=r.BASE, move=1),
        dict(common, variant="later", move=2),
        dict(common, variant="later", move=17, signal="10:30"),
    ]
    assert paired(rows)[0]["paired"] == 1 and paired(rows)[0]["mean_difference"] == 1


def test_factors_no_leak():
    from backtest_lab.studies import directional, ladder_study

    bars = history()["payload"]["bars"]
    before = list(directional(bars[:110]))
    bars[110].update(high=200, close=180)
    assert list(directional(bars))[: len(before)] == before
    g = dict(
        time=(OPEN + 5 * MIN).isoformat(),
        requested=(OPEN + 6 * MIN).isoformat(),
        symbol="SPY",
        levels={"call_wall": 100.5},
        rows=[dict(net=-7), dict(net=3)],
        total=-4,
    )
    rows = ladder_study("SPY", SESSION, bars, [("all", g)])
    assert rows[0]["touched"] and rows[0]["concentration"] == 0.7
    assert not ladder_study("SPY", SESSION, bars, [("all", dict(g, time=(OPEN + 7 * MIN).isoformat()))])


def test_selector_separates_holdout_and_revisions():
    row = dict(
        symbol="SPY",
        day=SESSION,
        body=dict(
            intent=dict(
                signal=OPEN.isoformat(),
                strategy="S",
                version="A",
                regime="Range",
                partition="oos",
                parity_verified=True,
                frozen_through="2026-11-20",
            ),
            results=[
                dict(
                    rank=1,
                    width=1,
                    slip=0,
                    rule="Baseline",
                    evidence="Real quotes",
                    status="Closed",
                    exit=NOW.isoformat(),
                    pnl=2,
                )
            ],
        ),
    )
    assert metrics.validated_trials([row], SESSION)[0]["pnl"] == 2
    assert not metrics.validated_trials([row, row], SESSION)
    row["body"]["intent"]["partition"] = "holdout"
    assert not metrics.validated_trials([row], SESSION)


@pytest.mark.parametrize("day,total", [(SESSION, 21), ("2026-12-16", 24)])
def test_secondary_routes_share_reserve(j, day, total):
    def get(url, **kw):
        return SimpleNamespace(
            status_code=200,
            headers={"X-RateLimit-Remaining-Day": "45000", "X-RateLimit-Remaining": "290"},
            json=lambda: dict(data=[]),
        )

    client = v.Reader("hidden", "bearer", get, lambda _: None)
    v.sync(j, day, client)
    v.probe_routes(j, day, client)
    v.probe_routes(j, day, client)
    assert len(client.calls) == total
    assert len(store.fetch(j, "route_probe")[0]["body"]["calls"]) == 5
    assert not store.fetch(j, "gamma_all")
