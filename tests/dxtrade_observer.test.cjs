"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {readDxtradeContract,isDxtradeUrl,formatDxtradeSnapshot}=require("../executor-extension/dxtrade.js");
const url="https://trade.vanquishtrader.com", demo="https://demo-xt.dx.trade", code="SPXW261218C07000000";
const cell=(innerText,hidden=false)=>({innerText,colSpan:1,rowSpan:1,getAttribute:()=>null,getClientRects:()=>hidden?[]:[{}],closest:()=>null});
function fixture({rows=[[code,"1.20","1.25"]],headers=["Symbol","Bid","Ask"],login=false,origin=url,hidden=false}={}){
  global.location={origin};
  global.getComputedStyle=()=>({visibility:"visible",display:"block",opacity:"1"});
  const table=cell("",hidden);
  const row=(texts,isHeader)=>({...cell(""),closest:(s)=>s.includes("table")?table:null,
    querySelectorAll:s=>s.startsWith("th")===isHeader?texts.map(t=>cell(t)):[]});
  table.querySelectorAll=()=>[row(headers,true),...rows.map(r=>row(r,false))];
  global.document={querySelector:()=>login?{}:null,querySelectorAll:()=>[table]};
}
test("exact host only",()=>{assert(isDxtradeUrl(url+"/"));assert(!isDxtradeUrl(url+".evil.test/"));fixture({origin:"https://evil.test"});assert.equal(readDxtradeContract(code).status,"wrong_origin")});
test("known login page blocks inspection",()=>{fixture({login:true});assert.equal(readDxtradeContract(code).status,"login_required")});
test("exact SPXW identifier and observation timestamp",()=>{fixture({rows:[["SPX261218C07000000","2","3"],["SPXW 261218C07000000","1.20","1.25"]]});const r=readDxtradeContract(code);assert.equal(r.status,"observed");assert.equal(r.bid,1.2);assert.equal(r.ask,1.25);assert.equal(r.quoteTimeVerified,false);assert.match(formatDxtradeSnapshot(r),/not eligible for execution/)});
for (const sym of ["SPY261218P00550000","QQQ261218C00500000","SPX261218C07000000"])test("supports "+sym,()=>{fixture({rows:[[sym,"1","2"]]});assert.equal(readDxtradeContract(sym).status,"observed")});
for(const [name,opts,status] of [
  ["duplicate",{rows:[[code,"1","2"],[code,"1","2"]]},"ambiguous"],
  ["crossed",{rows:[[code,"2","1"]]},"invalid_quote"],
  ["empty",{rows:[[code,"—","1"]]},"invalid_quote"],
  ["zero ask",{rows:[[code,"0","0"]]},"invalid_quote"],
  ["wrong root",{rows:[["SPX261218C07000000","1","2"]]},"not_found"],
  ["missing header",{headers:["Symbol","Price","Ask"]},"not_found"],
  ["hidden",{hidden:true},"not_found"],
])test(name,()=>{fixture(opts);assert.equal(readDxtradeContract(code).status,status)});
test("invalid input",()=>{fixture();assert.equal(readDxtradeContract("SPY").status,"invalid_contract")});
test("no external route",()=>{const m=require("../executor-extension/manifest.json");assert.deepEqual(m.optional_host_permissions,[url+"/*",demo+"/*","https://trader.tradovate.com/*"]);assert(!m.host_permissions);assert.equal(m.content_security_policy.extension_pages,"script-src 'self'; object-src 'none'; connect-src ws://127.0.0.1:8769");const fs=require("node:fs");const s=fs.readFileSync(require.resolve("../executor-extension/dxtrade.js"),"utf8");assert.doesNotMatch(s,/\.click\(|\.submit\(|dispatchEvent\(|fetch\(|XMLHttpRequest|WebSocket\(|document\.cookie|localStorage|sessionStorage/);});

test("Devexperts demo reads an exact quote when explicitly selected",()=>{
  fixture({origin:demo});
  assert(isDxtradeUrl(demo+"/"));
  assert.equal(readDxtradeContract(code,demo).status,"observed");
});
test("the selected host is verified inside the page reader",()=>{
  fixture({origin:url});
  assert.equal(readDxtradeContract(code,demo).status,"wrong_origin");
  assert(!isDxtradeUrl("https://demo-xt.dx.trade.evil.test/"));
  assert(!isDxtradeUrl("http://demo-xt.dx.trade/"));
  assert(!isDxtradeUrl("https://demo-xt.dx.trade:8443/"));
});
test("the demo side-panel selection opens, grants and scans only the demo origin", async ()=>{
  const vm=require("node:vm"), fs=require("node:fs");
  const fields=Object.fromEntries(["dx-target","dx-open","dx-code","dx-scan","dx-reference","dx-result"].map(id=>[id,{}]));
  fields["dx-target"].value="demo";
  fields["dx-code"].value=code;
  const calls=[];
  const snapshot={status:"observed",code,bid:1.2,ask:1.25,capturedAt:0};
  vm.runInNewContext(fs.readFileSync(require.resolve("../executor-extension/dxtrade.js"),"utf8"),{
    Date, URL, location:{protocol:"chrome-extension:"}, document:{getElementById:id=>fields[id]},
    chrome:{
      permissions:{request:async ({origins})=>{calls.push(["grant",...origins]);return true}},
      tabs:{create:({url})=>calls.push(["open",url]),
        query:async ({url})=>{calls.push(["query",url]);return [{id:7,url:demo+"/"},{id:8,url:url.replace("/*",".evil.test/")}]},
        get:async ()=>({url:demo+"/"})},
      scripting:{executeScript:async ({target,args})=>{calls.push(["scan",target.tabId,...args]);return [{result:snapshot}]}}
    }
  });
  fields["dx-open"].onclick();
  await fields["dx-scan"].onclick();
  assert.deepEqual(calls,[["open",demo+"/"],["grant",demo+"/*"],["query",demo+"/*"],["scan",7,code,demo]]);
  assert.match(fields["dx-result"].textContent,/Bid 1.20.*not eligible for execution/);
});

test("check site finds an unambiguous symbol before pairing, then rescans on demand", async ()=>{
  const vm=require("node:vm"), fs=require("node:fs");
  const fields=Object.fromEntries(["dx-target","dx-open","dx-check","dx-picker","dx-code","dx-scan","dx-reference","dx-result"].map(id=>[id,{value:""}]));
  fields["dx-target"].value="demo";
  fields["dx-picker"].replaceChildren=function(...items){this.items=items;this.value=""};
  const calls=[];
  let onUpdate;
  vm.runInNewContext(fs.readFileSync(require.resolve("../executor-extension/dxtrade.js"),"utf8"),{
    Date, URL, Option:class{constructor(text,value){this.value=value}},
    location:{protocol:"chrome-extension:"},document:{getElementById:id=>fields[id]},
    chrome:{
      permissions:{request:async ({origins})=>origins[0]===demo+"/*"},
      tabs:{
        onUpdated:{addListener:f=>{onUpdate=f}},
        query:async()=>[{id:5,url:demo+"/"},{id:7,active:true,url:demo+"/"}],
        get:async()=>({url:demo+"/"})},
      scripting:{executeScript:async ({target,args})=>{
        calls.push([target.tabId,...args]);
        return [{result:args[0]===null?{status:"checked",grids:1,supported:1,codes:[code],count:1,duplicates:0}:
          {status:"observed",code,bid:1.20,ask:1.25,capturedAt:0}}]
      }}
    }
  });
  await fields["dx-check"].onclick();
  assert.equal(fields["dx-picker"].items[1].value,code);
  fields["dx-picker"].value=code;
  fields["dx-picker"].onchange();
  assert.equal(fields["dx-code"].value,code);
  await fields["dx-scan"].onclick();
  assert.deepEqual(calls,[[7,null,demo],[7,code,demo]]);
  assert.match(fields["dx-result"].textContent,/Bid 1.20/);
  onUpdate(7,{status:"loading"});
  assert.equal(fields["dx-picker"].hidden,true);
  assert.doesNotMatch(fields["dx-result"].textContent,/Bid 1.20/);
});

test("automatic paper checks reject conflicting contract, action, permissions and stale reference",()=>{
  const src=require("node:fs").readFileSync(require.resolve("../executor-extension/dxtrade.js"),"utf8");
  const review=require("node:vm").runInNewContext(src+"\npaperReview",{});
  const t=Date.now();
  const s={instrument_id:code,schema_version:"1.0",environment:"MOCK",execution_mode:"MOCK",
    source:"Paper snapshot",signal_id:"paper-case-0",quantity:1,permissions:["MOCK_LONG"],
    contract:{root:"SPXW",option_type:"CALL",expiration:"2026-12-18",settlement:"PM",strike:7000,multiplier:100},
    underlying:"SPX",action:"ENTER_CALL",created:t,market_time:t-50,signal_validity_seconds:5,
    reference_bid:1.2,reference_ask:1.25,maximum_entry_price:1.25};
  assert.equal(review(s,t),"");
  for (const patch of [{root:"SPX"},{strike:7001},{expiration:"2026-12-21"},{option_type:"PUT"},{settlement:"AM"}])
    assert.ok(review({...s,contract:{...s.contract,...patch}},t));
  for (const patch of [{environment:"LIVE"},{execution_mode:"LIVE"},{action:"ENTER_PUT"},{action:"WAIT"},
    {quantity:3},{source:"Synthetic"},{permissions:[]},{reference_ask:1},{market_time:t-3000}])
    assert.ok(review({...s,...patch},t));
  assert.ok(review(s,t+6000));
  assert.equal(review({...s,action:"SELL_TO_CLOSE"},t),"");
});
