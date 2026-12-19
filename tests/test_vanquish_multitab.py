"""Reproduce the 13 offline 2.3.1 widget cases through the shipped readers."""
import pytest

from test_dxtrade_observer import SOURCE
from test_qd_inspect import call, launch
from test_vanquish_split import page
from test_vanquish_widget import CALL, PUT, CONTRACT, widget


def _header(contents):
    return f'<div class="widgetNew__header">{contents}</div>'


def _search(root):
    return (f'<div class="multiasset-suggest__container">'
            f'<input type="text" placeholder="Add Symbol..." value="{root}"></div>')


def multitab(case):
    # Reuse the sanitized three panes and Underlying row. Replace only the toolbar.
    body = widget()
    start = body.index('<div class="widgetNew__header">')
    end = body.index('<div class="optionChainNew__upperTable">')
    roots = ["SPY"] if case == "single" else ["SPY", "SPX", "QQQ"]
    tabs = []
    for root in roots:
        active = (root == "SPY" and case != "missing-active") or (
            root == "QQQ" and case == "second-active")
        selected = root == ("QQQ" if case == "aria-conflict" else "SPY")
        classes = "widget-tab__container" + (" widget-tab__container_active" if active else "")
        label = "QQQ" if active and case == "label-conflict" else root
        decorated = active and case == "ticker-in-title"
        title = f"Option Chain • {root}" if decorated else "Option Chain"
        sibling = "" if decorated else f"<span>{root}</span>"
        tabs.append(f'<div><div role="tab" class="{classes}" aria-label="Option Chain {label}" '
                    f'aria-selected="{str(selected).lower()}"><span>{title}</span></div>{sibling}</div>')
    labels = '<div role="tablist" style="display:flex;gap:15px">' + "".join(tabs) + "</div>"
    field = _search("QQQ" if case == "field-conflict" else "SPY")
    if case == "hidden-mirror":
        field += '<div hidden>' + _search("QQQ") + '</div>'
    elif case == "offscreen-field":
        field += '<div style="position:absolute;left:-2000px">' + _search("QQQ") + '</div>'
    elif case == "obstructed":
        field = ('<div style="display:inline-block;position:relative">' + field +
                 '<div style="position:absolute;left:47%;top:0;width:7%;height:100%;opacity:0"></div></div>')
    if case == "sibling-headers":
        labels = _header(labels)
    html = body[:start] + _header(labels + _header(field)) + body[end:]
    if case == "duplicate-underlying":
        html = html.replace('>SPY</span></td>', '>SPY</span><span class="aggregationBlock__symbol">SPY</span></td>', 1)
        assert html.count('class="aggregationBlock__symbol"') == 2
    return html


@pytest.mark.parametrize("case,accepted", [
    ("single", True),
    ("separate-labels", True),
    ("hidden-mirror", True),
    ("ticker-in-title", True),
    ("sibling-headers", True),
    ("second-active", False),
    ("offscreen-field", False),
    ("duplicate-underlying", False),
    ("obstructed", False),
    ("field-conflict", False),
    ("missing-active", False),
    ("aria-conflict", False),
    ("label-conflict", False),
])
def test_multitab_reader_and_inspector(page, case, accepted):
    launch(page, multitab(case))
    # Test release behavior directly. There is no fixture veto or alternate reader.
    page.evaluate("() => {" + SOURCE + """
        window.readContract = readDxtradeContract;
        window.fieldValues = () => JSON.stringify([...document.querySelectorAll('input')].map(x => x.value));
        window.initialValues = fieldValues();
        const monitor = new MutationObserver(() => touches.push('mutation'));
        monitor.observe(document.body, {childList:true, subtree:true, attributes:true, characterData:true});
    }""")
    discovery, c, p = [page.evaluate("code => readContract(code)", code) for code in (None, CALL, PUT)]
    index = call(page, "index", variables=CONTRACT)
    locators = [call(page, "locate", variables=dict(CONTRACT, option_type=right), scroll=False)
                for right in ("CALL", "PUT")]
    assert page.evaluate("original===document.body.innerHTML && initialValues===fieldValues() && !touches.length && "
                         "!scrollX && !scrollY && !document.querySelector('.viewport').scrollTop")
    if accepted:
        assert {CALL, PUT} <= set(discovery.get("codes", [])), discovery.get("notes")
        assert all(code.startswith("SPY") for code in discovery["codes"])
        for quote, code, bid, ask in [(c, CALL, 5.27, 5.49), (p, PUT, 0.01, 0.02)]:
            assert quote["status"] == "observed" and quote["code"] == code
            assert (quote["bid"], quote["ask"]) == (bid, ask)
            assert quote["quoteTimeVerified"] is False
        assert index["ok"] and index["value"] == "SPY"
        assert all(result["ok"] and result["verified"] for result in locators)
    else:
        assert not discovery.get("codes") and not discovery.get("count")
        assert all(q["status"] != "observed" and "bid" not in q and "ask" not in q for q in (c, p))
        assert not index["ok"] and all(not result["ok"] for result in locators)


