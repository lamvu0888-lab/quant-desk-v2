"""Loopback-only integration. Empty temporary journal and mocked Chrome tab APIs.
Never calls the broker, production storage, Discord or the hosted paper worker.
"""
import pytest
import asyncio
import base64
import json
import os
import secrets
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from playwright.async_api import async_playwright
from websockets.asyncio.server import serve
from research_journal import Journal
from execution_lab import gateway
from execution_lab.feed import paper_rows
from execution_lab.rules import instrument,utc

ROOT=Path(__file__).resolve().parents[1]/"executor-extension"
URL="https://trade.vanquishtrader.com/"
DAY="2026-12-18"
# Two SPY bid/ask pairs transcribed from the supplied 12:27:23 ET snapshot.
# Other prices, all displayed sizes, times and journal events are synthetic.
BOOK={
    f"{root}{expiry}{right}{strike*1000:08d}":(
        ((2.80,2.82) if right=="C" else (0.43,0.44))
        if root=="SPY" else (float(i+2),float(i+2)+0.02))
    for i,(root,expiry,strike) in enumerate([("SPY","261218",726),("QQQ","261218",620),
        ("SPX","270115",7000),("SPXW","261218",7000)]) for right in "CP"
}

def event(code,t):
    c,symbol,_=instrument(code)
    spot=c['strike']
    sign=1 if c["option_type"]=="CALL" else -1
    bid,ask=BOOK[code]
    return dict(id=code,session=DAY,contract=code,symbol=symbol,strike=spot,multiplier=100,
        expiry=c["expiration"],opened=utc(t).isoformat(),origin=utc(t-50).isoformat(),
        entry_quote_at=utc(t).isoformat(),entry_bid=bid,entry_ask=ask,
        entry_bid_size=5,entry_ask_size=5,spot=spot,qty=1,deadline=utc(t+900000).isoformat(),
        plan={"score":90,"stop":spot-sign,"tp1":spot+2*sign,"regime":"Replay"})

@pytest.mark.parametrize("preview_only",[True,False,"assisted","follow"])
def test_encrypted_paper_handoff(tmp_path,monkeypatch,preview_only):
    monkeypatch.delenv("QD_MOCK_DISCORD",raising=False)
    instant=int(datetime(2026,12,18,17,27,23,tzinfo=timezone.utc).timestamp()*1000)
    clock=gateway.wall
    offset=instant-clock()
    monkeypatch.setattr(gateway,"wall",lambda:clock()+offset)
    asyncio.run(roundtrip(tmp_path,offset,preview_only))

