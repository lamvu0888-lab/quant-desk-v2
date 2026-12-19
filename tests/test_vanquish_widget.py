"""Windows observation from Dec 19. Sanitized structural fixture, no live tab or account."""
from test_vanquish_split import page
from test_vanquish_classes import fixture, read
from test_qd_inspect import launch, pick, call
import pytest
import json
import re

SEARCH = '.widgetNew__header .multiasset-suggest__container input'
CONTRACT = dict(symbol="SPY",expiration="2026-12-18",strike=722,option_type="CALL")
CALL = "SPY261218C00722000"
PUT = "SPY261218P00722000"

def widget(root="SPY"):
    # The active widget contains a nested toolbar. The tab itself has no symbol.
    # A second hidden tab is a mirror. The underlying is outside the pane wrapper.
    h = """<div class="widgetNew__container">
    <div class="widgetNew__header">
    <div class="widget-tab__container widget-tab__container_active"><span>Option Chain</span></div>
    <div class="widget-tab__container" hidden>Option Chain</div>
    <div class="widget-tab__container_active" aria-hidden="true">Other</div>
    <div class="widgetNew__header">
     <div class="multiasset-suggest__container"><div class="control control-textInput control-noLabel">
      <label><div><input type="text" placeholder="Add Symbol..." value="SPY"></div></label>
     </div></div>
    </div></div>
    <div class="widgetNew__header"></div>
    <div class="optionChainNew__upperTable">
     <div class="optionChainNew__grid-header">Underlying</div>
     <table class="table--main" style="position:static;width:auto"><tbody><tr><td style="position:static;transform:none">
     <span class="aggregationBlock__symbol">SPY</span></td></tr></tbody></table>
    </div>"""
    chain=fixture().replace('<div>Option Chain • SPY</div>','')
    # Replicate the observed 30 keys in each pane. Only the 722 pair is from
    # the displayed chain. Remaining values and neighboring strikes are synthetic.
    def modify(m):
        strike=690+(int(m[1])-83100)//7
        if strike<710:
            return ''
        row=m[0].replace(m[1],str(strike))
        if strike!=722:
            return row
        is_price='<span class="table--cell"><span class="optionChainNew__buttons"><button type="button" class="button-value">PRICE</button><button class="optionChainNew__spreadButton"></button></span></span>'
        for old,new in [('1.60','5.27'),('1.61','5.49'),('1.13','0.01'),('1.14','0.02')]:
            row=row.replace('>'+old+'</td>', '>'+is_price.replace('PRICE',new)+'</td>')
        return row.replace('>722</td>', '><span class="optionChainNew__cell_strike">722</span></td>')
    chain=re.sub(r'<tr data-row-id="(\d+)">.*?</tr>',modify,chain)
    return '<style>.button-value{padding:0;border:none}.optionChainNew__spreadButton{width:5px}</style>'+h.replace('SPY',root)+chain+'</div>'

def test_detached_widget_discovery(page):
    html=widget()
    found=read(page,html,y=0)
    assert {CALL,PUT}<=set(found['codes']),found.get('notes')
    for code,bid,ask in [(CALL,5.27,5.49),(PUT,0.01,0.02)]:
        r=read(page,html,code,0)
        assert (r['code'],r['bid'],r['ask'],r['quoteTimeVerified'])==(code,bid,ask,False)
    assert read(page,widget('QQQ'),CALL.replace('SPY','QQQ'),0)['bid']==5.27

def test_inspect_and_resolve_toolbar(page):
    launch(page,widget())
    assert call(page,'index',variables=CONTRACT)['ok']
    assert call(page,'locate',variables=CONTRACT)['ok']
    descriptor=pick(page,SEARCH)
    assert descriptor['field']=='symbol' and descriptor['scope']=='chain'
    assert 'SPY' not in json.dumps(descriptor)
    assert call(page,'test',element=descriptor)['ok']
    assert call(page,'resolve',element=descriptor,variables=CONTRACT)['value']=='SPY'
    assert page.evaluate('original===document.body.innerHTML && touches.length===0')

