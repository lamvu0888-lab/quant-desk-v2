import json, os
from pathlib import Path
import pytest
from cryptography.exceptions import InvalidTag
from execution_lab.engine import MockDX
from execution_lab.feed import quotes, ticket, universe, project
from execution_lab.rules import (
    account,
    ratchet,
    Reject,
    hours,
    policy,
    normalize,
    instrument,
)
from execution_lab.gateway import Channel, wall, command
from execution_lab.research import diagnostic, study, evaluate, bootstrap, tape
from execution_lab.store import Log
from research_journal import Journal

T = hours("2026-12-17")[0] + 1800000
SER = list(universe(T))
C = SER[4][0]
A = "MOCK-001"


def setup(scenario="Normal", qty=1):
    e = MockDX()
    e.tick(T, quotes(T, SER, scenario))
    e.mode("Mock Automatic")
    e.d["connected"] = True
    return e, ticket(e, C, [A], qty)


def send(e, s):
    e.receive(s)
    for a in s["accounts"]:
        e.execute(s["signal_id"], a)


def opened():
    e, s = setup()
    send(e, s)
    e.tick(T + 110)
    return e, s


def positions(e):
    return e.d["accounts"][A]["positions"]


@pytest.mark.parametrize(
    "key,v",
    [
        ("strike", 7001),
        ("option_type", "PUT"),
        ("multiplier", 10),
        ("settlement", "AM"),
        ("expiration", "2026-12-18"),
        ("root", "SPX"),
    ],
)
def test_mismatch(key, v):
    e, s = setup()
    s["contract"] = dict(s["contract"], **{key: v})
    send(e, s)
    assert not e.active(A) and e.events[-1]["reason"] == "contract mismatch"


@pytest.mark.parametrize(
    "field,value",
    [
        ("underlying", "SPY"),
        ("market_time", T - 3000),
        ("score", 59),
        ("stop", 9999),
        ("target", 20),
        ("regime", "other"),
        ("risk_budget", 20),
        ("action", "ENTER_PUT"),
        ("quantity", 3),
        ("maximum_entry_price", 0.1),
    ],
)
def test_protection(field, value):
    e, s = setup()
    s[field] = value
    send(e, s)
    assert not e.active(A)


@pytest.mark.parametrize(
    "scenario",
    [
        "missing",
        "wide",
        "lost",
        "expired",
        "halt",
        "size",
        "slip",
        "illiquid",
        "future",
        "paused",
        "disabled",
        "buying",
        "stale",
        "daily",
        "debit",
        "eligibility",
    ],
)
def test_denied(scenario):
    e, s = setup()
    a = e.d["accounts"][A]
    q = e.book[C]
    if scenario == "missing":
        e.book.pop(C)
    if scenario == "wide":
        q["bid"] = 0.1
    if scenario == "lost":
        e.d["connected"] = False
    if scenario == "expired":
        e.t += 6000
    if scenario == "halt":
        e.stop()
    if scenario == "size":
        s["quantity"] = 3
    if scenario == "slip":
        q.update(bid=11, ask=11.05)
    if scenario == "illiquid":
        q["ask_size"] = 0
    if scenario == "future":
        q["at"] += 200
    if scenario == "paused":
        e.d["paused"].append(s["strategy"])
    if scenario == "disabled":
        e.mode("OFF")
    if scenario == "buying":
        a["cash"] = 1
    if scenario == "stale":
        q["at"] -= 3000
    if scenario == "daily":
        a["limits"] = {"daily": 1000}
        a["cash"] -= (
            999  # Daily P&L is recomputed from actual NLV before accepting an order.
        )
    if scenario == "debit":
        a["limits"] = {"debit": 200}
    if scenario == "eligibility":
        q["eligible"] = False
    send(e, s)
    assert not e.active(A) and e.events[-1]["event"] in ("EXPIRED", "REJECTED")


@pytest.mark.parametrize(
    "field,v",
    [
        ("seq", 0),
        ("seq", 2),
        ("execution_mode", "EXTERNAL"),
        ("environment", "LIVE"),
        ("action", "BUY"),
        ("destination", "DXtrade"),
        ("broker", "Webull"),
        ("quantity", True),
        ("score", float("nan")),
        ("permissions", ["ORDER"]),
        ("schema_version", "2"),
    ],
)
def test_invalid(field, v):
    e, s = setup()
    s[field] = v
    with pytest.raises(Reject):
        send(e, s)
    assert not e.d["orders"]


def test_duplicate():
    e, s = opened()
    with pytest.raises(Reject):
        send(e, s)
    with pytest.raises(Reject):
        e.execute(s["signal_id"], A)
    assert len(positions(e)) == 1


