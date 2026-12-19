"""Read-only Vanquish preview regression. Intercepted Chromium fixtures only."""
import re
import pytest
from test_vanquish_split import page
from test_dxtrade_observer import ROOT, URL, SOURCE, table, row

T=1797615000000  # synthetic clock, December 18, 2026
HTML=(ROOT/'index.html').read_text()
PANEL="".join(re.search(fr'<section id="{section}">.*?</section>',HTML,re.S).group()
              for section in ("dxtrade","dx-preview","dx-paper"))
CODE="SPY261218C00726000"

def signal(root="SPY",right="C",**changes):
    expiry="270115" if root=="SPX" else "261218"
    strike=7000 if root.startswith("SPX") else 726 if root=="SPY" else 620
    code=f"{root}{expiry}{right}{strike*1000:08d}"
    c=dict(root=root,expiration="20"+expiry[:2]+"-"+expiry[2:4]+"-"+expiry[4:],
        strike=strike,option_type="CALL" if right=="C" else "PUT",multiplier=100,
        settlement={"SPX":"AM","SPXW":"PM"}.get(root,"PHYSICAL"))
    s=dict(schema_version="1.0",environment="MOCK",execution_mode="MOCK",source="Paper snapshot",
        seq=1,signal_id="paper-a-0",position_id="a",instrument_id=code,contract=c,
        underlying="SPX" if root=="SPXW" else root,permissions=["MOCK_LONG"],accounts=["MOCK-001"],
        action="ENTER_"+c["option_type"],quantity=2,order_type="LIMIT",limit=1.25,trigger=None,
        created=T,market_time=T-100,signal_validity_seconds=5,reference_bid=1.20,reference_ask=1.25,
        maximum_entry_price=1.25)
    return {**s,**changes}

def setup(page,html=None):
    page.goto(URL)
    page.set_content('<div id="site">'+(html or table(row(CODE)))+
        '</div><aside style="position:absolute;left:0;top:150px;width:360px">'+PANEL+'</aside>')
    page.evaluate("""t=>{
      Date.now=()=>t;
      const location={protocol:'chrome-extension:',origin:window.location.origin};
      window.current={url:window.location.href,id:17,active:true};
      window.ops=[];window.touches=0;
      const site=document.querySelector('#site');
      window.initial=site.innerHTML;
      for(const kind of ['click','submit','input','change']) site.addEventListener(kind,()=>window.touches++,true);
      const chrome={permissions:{request:async()=>true},tabs:{query:async()=>[current],get:async()=>current},
        scripting:{executeScript:async({func,args})=>{
          ops.push(func.name);
          if(args[0] && func.name==='readDxtradeContract'){
            window.before=document.querySelector('#pv-card').innerText;
            if(window.delay) await new Promise(done=>setTimeout(done,delay));
          }
          return [{result:await func(...args)}];
        }}};
    """ + SOURCE + """
      window.feed=(items,patch={})=>updateDxtradeSignals({seq:items.at(-1)?.seq||0,seen:items,
        book:Object.fromEntries(items.map(s=>[s.instrument_id,{instrument_id:s.instrument_id,underlying:s.underlying,
          eligible:true,contract:s.contract}])),connected:true,source_ok:true,paper:true,mode:'Observer',
          wall:Date.now(),...patch});
      feed([]);
    }""",T)
    page.evaluate("document.querySelector('#dx-check').onclick()")
    page.evaluate("document.querySelector('#dx-once').onclick()")

def send(page,*items):
    page.evaluate("items=>feed(items)",list(items))

def done(page):
    page.wait_for_function("()=>!document.querySelector('#pv-note').textContent.includes('Checking')",timeout=2500)
    assert page.evaluate("touches===0 && initial===document.querySelector('#site').innerHTML")

