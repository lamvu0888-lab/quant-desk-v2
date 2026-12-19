"""Intercepted Studio panel, no installed browser or external service.

The suffix test_executor_studio tells the shared rig to load Studio's panel controller.
Only the panel receives clicks. Page mutations below simulate a feed or widget change.
"""

import pytest
from playwright.sync_api import expect

from test_executor_studio import mode, view
from test_strike_controls import chain
from test_vanquish_demo import browser, rig, start
from test_vanquish_widget import CALL, PUT


def open_chain(rig, root="SPY", right="CALL"):
    exact = (CALL if right == "CALL" else PUT).replace("SPY", root)
    panel, site = start(rig, chain(root), code=exact)
    assert panel.evaluate("useStudio")
    assert panel.locator("#qd-test-ask, #qd-test-bid").count() == 2
    mode(panel, "demo")
    view(panel, "demo")
    panel.select_option("#qd-env", "vanquish")
    panel.locator("#qd-sample").click()
    expect(panel.locator("#qd-right")).to_have_value(right)
    expect(panel.locator("#qd-symbol")).to_have_value(root)
    expect(panel.locator("#qd-expiry")).to_have_value("2026-12-18")
    expect(panel.locator("#qd-strike")).to_have_value("722")
    panel.locator("#qd-qty").fill("2")
    panel.locator("#qd-limit").fill("1.23")
    return panel, site, exact


def snapshot(site):
    return site.evaluate("""() => [document.body.innerHTML,
        [...document.querySelectorAll('input,select')].map(n=>[n.value,n.checked])]""")


def untouched(panel, site, original):
    assert snapshot(site) == original
    assert site.evaluate("touches.length===0")
    assert panel.evaluate("sent.length===0 && ops.every(x=>x[0]==='readDxtradeContract')")
    assert panel.locator("#pv-prefill").is_disabled()
    expect(panel.locator("#qd-limit")).to_have_value("1.23")


@pytest.mark.parametrize("root", ["SPY", "QQQ", "SPX", "SPXW"])
@pytest.mark.parametrize("right", ["CALL", "PUT"])
def test_panel_ask_buy_bid_sell_uses_exact_fresh_display(rig, root, right):
    p, s, exact = open_chain(rig, root, right)
    # Reprice only the synthetic fixture row AFTER selection. The earlier snapshot
    # and the opposite option at the same strike must never supply the demo price.
    for action, side, bid, ask in [("ask", "BUY TO OPEN", "3.10", "3.17"),
                                   ("bid", "SELL TO CLOSE", "4.26", "4.35")]:
        s.evaluate("""([pane,bid,ask])=>{
            const row=document.querySelector('.optionChainNew__grid_'+pane+' tr[data-row-id="722"]');
            const values=row.querySelectorAll("button.button-value");
            if (values.length!==2) throw Error("Expected distinct synthetic bid and ask");
            values[0].textContent=bid; values[1].textContent=ask;
        }""", ["calls" if right == "CALL" else "puts", bid, ask])
        before = snapshot(s)
        reads = p.evaluate("ops.length")
        p.locator("#qd-test-"+action).click()
        result = p.locator("#qd-demo-result")
        expect(result).to_contain_text(exact)
        expect(result).to_contain_text(side)
        expect(result).to_contain_text("1.23")
        expect(result).to_contain_text("DEMO")
        preview = p.locator("#qd-price-preview")
        expect(preview).to_be_visible()
        expect(preview).to_contain_text(action.title(), ignore_case=True)
        expect(preview).to_contain_text(ask if action == "ask" else bid)
        assert p.evaluate("([n,id])=>ops.slice(n).some(x=>x[1]===id && x[3])", [reads, exact])
        untouched(p, s, before)


@pytest.mark.parametrize("change", [
    "document.querySelector('.multiasset-suggest__container input').value='QQQ'",
    "document.querySelector('.optionChainNew__grid_calls button.button-value').textContent='6.81'",
    "document.querySelector('.optionChainNew__grid_calls button.button-value').textContent='—'",
], ids=["widget-mismatch", "crossed-bid", "missing-bid"])
def test_failed_recheck_cannot_reuse_prior_preview(rig, change):
    p, s, _ = open_chain(rig)
    p.locator("#qd-test-ask").click()
    expect(p.locator("#qd-price-preview")).to_contain_text("5.49")
    s.evaluate(change)
    before = snapshot(s)
    p.locator("#qd-test-bid").click()
    expect(p.locator("#qd-demo-result")).to_contain_text("Stopped", ignore_case=True)
    expect(p.locator("#qd-price-preview")).to_be_hidden()
    untouched(p, s, before)


def test_price_buttons_observer_and_emergency_lock(rig):
    p, s, _ = open_chain(rig)
    before = snapshot(s)
    reads = p.evaluate("ops.length")
    mode(p, "observer")
    for action in ("ask", "bid"):
        expect(p.locator("#qd-test-"+action)).to_be_disabled()
    mode(p, "demo")
    for action in ("ask", "bid"):
        expect(p.locator("#qd-test-"+action)).to_be_enabled()
    p.locator("#qd-lock").click()
    for action in ("ask", "bid"):
        expect(p.locator("#qd-test-"+action)).to_be_disabled()
    assert p.evaluate("ops.length") == reads
    untouched(p, s, before)


