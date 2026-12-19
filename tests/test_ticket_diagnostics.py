"""Reconstructed from the 14:30 ET read-only report. No live markup or account data."""
import json
import pytest
from test_vanquish_split import page
from test_vanquish_classes import fixture, read, CALL, PUT
from test_order_preview import setup, send, signal, done, table, row

HEADS = ["Spread", "Symbol", "Account", "Side", "Quantity", "Order Type",
         "Limit Price", "Stop Price", "Duration"]
SUMMARY = "<span>Buy To Open 1 SPY DEC 18, 26 726 CALL @ 1.25 Limit</span>"

def panel(symbol="", disabled=True, detail="", extra="", heading=True):
    def radios(name):
        return (f'<div>Analyze<input name="{name}" type="radio">'
                f'<input name="{name}" type="radio" checked></div>')
    heads = "".join(f"<th>{h}</th>" for h in HEADS)
    cells = f'<td></td><td><input type="text" value="{symbol}"></td><td>{detail}</td>'+"<td></td>"*6
    # In a real extension the side panel cannot overlap the website.
    return ('<style>aside{left:820px!important;top:0!important}</style>'
            '<div>One-Click Trading<div></div><button aria-label="Info">i</button></div>'
            + radios("chain") + '<section id="entry">' + ('Hide Order Entry' if heading else '')
            + radios("ticket") + extra +
            f'<table><tr>{heads}</tr><tr>{cells}</tr></table>'
            f'<button {"disabled" if disabled else ""}><span>Confirm and Send</span></button></section>')

@pytest.mark.parametrize("right",["C","P"])
def test_empty_in_check_and_preview(page,right):
    s=signal(right=right)
    setup(page,table(row(s["instrument_id"]))+panel())
    assert "appears empty" in page.locator("#dx-result").inner_text()
    send(page,s)
    done(page)
    for field in ("pv-comparison","pv-why"):
        msg=page.locator("#"+field).inner_text()
        assert "appears empty" in msg and "Existing ticket" not in msg
    assert "One-click state unknown" in page.locator("#pv-why").inner_text()
    assert page.locator("#pv-prefill").is_disabled()
    assert page.locator('#entry input[type=text]').input_value()==""
    assert page.locator('#site input[type=radio]').evaluate_all('rs=>rs.map(n=>[n.checked,n.value])')==[[False,'on'],[True,'on']]*2
    assert page.locator('#entry button').is_disabled()

@pytest.mark.parametrize("html,state",[
    (panel(),"empty"),(panel(heading=False),"empty"),
    (panel("SPY"),"occupied"),(panel("QQQ",disabled=False),"occupied"),
    (panel("SPY",extra=SUMMARY),"occupied"),
    (panel(disabled=False),"unknown"),(panel(detail="REDACTED"),"unknown"),
    (panel(detail='<input value="SECRET">'),"unknown"),
    (panel(" "),"unknown"),(panel(extra="<span>PLANNED</span>"),"unknown"),
    (panel().replace('type="text"','type="text" aria-expanded="true"'),"unknown"),
    (panel().replace('id="entry"','id="entry" aria-busy="true"'),"unknown"),
    (panel(extra=SUMMARY),"unknown"),(panel()+panel(),"unknown"),
    (panel().replace('>Quantity<','>Unknown<'),"unknown"),
    (panel().replace('type="text"','type="text" hidden'),"unknown"),
    (panel().replace('type="text"','type="text" readonly'),"unknown"),
    (panel().replace('<table>','<table aria-busy="true">'),"unknown"),
    (panel().replace('<td></td>','<td colspan="2"></td>',1),"unknown"),
    (panel().replace('</table>','<tr><td>Leg</td></tr></table>'),"unknown"),
    ('<section>Hide Order Entry<button disabled>Confirm and Send</button></section>',"unknown"),
    ('<section>Hide Order Entry'+SUMMARY+'<button>Confirm and Send</button></section>',"occupied"),
    ("","unknown")
])
def test_states_and_privacy(page,html,state):
    # Scope the chain fixture's absolute-positioned cells away from this ticket.
    style='<style>#entry th,#entry td{position:static;width:auto;transform:none}</style>'
    r=read(page,style+html+fixture())
    assert CALL in r["codes"] and PUT in r["codes"]
    d=r["fixture"]["draftControls"]
    assert d["ticketState"]==state
    assert d["oneClickHint"]=="unknown"
    assert d["accountVerified"] is False and d["draftPathVerified"] is False
    assert "SECRET" not in json.dumps(r) and "REDACTED" not in json.dumps(r)
    assert "ticket" not in r["fixture"]
    if state!="occupied":
        assert r.get("ticket",{}).get("status")!="summary"

@pytest.mark.parametrize("html,expected",[
    (panel("PRIVATE_SYMBOL"),"occupied"),
    (panel(disabled=False),"unknown"),
    ('<section>Hide Order Entry<button disabled>Confirm and Send</button></section>',"unknown")])
def test_blockers(page,html,expected):
    s=signal()
    setup(page,table(row(s["instrument_id"]))+html)
    send(page,s)
    done(page)
    for field in ("dx-result","pv-comparison","pv-why"):
        msg=page.locator("#"+field).inner_text()
        assert expected in msg.lower()
        assert "PRIVATE_SYMBOL" not in msg
        if expected=="unknown": assert "Existing ticket" not in msg
    assert page.locator("#pv-prefill").is_disabled()