@pytest.mark.parametrize("act", ["GET_READY", "WAIT", "AVOID"])
def test_info(act):
    e, s = setup()
    s["action"] = act
    send(e, s)
    assert not e.d["orders"]


def test_partial_cancel_and_exit():
    e, s = setup("Thin", 2)
    send(e, s)
    e.tick(T + 81)
    assert e.active(A)[0]["status"] == "PARTIAL"
    send(e, ticket(e, C, [A], 2, "FULL_EXIT", "MARKET", position=s["position_id"]))
    e.tick(T + 180)
    assert not positions(e) and not e.active(A)
    assert e.events[-1]["qty"] == 1


def test_partial_exit():
    e, s = setup(qty=2)
    send(e, s)
    e.tick(T + 81)
    send(e, ticket(e, C, [A], 1, "PARTIAL_EXIT", "MARKET", position=s["position_id"]))
    e.tick(T + 190)
    assert positions(e)[s["position_id"]]["qty"] == 1
    e.stop()
    e.tick(T + 300)
    assert not positions(e) and len(e.d["accounts"][A]["results"]) == 1


def test_early_exit():
    e, s = setup()
    send(e, s)
    send(e, ticket(e, C, [A], 1, "FULL_EXIT", "MARKET", position=s["position_id"]))
    e.tick(T + 100)
    assert not positions(e) and not e.active(A)


def test_unknown():
    e, s = setup()
    send(e, s)
    e.active(A)[0]["ack"] += 20000
    e.tick(T + 2050)
    assert e.active(A)[0]["status"] == "UNKNOWN"
    command(e, {"op": "reconcile"})
    assert not e.active(A) and not positions(e) and e.d["mode"] == "Observer"


def test_disconnect_and_outage():
    e, s = opened()
    e.d["connected"] = False
    e.tick(T + 140)
    e.book = {}
    e.tick(T + 250)
    assert positions(e) and e.active(A)[0]["protective"]
    e.tick(T + 350, quotes(T + 350, SER))
    assert not positions(e)
    assert any(x["event"] == "EXIT BLOCKED" for x in e.events)


def test_cancel_modify_stop():
    e, s = setup()
    s.update(order_type="STOP_LIMIT", trigger=99)
    send(e, s)
    e.tick(T + 90)
    o = e.active(A)[0]
    with pytest.raises(Reject):
        e.amend(o, o["limit"] + 1)
    e.amend(o, 0.4)
    assert o["limit"] == 0.4
    e.amend(o, None)
    e.tick(T + 500)
    assert not positions(e)


def test_manual_mode():
    e, s = setup()
    e.mode("Mock Manual")
    e.receive(s)
    s["_manual"] = True
    command(e, dict(op="ack", id=s["signal_id"], received=wall()))
    assert not e.active(A)
    command(e, dict(op="execute", id=s["signal_id"]))
    assert e.active(A)
    with pytest.raises(Reject):
        e.mode("External Automatic")


def test_independent_ten():
    e, s = setup()
    for _ in range(6):
        command(
            e, dict(op="add", size=50000, plan="Advanced Options", stage="Evaluation")
        )
    with pytest.raises(Reject):
        command(
            e, dict(op="add", size=50000, plan="Advanced Options", stage="Evaluation")
        )
    s["accounts"] = list(e.d["accounts"])
    send(e, s)
    e.tick(T + 85)
    assert positions(e) and not e.d["accounts"]["MOCK-003"]["positions"]
    assert len([a for a in e.d["accounts"].values() if a["positions"]]) == 9
    e.stop(A)
    e.tick(T + 180)
    assert not positions(e) and e.d["accounts"]["MOCK-002"]["positions"]


@pytest.mark.parametrize(
    "plan,trail",
    [("Rapid Express", True), ("Rapid Elite", False), ("Custom static", False)],
)
def test_draw(plan, trail):
    a = account(A, plan, 50000)
    a["equity"] += 500
    base = a["floor"]
    ratchet(a)
    assert (a["floor"] > base) == trail
    ratchet(a, True)
    assert (a["floor"] > base) == (plan != "Custom static")
    a["equity"] = a["floor"]
    ratchet(a)
    assert a["status"] == "BREACH"


def test_breach_and_payout():
    a = account(A, "Rapid Express", 10000, "Performance")
    a.update(equity=11000, realized=1000)
    ratchet(a)
    assert a["floor"] == 10275 and a["eligible"]
    assert evaluate([[3500]], "Rapid Express", 25000) == ("pass", 1)
    assert evaluate([[3500]], "Rapid Elite", 25000) == ("pending", 1)
    assert evaluate([[800], [800], [800]], "Rapid Elite", 25000) == ("pass", 3)
    assert bootstrap([[2]], "Rapid Elite", 10000)["status"].startswith("Insufficient")