@pytest.mark.parametrize("right", ["CALL", "PUT"])
def test_tap_mirrored_price_rechecks_exact_contract(rig, right):
    p, s, code = open_chain(rig, right=right)
    p.locator("#qd-reveal").check()
    p.locator("#qd-test-ask").click()
    card = p.locator("#qd-price-preview")
    expect(card).to_contain_text("Price button visible")
    expect(card.locator('.qd-price-focus b')).to_have_text("Ask " + ("$5.49" if right=="CALL" else "$0.02"))
    before = snapshot(s)
    card.locator('[data-price-side="bid"]').click()
    expect(card.locator(".qd-price-focus b")).to_have_text("Bid " + ("$5.27" if right=="CALL" else "$0.01"))
    expect(p.locator("#qd-demo-result")).to_contain_text("SELL TO CLOSE")
    expect(p.locator("#qd-demo-result")).to_contain_text(code)
    untouched(p,s,before)
    s.evaluate("""pane=>document.querySelectorAll('.optionChainNew__grid_'+pane+
        ' button.button-value')[1].textContent='5.72'""", "calls" if right=="CALL" else "puts")
    before = snapshot(s)
    card.locator('[data-price-side="ask"]').click()
    expect(card.locator(".qd-price-focus b")).to_have_text("Ask $5.72")
    expect(card).to_contain_text("Ask changed from")
    expect(card).to_contain_text("Ask above limit")
    expect(p.locator("#qd-demo-result")).to_contain_text(code)
    untouched(p,s,before)
    p.locator("#qd-limit").fill("1.24")
    expect(card).to_have_count(0)


def test_no_quote_reuse_after_lock_or_replaced_row(rig):
    p,s,_=open_chain(rig)
    p.locator("#qd-test-bid").click()
    card=p.locator("#qd-price-preview")
    expect(card).to_be_visible()
    s.evaluate("document.querySelector('.optionChainNew__grid_puts tr[data-row-id=\"722\"]').remove()")
    before=snapshot(s)
    card.locator('[data-price-side="ask"]').click()
    expect(p.locator("#qd-demo-result")).to_contain_text("Stopped")
    expect(card).to_have_count(0)
    untouched(p,s,before)


@pytest.mark.parametrize("change,label", [
    ("b.disabled=true", "Price button disabled"),
    ("b.dataset.optionType='PUT'", "Price control ambiguous"),
    ("b.dataset.root='QQQ'", "Price control ambiguous"),
    ("b.classList.remove('button-value')", "Price control unverified"),
    ("b.setAttribute('form','unverified')", "Price control unverified"),
])
def test_control_evidence_is_independent_of_displayed_price(rig, change, label):
    p,s,_=open_chain(rig)
    s.evaluate("()=>{const b=document.querySelectorAll('.optionChainNew__grid_calls button.button-value')[1];"+change+"}")
    before=snapshot(s)
    p.locator("#qd-test-ask").click()
    expect(p.locator("#qd-price-preview")).to_contain_text(label)
    expect(p.locator("#qd-price-preview")).to_contain_text("No website click")
    untouched(p,s,before)


def test_local_only_buttons_and_layout(rig):
    p,s=start(rig,chain(),code=CALL)
    mode(p,"demo")
    view(p,"demo")
    reads=p.evaluate("ops.length")
    p.select_option("#qd-right","PUT")
    for side,action in [("ask","BUY TO OPEN"),("bid","SELL TO CLOSE")]:
        p.locator("#qd-test-"+side).click()
        expect(p.locator("#qd-demo-result")).to_contain_text(action)
        expect(p.locator("#qd-price-preview")).to_contain_text("Synthetic quote")
        expect(p.locator("#qd-price-preview")).to_contain_text("PUT")
        assert p.locator('[data-price-side]').count()==0
    for width in (320,355,420):
        p.set_viewport_size({"width":width,"height":860})
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert p.evaluate("ops.length")==reads
    assert p.evaluate("sent.length===0")
    p.locator("#qd-symbol").fill("MES")
    expect(p.locator("#qd-test-bid")).to_be_disabled()
    expect(p.locator("#qd-price-preview")).to_have_count(0)


def test_retest_after_replay_pins_terms_in_result(rig):
    p,s,code=open_chain(rig, right="PUT")
    before=snapshot(s)
    p.locator("#qd-test-ask").click()
    preview=p.locator("#qd-price-preview")
    expect(preview).to_contain_text("Ask $0.02")
    p.locator("#qd-qty").fill("1")
    p.locator("#qd-limit").fill("3.00")
    p.select_option("#qd-right","CALL")
    p.locator('[data-demo="last"]').click()
    expect(preview).to_contain_text("Ask $0.02")
    preview.locator('[data-price-side="bid"]').click()
    result=p.locator("#qd-demo-result")
    expect(result).to_contain_text("SELL TO CLOSE 2 × "+code+" · LIMIT $1.23")
    expect(preview).to_contain_text("Bid $0.01")
    expect(p.locator("#qd-limit")).to_have_value("3.00")
    expect(p.locator("#qd-qty")).to_have_value("1")
    expect(p.locator("#qd-right")).to_have_value("CALL")
    assert snapshot(s)==before and s.evaluate("!touches.length") and p.evaluate("!sent.length")