@pytest.mark.parametrize("root",["SPY","QQQ","SPX","SPXW"])
@pytest.mark.parametrize("right",["C","P"])
def test_exact_preview(page,root,right):
    s=signal(root,right)
    setup(page,table(row(s["instrument_id"],"1.30","1.35")))
    send(page,s)
    done(page)
    assert page.locator('#pv-code').inner_text()==s["instrument_id"]
    first=page.evaluate('window.before')
    assert all(x in first for x in ["BUY TO OPEN","2","LIMIT","$1.25","$250.00 debit",s["instrument_id"]])
    assert "Ask above signal limit" in page.locator('#pv-comparison').inner_text()
    assert page.locator('#pv-limit').inner_text()=="$1.25"
    assert "unverified" in page.locator('#pv-comparison').inner_text()
    send(page,s)
    assert len(page.evaluate("ops"))==2
    assert "filled" not in first.lower()

@pytest.mark.parametrize("patch",[
    dict(created=T-7000,market_time=T-7000),dict(market_time=T-2700),dict(created=T+500),
    dict(order_type="STOP"),dict(limit=1.28),dict(limit=None),dict(limit=1.234),
    dict(quantity=3),dict(quantity=0),dict(action="ENTER_PUT"),dict(environment="LIVE"),
    dict(accounts=["MOCK-001","MOCK-002"]),dict(accounts=[]),dict(signal_id=""),
    dict(action="SELL_TO_CLOSE",order_type="MARKET",limit=9.99),dict(accounts=[["MOCK-001"]]),
    dict(legs=[CODE]),dict(instrument_id="SPY261218C00727000"),dict(signal_validity_seconds=0),
])
def test_rejected(page,patch):
    setup(page)
    send(page,signal(**patch))
    assert page.locator("#pv-card").is_hidden()
    assert "Rejected" in page.locator("#pv-note").inner_text()
    assert len(page.evaluate("ops"))==1

def test_once_no_retry_or_replay(page):
    setup(page)
    s=signal()
    send(page,s)
    done(page)
    send(page,s,signal(seq=2,signal_id="paper-b-0"))
    assert len(page.evaluate("ops"))==2
    page.evaluate("document.querySelector('#dx-once').onclick()")
    send(page,signal(seq=3))
    assert "Duplicate" in page.locator('#pv-note').inner_text()
    assert len(page.evaluate("ops"))==2
    assert page.locator("#pv-card").is_hidden()

def test_ambiguous_and_stale_during_read(page):
    setup(page)
    send(page,signal(),signal(seq=2,signal_id="paper-b-0"))
    assert "Ambiguous" in page.locator('#pv-note').inner_text()
    assert len(page.evaluate("ops"))==1
    setup(page)
    page.evaluate("window.delay=120")
    send(page,signal())
    page.evaluate("Date.now=()=>"+str(T+5001))
    done(page)
    assert page.locator("#pv-card").is_hidden()
    assert "Rejected" in page.locator("#pv-note").inner_text()

def test_ticket_kept_intact(page):
    ticket="""<section><span>Hide Order Entry</span><span>Buy To Open 1 SPXW JAN 15, 27 7000 CALL @ 1.27 Limit</span>
      <select><option>Account A</option></select><button>Confirm and Send</button></section>"""
    s=signal("SPX")
    setup(page,table(row(s["instrument_id"]))+ticket)
    send(page,s)
    done(page)
    msg=page.locator("#pv-comparison").inner_text()
    assert "STOP" in msg and "contract, quantity, limit" in msg and "account unverified" in msg
    assert page.locator("#site select").input_value()=="Account A"

def test_never_substitute(page):
    for other,s in [(signal("SPXW",instrument_id="SPXW270115C07000000"),signal("SPX")),
                    (signal(instrument_id="SPY261218C00727000"),signal())]:
        setup(page,table(row(other["instrument_id"])))
        send(page,s)
        done(page)
        # Keep the original signal visible, without validating the wrong site quote.
        assert page.locator("#pv-card").is_visible()
        assert page.locator("#pv-code").inner_text()==s["instrument_id"]
        assert "Paper signal only" in page.locator("#pv-note").inner_text()
        assert "No unique exact quote" in page.locator("#pv-why").inner_text()
        assert page.locator("#pv-prefill").is_disabled()
        assert page.locator("#pv-history").is_hidden()