@pytest.mark.parametrize(
    "key,value",
    [
        ("daily", 1001),
        ("debit", 3001),
        ("score", 59),
        ("contracts", 3),
        ("age", 1e9),
        ("delay", -1),
    ],
)
def test_caps(key, value):
    with pytest.raises(Reject):
        policy({key: value})


def test_exit_premium_gap():
    e, s = opened()
    e.book[C].update(bid=0.10, ask=0.11)
    e.tick(T + 200)
    e.tick(T + 400)
    assert (
        not positions(e)
        and e.events[-1]["reason"] == "30% premium"
        and e.events[-1]["price"] == 0.10
    )


def test_exact_root():
    assert normalize("O:SPXW  261217C07000000") == C
    assert instrument("SPX261218C07000000")[0]["settlement"] == "AM"
    assert instrument(C)[0]["settlement"] == "PM"
    assert instrument("QQQ261218P00620000")[0]["settlement"] == "PHYSICAL"


def test_channel():
    k = os.urandom(32)
    c = Channel(k, "A")

    def frame(i):
        nonce = os.urandom(12)
        return nonce + c.cipher.encrypt(
            nonce,
            json.dumps({"sent": wall(), "op": "hello"}).encode(),
            c.aad("client", i),
        )

    data = frame(1)
    for ch in [Channel(os.urandom(32), "A"), Channel(k, "B")]:
        with pytest.raises(InvalidTag):
            ch.read(data)
    with pytest.raises(InvalidTag):
        c.read(data[:-1] + bytes([data[-1] ^ 1]))
    with pytest.raises(InvalidTag):
        c.read(frame(2))
    assert c.read(data)["op"] == "hello"
    with pytest.raises(InvalidTag):
        c.read(data)


def test_security():
    root = Path(__file__).resolve().parents[1] / "executor-extension"
    m = json.loads((root / "manifest.json").read_text())
    assert (
        "host_permissions" not in m
        and "content_scripts" not in m
        and m["permissions"] == ["sidePanel", "storage", "alarms", "scripting"]
    )
    for p in root.glob("*.js"):
        if p.name in {"inspect.js","studio.js","flow.js","ledger.js"}:
            source = p.read_text()
            for token in (".click(", ".submit(", "dispatchEvent(", "fetch(", "XMLHttpRequest",
                          "WebSocket(", "document.cookie", "localStorage", "sessionStorage", "eval("):
                assert token not in source
            assert source.count("https://") == int(p.name=="inspect.js")
            if p.name=="inspect.js":
                assert '"https://trade.vanquishtrader.com"' in source
                assert "chrome." not in source
            n = 2 if p.name=="studio.js" else 0
            assert source.count("scripting.") == source.count("func:qdInspect,") == n
            continue
        if p.name in {"dxtrade.js","tradovate.js"}:
            source = p.read_text()
            for forbidden in (".click(", ".submit(", "dispatchEvent(", "fetch(", "XMLHttpRequest", "WebSocket(", "document.cookie", "localStorage", "sessionStorage", "chrome.runtime.sendMessage"):
                assert forbidden not in source
            assert source.count("chrome.scripting.executeScript(") == 1
            continue
        assert not any(
            x in p.read_text()
            for x in (
                "https://",
                "webull",
                "vanquish",
                "alertsify",
                "schwab",
                "fetch(",
                "scripting.",
            )
        )


@pytest.mark.parametrize("pg", [False, True])
def test_persist(tmp_path, pg):
    dsn = os.getenv("QUANT_DESK_TEST_PG_DSN", "") if pg else ""
    if pg and not dsn:
        pytest.skip("disposable Postgres required")
    j = Journal(path=tmp_path / "lab", dsn=dsn, initialize=False)
    e, s = opened()
    log = Log(j, "test")
    log.read()
    log.commit(e.d, e.events)
    second = Log(j, "test")
    r = MockDX(second.read())
    assert positions(r)
    assert second.tail() == e.events
    log.commit(e.d, [])
    with pytest.raises(RuntimeError):
        second.commit(r.d, [])


def test_report(tmp_path):
    from backtest_lab.store import migrate, save
    from streamlit.testing.v1 import AppTest

    j = Journal(path=tmp_path / "e.sqlite", dsn="", initialize=False)
    migrate(j)
    e, s = opened()
    log = Log(j, "sandbox")
    log.commit(e.d, e.events)
    row = dict(day="2026-12-17", strategy="x", pnl=10, qty=1, exit="10")
    save(j, "execution_v1", row["day"], "ALL", dict(trades=[row], **study([row])))
    a = AppTest.from_string(
        f"""from execution_lab.view import render
from research_journal import Journal
render(Journal(path={str(j.path)!r},dsn="",initialize=False),local=True)""",
        default_timeout=20,
    ).run()
    assert not a.exception
    for section in a.radio[0].options:
        a.radio[0].set_value(section).run()
        assert not a.exception
    assert diagnostic(e.events)["counts"]["FILLED"] == 1