def test_multitab_preserves_widget_logic_across_injections():
    from test_qd_inspect import SOURCE as inspector
    def helper(src):
        return src.split("  function widgetEvidence(chain) {",1)[1].split("\n  }\n",1)[0]
    assert helper(SOURCE)==helper(inspector.read_text())


@pytest.mark.parametrize("case,reason", [
    ("second-active","activeTabCount"), ("field-conflict","symbol"),
    ("duplicate-underlying","underlyingSymbolCount"), ("obstructed","symbolFieldCenter"),
    ("missing-active","activeTabCount"), ("aria-conflict","selectedTab"),
    ("label-conflict","tabLabel"), ("offscreen-field","symbolFieldCount"),
])
def test_multitab_block_also_blocks_watchlist(page,case,reason):
    import json
    from test_dxtrade_observer import row, table
    from test_vanquish_classes import read
    html=multitab(case)+table(row(CALL))
    d=read(page,html,y=0)
    assert d["status"]=="unsupported_layout" and d["codes"]==[]
    assert d["fixture"]["groups"][0]["widget"]["reason"]==reason
    assert d["fixture"]["quotes"]==[]
    assert "SPY" not in json.dumps(d["fixture"]) and "QQQ" not in json.dumps(d["fixture"])
    assert read(page,html,CALL,0)["status"]!="observed"
    assert read(page,table(row(CALL))+'<div class="viewport"></div>',CALL,0)["status"]=="observed"


@pytest.mark.parametrize("mutate,reason", [
    (('aria-selected="true"', 'aria-selected="true" aria-controls="unknown"'), "controls"),
    (('aria-selected="true"', 'aria-selected="true" aria-labelledby="private-label"'), "labelRef"),
    (('aria-selected="true"', 'aria-selected="true" title="Option Chain SPXW"'), "tabLabel"),
    (('aria-selected="false"', 'aria-selected="true"'), "selectedTab"),
    (('<span>SPY</span>', '<div>QQQ</div>'), "tabTicker"),
    (('>Option Chain</span>', '>Option Chain · SPXW</span>'), "tabText"),
    (('aria-selected="true"', 'aria-selected="true" aria-disabled="true"'), "disabledTab"),
])
def test_multitab_ambiguous_identity_never_resolves(page, mutate, reason):
    from test_vanquish_classes import read
    before=multitab("separate-labels")
    html=before.replace(*mutate,1)
    assert html!=before
    result=read(page,html,y=0)
    assert result["status"]=="unsupported_layout"
    assert result["fixture"]["groups"][0]["widget"]["reason"]==reason
    launch(page,html)
    assert not call(page,"index",variables=CONTRACT)["ok"]
    assert not call(page,"locate",variables=CONTRACT,scroll=True)["ok"]
    assert page.evaluate('original===document.body.innerHTML && !touches.length')


def test_multitab_aria_controls_must_own_chain(page):
    from test_vanquish_classes import read
    html=multitab("sibling-headers").replace('aria-selected="true"',
        'id="active-choice" aria-selected="true" aria-controls="current-panel"')
    html=html.replace('class="optionChainNew__wrapper"',
        'class="optionChainNew__wrapper" role="tabpanel" id="current-panel" aria-labelledby="active-choice"')
    assert read(page,html,CALL,0)["status"]=="observed"
    for bad in (html+'<div id="current-panel"></div>',html.replace('aria-labelledby="active-choice"','aria-labelledby="unknown"'),
                html.replace('aria-controls="current-panel"','aria-controls="other"')+'<div id="other"></div>'):
        assert read(page,bad,CALL,0)["status"]!="observed"


