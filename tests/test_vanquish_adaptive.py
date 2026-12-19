"""Offline reconstruction of the reported two active classes and 18-row panes."""
import re

import pytest

from test_dxtrade_observer import SOURCE
from test_qd_inspect import call, launch
from test_vanquish_split import page
from test_vanquish_widget import CALL, CONTRACT, PUT, widget


KIT = "___third-party-legacy-react-kit-components-tabs-theme-"
INNER = "tab-component__tab" + KIT
ACTIVE = "tab-component__tab_active" + KIT
SEARCH = ".adaptive-toolbar__widget-header .multiasset-suggest__container input"


def _toolbar(value):
    return ('<div class="adaptive-toolbar__widget-header">'
            '<div class="multiasset-suggest__container">'
            f'<input type="text" placeholder="Add Symbol..." value="{value}">'
            '</div></div>')


def _chain(case, shared, root):
    # The caption and DOM markers come from sanitized observations. The
    # relative positions, 18 retained strikes and prices are fixture data.
    body = widget(root)
    start = body.index('<div class="widgetNew__header">')
    end = body.index('<div class="optionChainNew__upperTable">')
    body = body[:start] + "{toolbar}" + body[end:]
    body = re.sub(r'<tr data-row-id="(\d+)">.*?</tr>',
                  lambda row: row[0] if 714 <= int(row[1]) <= 731 else "", body)
    assert body.count("data-row-id=") == 3 * 18

    tabs = []
    for ticker in ("SPY", "SPX", "QQQ"):
        outer = ticker == root or (case == "two-outer" and ticker == "QQQ")
        inner = ticker == ("QQQ" if case == "split-active" else root)
        inner = (inner and case != "missing-inner") or (case == "two-inner" and ticker == "QQQ")
        caption = "QQQ" if outer and case == "stale-title" else ticker
        outer_class = "widget-tab__container" + (" widget-tab__container_active" if outer else "")
        inner_class = INNER + (" " + ACTIVE if inner else "")
        aria = ' aria-selected="false"' if case == "aria-conflict" and inner else ""
        label = ' aria-label="Option Chain QQQ"' if case == "stale-label" and inner else ""
        tabs.append(f'<div class="{outer_class}"><div class="{inner_class}"{aria}{label}>'
                    f'<span>Option Chain {caption}</span></div></div>')
    bar = '<div style="display:flex;gap:15px">' + "".join(tabs) + '</div>'
    toolbar = _toolbar(root)
    if case == "two-toolbars":
        toolbar += _toolbar(root)
    if case == "hidden-only":
        toolbar = f'<div hidden>{toolbar}</div>'
    top = bar + toolbar
    if shared:
        top = f'<div class="widgetNew__header">{top}</div>'
    return body.replace("{toolbar}", top, 1)


def adaptive(case="plain", *, shared=False, root="SPY"):
    html = _chain(case, shared, root)
    if case == "hidden-chain":
        html += '<div hidden>' + _chain("plain", False, "QQQ") + '</div>'
    # Keep the other visible Add Symbol field in a separate Order Entry widget.
    return (html + '<div class="widgetNew__container"><div>Order Entry</div>'
            '<div class="multiasset-suggest__container"><input type="text" '
            'placeholder="Add Symbol..." value=""></div></div>')


def test_adaptive_fixture_markers(page):
    launch(page, adaptive())
    tabs = page.locator(".widget-tab__container")
    assert tabs.all_inner_texts() == ["Option Chain SPY", "Option Chain SPX", "Option Chain QQQ"]
    assert page.locator("[role=tab],[aria-selected],.widgetNew__header").count() == 0
    assert page.locator(".widget-tab__container_active").count() == page.locator("." + ACTIVE).count() == 1
    selected = page.locator(".widget-tab__container_active ." + ACTIVE + " span")
    assert selected.inner_text() == "Option Chain SPY"
    assert page.locator(SEARCH).input_value() == "SPY"
    assert page.locator('input[placeholder="Add Symbol..."]:visible').evaluate_all(
        "fields=>fields.map(f=>f.value)") == ["SPY", ""]
    assert page.locator(".optionChainNew__gridsContainer table").evaluate_all(
        "tables=>tables.map(t=>t.rows.length)") == [18, 18, 18]


def test_adaptive_last_tab_is_selected(page):
    launch(page, adaptive(root="QQQ"))
    result = page.evaluate("async () => {" + SOURCE + "\nreturn readDxtradeContract(null);}")
    assert CALL.replace("SPY", "QQQ") in result["codes"]
    assert all(code.startswith("QQQ") for code in result["codes"])
    assert call(page, "index", variables=dict(CONTRACT, symbol="QQQ"))["ok"]
    assert not call(page, "index", variables=CONTRACT)["ok"]
    assert page.evaluate("original===document.body.innerHTML && !touches.length")


@pytest.mark.parametrize("case,shared,allow", [
    ("plain", False, True),
    ("plain", True, True),
    ("hidden-chain", False, True),
    ("split-active", True, False),
    ("two-outer", True, False),
    ("two-inner", True, False),
    ("missing-inner", True, False),
    ("stale-title", True, False),
    ("stale-label", True, False),
    ("aria-conflict", True, False),
    ("two-toolbars", True, False),
    ("hidden-only", False, False),
])
def test_adaptive_chain(page, case, shared, allow):
    launch(page, adaptive(case, shared=shared))
    page.evaluate("() => {" + SOURCE + """
        window.readContract = readDxtradeContract;
        window.values = () => JSON.stringify([...document.querySelectorAll('input')].map(e=>e.value));
        window.initialValues = values();
        new MutationObserver(()=>touches.push("mutation")).observe(document.body,
            {childList:true, subtree:true, attributes:true, characterData:true});
    }""")
    discovery, c, p = [page.evaluate("code=>readContract(code)", code) for code in (None, CALL, PUT)]
    index = call(page, "index", variables=CONTRACT)
    locators = [call(page, "locate", variables=dict(CONTRACT, option_type=right), scroll=False)
                for right in ("CALL", "PUT")]
    assert page.evaluate("original===document.body.innerHTML && values()===initialValues && !touches.length")
    if allow:
        assert {CALL, PUT} <= set(discovery.get("codes", [])), discovery.get("notes")
        assert all(code.startswith("SPY") for code in discovery["codes"])
        for quote, code, bid, ask in [(c, CALL, 5.27, 5.49), (p, PUT, 0.01, 0.02)]:
            assert quote["code"] == code and (quote["bid"], quote["ask"]) == (bid, ask)
            assert quote["quoteTimeVerified"] is False
        assert index["ok"] and index["value"] == "SPY"
        assert all(r["ok"] and r["verified"] for r in locators)
    else:
        assert not discovery.get("codes") and not discovery.get("count")
        assert all(q["status"] != "observed" and "bid" not in q and "ask" not in q for q in (c, p))
        assert not index["ok"] and all(not result["ok"] for result in locators)