def test_tape():
    rows = list(tape({}, [{"contract": C}], [], 60000))
    assert len(rows) == 312 and all(
        x["status"] == "Unsupported resolution" for x in rows
    )


def test_late_ack_recovery():
    e, s = setup()
    send(e, s)
    e.active(A)[0]["ack"] += 8000
    e.tick(T + 2300)
    assert e.active(A)[0]["status"] == "UNKNOWN"
    e.tick(T + 3500)
    assert e.d["accounts"][A]["status"] == "HALTED" and not e.active(A)
    assert any(x["event"] == "RECONCILED" for x in e.events)


def test_stale_pending_and_market_exit_slip():
    e, s = opened()
    send(e, ticket(e, C, [A], 1, "FULL_EXIT", "MARKET", position=s["position_id"]))
    e.book[C]["bid"] -= 0.25
    e.tick(T + 230)
    assert positions(e) and e.events[-1]["reason"] == "exit slippage"
    e.stop()
    e.tick(T + 340)
    assert not positions(e)


def test_paper_signal_mapping():
    e, s = setup()
    from execution_lab.rules import utc

    r = dict(
        id="id",
        session="2026-12-17",
        contract=C,
        symbol="SPX",
        strike=7000,
        multiplier=100,
        expiry="2026-12-17",
        opened=utc(T),
        origin=utc(T - 100),
        entry_quote_at=utc(T),
        entry_bid=4.19,
        entry_ask=4.20,
        entry_bid_size=10,
        entry_ask_size=10,
        spot=7000,
        qty=1,
        deadline=utc(T + 900000),
        plan={"score": 90, "stop": 6998, "tp1": 7005, "regime": "Trend"},
    )
    e.book.clear()
    sid = next(project(e, r, [A]))
    assert not list(project(e, r, [A]))
    e.execute(sid, A)
    e.tick(T + 120)
    assert positions(e)["id"]["entry"] == 4.2
    r["fills"] = [
        dict(
            at=utc(T + 120),
            quote_at=utc(T + 120),
            bid=4.40,
            ask=4.5,
            bid_size=1,
            qty=1,
            reason="VWAP",
        )
    ]
    sid = next(project(e, r, ["MOCK-003"]))
    assert e.d["seen"][sid]["accounts"] == [A]
    e.execute(sid, A)
    e.tick(T + 250)
    assert not positions(e) and e.events[-1]["reason"] == "VWAP"


def test_discord_mock_only(monkeypatch):
    from execution_lab.store import notify
    import discord_monitor

    out = []
    monkeypatch.setenv("QD_MOCK_DISCORD", "test")
    monkeypatch.setattr(discord_monitor, "webhook_url", lambda url: None)
    monkeypatch.setattr(
        discord_monitor, "post_message", lambda url, msg: out.append(msg)
    )
    e, s = opened()
    notify(e.events)
    assert len(out) == 1 and out[0].startswith("MOCK EXECUTION") and "FILLED" in out[0]


def test_stress_bulk():
    e, s = setup()
    for _ in range(1000):
        q = ticket(e, C, [A])
        send(e, q)
    e.tick(T + 100)
    assert len(positions(e)) <= 2
    assert sum(x["event"] == "REJECTED" for x in e.events) >= 998


def test_eod():
    e, s = opened()
    end = hours("2026-12-17")[1]
    e.tick(end - 900, quotes(end - 900, SER))
    e.tick(end - 780)
    assert not positions(e)
    assert e.events[-1]["reason"] == "session end"


def test_paper_protection_without_legacy_caps():
    e, s = setup()
    a = e.d["accounts"][A] = account(A, "Paper", 50000)
    a["cash"] -= 1300
    e.tick(T)
    assert a["status"] == "ACTIVE"
    e.book[C].update(bid=35.0, ask=35.10)
    s = ticket(e, C, [A], 1)
    send(e, s)
    e.tick(T + 110)
    assert positions(e)
    e.book[C].update(bid=24.0, ask=24.1)
    e.tick(T + 200)
    e.tick(T + 400)
    assert not positions(e)
    assert a["status"] == "ACTIVE"


def test_persisted_policy_migration_keeps_stricter_controls():
    e, s = setup()
    e.d.pop("paper_limits_version")
    e.d["policy"].update(daily=1000, debit=3000)
    e.d["accounts"][A]["limits"] = {"daily": 300}
    m = MockDX(e.d)
    assert m.d["policy"]["daily"] is None and m.d["policy"]["debit"] is None
    assert m.limits(s, m.d["accounts"][A])["daily"] == 300