def test_market_exit_uses_reference_bid_only(page):
    setup(page)
    send(page,signal(action="SELL_TO_CLOSE",order_type="MARKET",limit=1.25))
    done(page)
    assert page.locator("#pv-limit").inner_text()=="None · market"
    assert page.locator("#pv-total").inner_text()=="$240.00 credit"
    assert "reference bid" in page.locator("#pv-basis").inner_text()

@pytest.mark.parametrize("status,code,rows,expected",[
    ("Working",CODE,1,"“Working”"),("Partially Filled",CODE,1,"“Partially Filled”"),
    ("Filled",CODE,1,"“Filled”"),("Rejected",CODE,1,"“Rejected”"),
    ("Filled","SPY261218P00726000",1,"details differ"),("Filled",CODE,2,"No unique"),
    ("Filled",CODE,0,"No unique"),("Unknown",CODE,1,"No unique")])
def test_manual_status(page,status,code,rows,expected):
    order="<tr>"+"".join(f"<td>{v}</td>" for v in ["V-123",code,"Buy to Open","2","Limit","1.25",status])+"</tr>"
    orders="<table><tr>"+"".join(f"<th>{v}</th>" for v in ["Order ID","Contract","Side","Qty","Type","Limit","Status"])+"</tr>"+order*rows+"</table>"
    setup(page,table(row(CODE))+orders)
    send(page,signal())
    done(page)
    assert "Filled" not in page.locator("#pv-result").text_content()
    page.evaluate("""()=>{document.querySelector('#pv-order').value='V-123';return document.querySelector('#pv-lookup').onclick()}""")
    assert expected in page.locator("#pv-result").text_content()
    assert page.evaluate("ops.at(-1)")=="readDisplayedOrder"
    done(page)

@pytest.mark.parametrize("patch",[dict(limit=1.20),dict(permissions=[]),dict(trigger=2.00)])
def test_change_during_read_and_disconnect(page,patch):
    setup(page)
    page.evaluate("window.delay=100")
    send(page,signal())
    send(page,signal(**patch))
    page.wait_for_function("()=>document.querySelector('#pv-note').textContent.includes('changed')")
    assert page.locator("#pv-card").is_hidden()
    page.evaluate("feed([],{connected:false})")
    assert page.locator("#dx-once").is_disabled()

def test_mismatch_fields_and_no_account_equivalence(page):
    setup(page)
    ticket=dict(status="summary",account="OTHER",id=CODE,action="SELL TO CLOSE",quantity=2,type="MARKET",limit=None)
    msg=page.evaluate("pair=>{"+SOURCE+"\nreturn reviewTicket(pair[1],previewTerms(pair[0]))}",[signal(),ticket])
    assert "Mismatch in account, side, order type, limit" in msg and "OTHER" not in msg

def test_exit_below_limit(page):
    setup(page,table(row(CODE,"1.15","1.25")))
    send(page,signal(action="SELL_TO_CLOSE",limit=1.20))
    done(page)
    assert "Bid below signal limit" in page.locator("#pv-comparison").inner_text()
    assert page.locator("#pv-limit").inner_text()=="$1.20"
    assert page.locator("#pv-total").inner_text()=="$240.00 credit"

def test_receipt_during_preview_is_not_a_new_signal(page):
    setup(page)
    page.evaluate("window.delay=100")
    send(page,signal())
    send(page,signal(_receipt=T+5))
    done(page)
    assert page.locator("#pv-note").inner_text().startswith("Unsubmitted")
    assert len(page.evaluate("ops"))==2