async def roundtrip(tmp_path,offset,preview_only):
    journal=Journal(path=tmp_path/"isolated.sqlite3",dsn="",initialize=False)
    with journal.connection() as db:
        db.execute("CREATE TABLE qd_paper_trade (id TEXT PRIMARY KEY, body TEXT, session TEXT, state TEXT, origin TEXT)")
    key=secrets.token_bytes(32)
    host=gateway.Host(key,paper=True,j=journal)
    def feed(row=None):
        if row:
            with journal.connection() as db:
                db.execute("INSERT OR REPLACE INTO qd_paper_trade VALUES(?,?,?,?,?)",
                    (row['id'],json.dumps(row),DAY,"CLOSED" if row.get("fills") else "OPEN",row["origin"]))
        host.inputs.put_nowait(dict(op="feed",rows=paper_rows(journal,DAY),at=gateway.wall()))
    async with serve(host.handler,"127.0.0.1",0,compression=None) as server,async_playwright() as pw:
        port=server.sockets[0].getsockname()[1]
        browser=await pw.chromium.launch(executable_path=os.environ.get("QD_CHROMIUM_PATH"),args=["--no-sandbox"])
        page=await browser.new_page()
        site=await browser.new_page()
        # Use a genuine loopback origin for Chromium's local-network checks.
        async def panel(reader,writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n<body></body>")
            await writer.drain()
            writer.close()
        await site.route("**/*",lambda r:r.fulfill(content_type="text/html",body="<body></body>"))
        await site.goto(URL)
        await site.evaluate("offset=>{const original=Date.now;Date.now=()=>original()+offset}",offset)
        await site.set_content("<table><tr><th>Symbol</th><th>Bid</th><th>Ask</th></tr>"+
            "".join(f"<tr><td>{code}</td><td>{bid}</td><td>{ask}</td></tr>" for code,(bid,ask) in BOOK.items())+"</table>")
        if preview_only in ("assisted","follow"):
            await site.evaluate("()=>document.body.insertAdjacentHTML('afterbegin','<span>Account SIM01</span>')")
        await site.evaluate("()=>{window.touches=0; for (const t of ['click','submit','input']) document.addEventListener(t,()=>touches++,true)}")
        async with await asyncio.start_server(panel,"127.0.0.1",0) as loopback:
            await page.goto(f"http://127.0.0.1:{loopback.sockets[0].getsockname()[1]}/")
        await page.set_content((ROOT/"index.html").read_text().replace('<link rel="stylesheet" href="style.css" />',"").split("<script")[0]+"</body></html>")
        if preview_only=="assisted":
            await page.evaluate("""()=>{
              window.copies=[];
              Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>copies.push(text)}});
            }""")
        dx=(ROOT/"dxtrade.js").read_text()
        calls=[]
        async def inspect(args):
            calls.append(args[0])
            return await site.evaluate("(args)=>{"+dx+"\nreturn readDxtradeContract(...args);}",args)
        await page.expose_function("inspectFixture",inspect)
        await page.evaluate("""([offset,wsPort,key])=>{
          const original=Date.now;
          Date.now=()=>original()+offset;
          const location={protocol:'chrome-extension:'};
          const t={url:'https://trade.vanquishtrader.com/',id:23,active:true};
          const WebSocket=class extends window.WebSocket {
            constructor(url){
              if(url!=='ws://127.0.0.1:8769')throw Error("unexpected destination");
              super('ws://127.0.0.1:'+wsPort);
            }
          };
          let incoming; window.sentCommands=[];
          const chrome={
            permissions:{request:async()=>true},
            tabs:{query:async()=>[t],get:async()=>t},
            runtime:{connect:()=>({onMessage:{addListener:f=>incoming=f},onDisconnect:{addListener:()=>{}},
              postMessage:m=>{sentCommands.push(m.op);window.controller.send(m)}})},
            scripting:{executeScript:async({args})=>[{result:await window.inspectFixture(args),documentId:'site-1'}]}
          };
        """+dx+"\n"+(ROOT/"link.js").read_text()+"\n"+(ROOT/"ui.js").read_text()+"""
          window.controller=connectMock(key,incoming,()=>{},'test-local');
        }""",[offset,port,base64.b64encode(key).decode()])
        feed()
        task=asyncio.create_task(host.run())
        try:
            await page.wait_for_function("()=>!document.getElementById('app').hidden",timeout=3000)
            await page.locator("#dx-check").click()
            if preview_only=="follow":
                assert await page.locator("#mode").input_value()=="Observer"
                await page.locator("#pv-follow").click(timeout=2000)
                for code in BOOK:
                    row=event(code,gateway.wall())
                    for closing in (False,True):
                        if closing:
                            at=utc(gateway.wall()).isoformat()
                            bid,ask=BOOK[code]
                            row["fills"]=[dict(at=at,quote_at=at,bid=bid,ask=ask,bid_size=5,qty=1,reason="Replay close")]
                        feed(row)
                        feed(row)
                        await page.wait_for_function("""([id,action])=>
                          document.querySelector('#pv-stage').dataset.state==='selected' &&
                          document.querySelector('#dx-picker').value===id &&
                          document.querySelector('#pv-side').textContent===action""",
                          arg=[code,"SELL TO CLOSE" if closing else "BUY TO OPEN"],timeout=2400)
                        assert await page.locator("#pv-code").inner_text()==code
                        assert await page.locator("#pv-prefill").is_disabled()
                        assert await page.locator("#pv-limit").inner_text()==("None · market" if closing else f"${BOOK[code][1]:.2f}")
                assert await page.evaluate("sentCommands")==[]
                assert await site.evaluate("window.touches")==0
                assert len(host.e.d["seen"])==16 and not host.e.d["orders"]
                assert host.e.d["mode"]=="Observer"
                await page.locator("#pv-follow").click()
                assert await page.locator("#dx-picker").input_value()==""
                await page.locator("#pv-follow").click()
                await page.locator("#account").dispatch_event("change")
                assert await page.locator("#pv-follow").get_attribute("aria-pressed")=="false"
                assert await page.evaluate("sentCommands")==[]
                return
            if preview_only:
                code=next(iter(BOOK))
                assert await page.locator("#mode").input_value()=="Observer"
                await page.locator("#dx-once").click(timeout=3000)
                row=event(code,gateway.wall())
                feed(row)
                feed(row)
                await page.wait_for_function("()=>document.querySelector('#pv-note').textContent.startsWith('Unsubmitted')",timeout=3500)
                assert await page.locator("#pv-code").inner_text()==code
                assert await page.locator("#pv-total").inner_text()=="$282.00 debit"
                assert await page.locator("#pv-prefill").is_disabled()
                assert "no verified Vanquish account" in await page.locator("#pv-why").inner_text()
                if preview_only=="assisted":
                    for name in ["root","limit"]:
                        await page.locator(f'button[data-field="{name}"]').click(timeout=1200)
                    await page.wait_for_function("()=>copies.length===2",timeout=1000)
                    assert await page.evaluate("copies")==["SPY","2.82"]
                    assert await page.evaluate("sentCommands")==[]
                # Even forcing HTML enabled does not supply a live ticket driver.
                await page.locator("#pv-prefill").evaluate("b=>b.disabled=false")
                await page.locator("#pv-prefill").click()
                feed(event(list(BOOK)[1],gateway.wall()))
                await page.wait_for_function("()=>document.querySelector('#pv-note').textContent.startsWith('Expired')",timeout=3500)
                if preview_only=="assisted":
                    assert calls[0] is None and len(calls)>=4 and set(calls[1:])=={code}
                    assert await page.locator('button[data-field="root"]').is_disabled()
                    assert await page.evaluate("sentCommands")==[]
                else:
                    assert calls==[None,code]
                assert not host.e.d["orders"] and host.e.d["mode"]=="Observer"
                assert await site.evaluate("window.touches")==0
                return
            await page.locator("#mode").select_option("Mock Automatic")
            await page.wait_for_function("()=>!document.getElementById('dx-auto').disabled",timeout=3000)
            await page.locator("#dx-auto").click()
            for code in BOOK:
                row=event(code,gateway.wall())
                for exit_order in (False,True):
                    if exit_order:
                        bid,ask=BOOK[code]
                        at=utc(gateway.wall()).isoformat()
                        row["fills"]=[dict(at=at,quote_at=at,bid=bid,ask=ask,bid_size=5,qty=1,reason="Replay close")]
                    feed(row)
                    feed(row) # identical source replay must cause no second order
                    sid=f"paper-{code}-{int(exit_order)}"
                    for _ in range(120):
                        if task.done(): task.result()
                        if any(o["signal_id"]==sid and o["status"]=="FILLED" for o in host.e.d["orders"].values()):break
                        await asyncio.sleep(.015)
                    else: raise AssertionError((sid,host.history[-4:]))
                    s=host.e.d["seen"][sid]
                    assert s["instrument_id"]==code and s["_receipt"]
                    await page.wait_for_function("""t=>document.querySelector('#dx-checks li')?.textContent.includes(t)""",
                        arg=s["action"]+" × 1 · "+code,timeout=2500)
                    line=await page.locator("#dx-checks li").first.inner_text()
                    assert "freshness unverified" in line and ("Bid " if exit_order else "Ask ") in line,line
                    assert calls.count(code)==int(exit_order)+1
                    pos=host.e.d["accounts"]["MOCK-001"]["positions"]
                    assert (not pos) if exit_order else pos[code]["code"]==code
            assert len(host.e.d["orders"])==len(host.e.d["seen"])==16
            assert len(calls)==17 and calls[0] is None
            assert await site.evaluate("window.touches")==0
            assert await page.locator("#mode option[disabled]").count()==2
        finally:
            if task.done(): task.result()
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            await browser.close()