@pytest.mark.parametrize('change',[
    ('value="SPY"', 'value="QQQ"'), ('>SPY</span>','>QQQ</span>'), ('>Underlying<','>Other<'),
    ('<div class="widgetNew__container">','<div class="widgetNew__container" aria-busy="true">'),
    ('<div class="widgetNew__header"></div>','<div class="widgetNew__header"><div class="widget-tab__container_active">Option Chain</div></div>'),
    ('<label>','<label><input type="text" placeholder="Add Symbol..." value="SPY">'),
    ('>SPY</span>', '>SPY</span><span class="aggregationBlock__symbol">QQQ</span>'),
    ('placeholder="Add Symbol..."','placeholder="Add Symbol..." aria-expanded="true"'),
    ('class="aggregationBlock__symbol"','class="aggregationBlock__symbol" style="visibility:hidden"'),
    ('class="optionChainNew__wrapper">','class="optionChainNew__wrapper"><div>Option Chain • QQQ</div>'),
    ('class="multiasset-suggest__container"','class="widgetNew__container multiasset-suggest__container"'),
    ('placeholder="Add Symbol..."','placeholder="Add Symbol..." aria-label="Account"'),
    ('value="SPY"','value="SPY" name="account"'),
    ('value="SPY"','value="SPY" autocomplete="one-time-code"'),
])
def test_disagreeing_or_unrelated_evidence(page,change):
    html=widget().replace(*change,1)
    assert html!=widget()
    html+='<div>Option Chain • SPY</div>'
    assert read(page,html,y=0)['count']==0
    launch(page,html)
    index=call(page,'index',variables=CONTRACT)
    # A busy region is excluded before reading its toolbar.
    reason="unambiguous option chain" if "aria-busy" in change[1] else "Underlying"
    assert not index["ok"] and reason in index["error"]
    assert not call(page,'locate',variables=CONTRACT,scroll=True)['ok']
    assert page.evaluate('original===document.body.innerHTML && !touches.length')

def test_widget_spx_needs_independent_series_evidence(page):
    html=widget('SPX')
    assert read(page,html,y=0)['count']==0
    for root in ['SPX','SPXW']:
        series=html.replace('<li ',f'<li data-option-root="{root}" ')
        assert read(page,series,CALL.replace('SPY',root),0)['bid']==5.27
        assert read(page,series,CALL.replace('SPY','SPXW' if root=='SPX' else 'SPX'),0)['status']!='observed'

def test_same_value_toolbar_replaced_during_read(page):
    js="""setTimeout(()=>{const e=document.querySelector('.multiasset-suggest__container input');e.replaceWith(e.cloneNode(true))},35);"""
    assert read(page,widget(),CALL,0,js)['status']=='ambiguous'

def test_legacy_inline_title_inside_widget(page):
    html='<div class="widgetNew__container">'+fixture()+'</div>'
    assert read(page,html,CALL)['status']=='observed'
    launch(page,html)
    assert call(page,'index',variables=CONTRACT)['ok']
    outside=html.replace('<div>Option Chain • SPY</div>','')+'<div>Option Chain • SPY</div>'
    assert read(page,outside)['count']==0
    launch(page,outside)
    assert not call(page,'index',variables=CONTRACT)['ok']

def test_recorder_verifies_only_confirmed_widget_changes(page):
    launch(page,widget())
    assert call(page,'record')['ok']
    selector=page.locator(SEARCH)
    selector.fill('QQQ')
    selector.blur()
    assert call(page,'drain')['steps']==[]
    selector.fill('SPY')
    selector.blur()
    r=call(page,'stop')
    assert r['ok'] and len(r['steps'])==1
    assert r['steps'][0]['field']=='symbol'
    assert r['steps'][0]['action']=='verify'
    assert 'SPY' not in json.dumps(r) and 'QQQ' not in json.dumps(r)


@pytest.mark.parametrize("rotate", [False, True])
def test_inconsistent_keyed_strikes_stop_before_scroll(page, rotate):
    html=widget()
    if rotate:
        html=re.sub(r'data-row-id="(\d+)"', lambda m: f'data-row-id="{710+(int(m[1])-709)%30}"',html)
    else:
        html=html.replace('data-row-id="722"','data-row-id="12345"')
    assert html!=widget() and read(page,html,CALL,0)['status']!='observed'
    launch(page,html)
    assert not call(page,'locate',variables=CONTRACT,scroll=True)['ok']
    assert page.evaluate('original===document.body.innerHTML && !touches.length')