def test_multitab_active_state_changes_mid_read(page):
    from test_vanquish_classes import read
    change="""setTimeout(()=>document.querySelector('[role=tab]').setAttribute('aria-selected','false'), 30);"""
    assert read(page,multitab("single"),CALL,0,change)["status"]=="ambiguous"


def test_multitab_no_cross_widget_fallback(page):
    from test_vanquish_classes import read
    first=multitab("single")
    other=multitab("single").replace('class="viewport"', 'class="other-viewport"')
    assert read(page,first+other,CALL,0)["status"]!="observed"
    html=first+"<div hidden>"+other+"</div>"
    assert read(page,html,CALL,0)["status"]=="observed"
    launch(page,html)
    assert call(page,"locate",variables=CONTRACT)["ok"]


def test_multitab_inspect_caption_without_recording_ticker(page):
    import json
    from test_qd_inspect import pick
    launch(page,multitab("ticker-in-title"))
    descriptor=pick(page,'.widget-tab__container_active')
    assert descriptor["name"]=="Option Chain" and descriptor["behavior"]=="observe"
    assert "SPY" not in json.dumps(descriptor)
    assert call(page,"resolve",element=descriptor,variables=CONTRACT)["value"]=="SPY"
    assert page.evaluate("original===document.body.innerHTML && !touches.length")


def test_multitab_adaptive_inspector_observes_only(page):
    import json
    from test_vanquish_adaptive import adaptive, SEARCH
    from test_qd_inspect import pick
    launch(page,adaptive())
    for selector,field in [(".widget-tab__container_active","chain"),(SEARCH,"symbol")]:
        d=pick(page,selector)
        assert d["field"]==field and d["behavior"]=="observe"
        assert "SPY" not in json.dumps(d)
        assert call(page,"resolve",element=d,variables=CONTRACT)["value"]=="SPY"
        assert not call(page,"resolve",element=d,variables={**CONTRACT,"symbol":"QQQ"})["ok"]
    assert page.evaluate("original===document.body.innerHTML && !touches.length")


def test_multitab_adaptive_marker_change_between_reads(page):
    from test_vanquish_adaptive import adaptive, ACTIVE
    from test_vanquish_classes import read
    js=f"""setTimeout(()=>document.querySelector('.{ACTIVE}').classList.remove('{ACTIVE}'),30);"""
    assert read(page,adaptive(),CALL,0,js)["status"]=="ambiguous"


def test_multitab_adaptive_index_still_requires_series(page):
    from test_vanquish_adaptive import adaptive
    from test_vanquish_classes import read
    html=adaptive(root="SPX")
    assert not read(page,html,y=0)["count"]
    for root,other in [("SPX","SPXW"),("SPXW","SPX")]:
        series=html.replace("<li ",f'<li data-option-root="{root}" ')
        r=read(page,series,CALL.replace("SPY",root),0)
        assert r["status"]=="observed" and r["code"]==CALL.replace("SPY",root)
        assert read(page,series,CALL.replace("SPY",other),0)["status"]!="observed"
        launch(page,series)
        assert call(page,"locate",variables={**CONTRACT,"symbol":root})["ok"]
        assert not call(page,"locate",variables={**CONTRACT,"symbol":other})["ok"]


@pytest.mark.parametrize("change", ["disabled", "empty", "missing-ticker"])
def test_multitab_adaptive_inner_must_attest_ticker(page,change):
    from test_vanquish_adaptive import adaptive, ACTIVE
    from test_vanquish_classes import read
    html=adaptive()
    caption="<span>Option Chain SPY</span>"
    if change=="disabled":
        html=html.replace(ACTIVE+'"', ACTIVE+'" aria-disabled="true"',1)
    elif change=="empty":
        html=html.replace(ACTIVE+'">'+caption+'</div>',
                          ACTIVE+'" style="width:24px;height:14px"></div>'+caption,1)
    else:
        html=html.replace(caption+'</div>', '<span>Option Chain</span></div><span>SPY</span>',1)
    assert html!=adaptive()
    result=read(page,html,y=0)
    assert result["status"]=="unsupported_layout" and not result["codes"]
    launch(page,html)
    assert not call(page,"index",variables=CONTRACT)["ok"]
    assert not call(page,"locate",variables=CONTRACT,scroll=True)["ok"]
    assert page.evaluate("original===document.body.innerHTML && !touches.length")
