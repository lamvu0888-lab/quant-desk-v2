"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const {webcrypto} = require("node:crypto");
const dir = __dirname + "/../executor-extension/";
const ledger = require(dir + "ledger.js");
const t = 1797631000000;
const req = (op,id,data) => ({v:1,channel:"qd-ledger",op,...(id?{id}:{}),...(data?{data}:{})});
function area(){
  const store={};
  return {store, writes:0,
    async get(){return structuredClone(store);},
    async set(v){this.writes++;Object.assign(store,structuredClone(v));},
    async remove(keys){for (const k of keys)delete store[k];},
    async setAccessLevel(){}};
}
const code="SPY261218C00726000";
const account="MOCK-001";
const id="paper-abc-0";
const contract={root:"SPY",expiration:"2026-12-18",strike:726,option_type:"CALL",multiplier:100,settlement:"PHYSICAL"};
function signal(n=1){
  return {seq:n,signal_id:n===1?id:"paper-item"+n+"-0",action:"ENTER_CALL",source:"Paper snapshot",
    strategy:"Synthetic",schema_version:"1.0",environment:"MOCK",execution_mode:"MOCK",accounts:[account],
    instrument_id:code,underlying:"SPY",contract,quantity:1,order_type:"LIMIT",limit:1.25,trigger:null,
    reference_bid:1.2,reference_ask:1.25,maximum_entry_price:1.25,permissions:["MOCK_LONG"],
    created:t,market_time:t-200,signal_validity_seconds:5,_sent:t+10};
}
function frame(...seen){
  return {mode:"Observer",seq:seen.at(-1)?.seq??0,wall:t+12,now:t+12,connected:true,halt:false,
    source_ok:true,targets:[account],paper:true,events:[],orders:[],plans:["Paper"],sizes:[50000],
    policy:{age:2500},paused:[],accounts:{[account]:{id:account,positions:{},status:"ACTIVE",
      symbols:["SPY"],types:["LIMIT"]}},seen,
    book:{[code]:{instrument_id:code,underlying:"SPY",contract,bid:1.2,ask:1.25,at:t-200,eligible:true}}};
}
test("transport timestamp survives handoff and reconnect, first match survives expiry",async()=>{
  const a=area(),j=ledger.create(a);
  const stream=j.stream();
  await stream(frame(),t);
  assert.deepEqual([...(await stream(frame(signal()),t+18))],[id]);
  const claim=await j.dispatch(req("reserve",id,{kind:"paper",platform:"vanquish",start:t+20}));
  assert.equal(claim.fresh,true); assert.match(claim.key,/^[a-f0-9]{64}$/);
  const stages={outcome:"match",match:t+24,quote:t+22,prepared:t+25};
  await j.dispatch(req("record",id,stages));
  const other=ledger.create(a);
  assert.deepEqual([...(await other.stream()(frame(signal()),t+26))],[]);
  await other.dispatch(req("record",id,{outcome:"expired",match:t+3000,reason:"expired"}));
  const dup=await other.dispatch(req("reserve",id));
  assert.equal(dup.error,"duplicate");
  const {rows}=await other.dispatch(req("read"));
  assert.equal(rows.length,1); const r=rows[0];
  assert.equal(r.outcome,"match");assert.equal(r.last,"expired");assert.equal(r.duplicates,1);
  assert.equal(r.match,t+24);assert.equal(r.quote,t+22);assert.equal(r.prepared,t+25);
  assert.equal(r.arrival,t+18);assert.equal(r.sent,t+10);assert.equal(r.created,t);
  assert.doesNotMatch(JSON.stringify(a.store),/paper-abc|MOCK-001|SPY261218C|Synthetic/);
});
test("backlog is not archived as live arrival or acknowledged",async()=>{
  const a=area(),j=ledger.create(a),stream=j.stream();
  assert.deepEqual([...(await stream(frame(signal()),t+18))],[]);
  const writes=a.writes;
  assert.equal((await stream(frame(signal()),t+24)).size,0);
  assert.equal(a.writes,writes);
  const claim=await j.dispatch(req("reserve",id));
  assert.equal(claim.ok,false);assert.equal(claim.error,"backlog");
  assert(!claim.rows.some(row=>row.arrival));
});
test("only gateway events set paper transport clocks, including during first feed refresh",async()=>{
  const j=ledger.create(area()), stream=j.stream();
  await stream(frame(),t);
  await stream({...frame(signal()),source_ok:false},t+1);
  await stream(frame(signal()),t+2);
  assert.equal((await j.dispatch(req("reserve",id,{origin:t}))).error,"invalid");
  assert.equal((await j.dispatch(req("reserve",id,{start:t+3}))).ok,true);
  assert.equal((await j.dispatch(req("record",id,{sent:t}))).error,"invalid");
});
test("unclaimed arrivals cannot be replayed after gateway reset, worker restart or lock",async()=>{
  for (const reset of ["worker","socket","sequence","emergency"]) {
    const a=area();
    let j=ledger.create(a);
    const stream=j.stream();
    await stream(frame(),t);
    await stream(frame(signal()),t+18);
    if (reset==="worker") j=ledger.create(a);
    if (reset==="socket") await j.stream()(frame(signal()),t+19);
    if (reset==="sequence") await stream(frame(),t+19);
    if (reset==="emergency"){
      await j.dispatch(req("lock"));
      await j.dispatch(req("unlock"));
    }
    const claim=await j.dispatch(req("reserve",id));
    assert.equal(claim.error,"backlog",reset);
    assert.equal(claim.rows[0].arrival,t+18);
  }
});
test("worker serializes racing panels, remembers first mismatch and bounded sanitized details",async()=>{
  const a=area(),j=ledger.create(a),key="demo-first";
  const claims=await Promise.all(Array.from({length:8},()=>j.dispatch(req("reserve",key,{platform:"local",kind:"demo",arrival:t}))));
  assert.equal(claims.filter(c=>c.fresh).length,1);
  await j.dispatch(req("record",key,{outcome:"mismatch",reason:"contract",match:t+4,failed:true}));
  await j.dispatch(req("record",key,{outcome:"match",match:t+60,reason:"other"}));
  const [r]=(await j.dispatch(req("read"))).rows;
  assert.equal(r.outcome,"mismatch");assert.equal(r.match,t+4);assert.equal(r.reason,"contract");assert.equal(r.duplicates,7);
  assert.equal((await j.dispatch(req("record",key,{account:"unsafe"}))).ok,false);
  assert.equal((await j.dispatch(req("record",key,{reason:"arbitrary DOM text"}))).ok,false);
  assert.equal((await j.dispatch(req("record",key,{match:-1}))).ok,false);
  for(let i=0;i<248;i++) await j.dispatch(req("reserve","demo-evt"+i));
  assert.ok((await j.dispatch(req("read"))).rows.length<=200);
  assert.equal((await j.dispatch(req("reserve",key))).fresh,false);
  await j.dispatch(req("clear"));
  assert.deepEqual((await j.dispatch(req("read"))).rows,[]);
  assert.equal((await ledger.create(a).dispatch(req("reserve",key))).fresh,false);
});
test("emergency lock fails closed, including restart and payload confusion",async()=>{
  const a=area(),j=ledger.create(a);
  await j.dispatch(req("lock"));
  assert.equal(a.store["qd-lock-v1"],true);
  const k=ledger.create(a);
  assert.equal((await k.dispatch(req("reserve","demo-a"))).locked,true);
  assert.equal((await k.dispatch({...req("unlock"),unsafe:true})).ok,false);
  assert.equal((await k.dispatch({...req("unlock"),v:0})).ok,false);
  assert.equal((await k.dispatch(req("read"))).locked,true);
  assert.equal((await k.dispatch(req("unlock"))).locked,false);
  assert.equal((await k.dispatch(req("reserve","demo-a"))).fresh,true);
  a.set=async()=>{throw Error("storage unavailable")};
  assert.equal((await k.dispatch(req("reserve","demo-b"))).ok,false);
});
test("reject invalid gateway frames and outbound mock commands",()=>{
  assert(ledger.frameOK(frame(signal())));
  for(const patch of [{action:"ENTER_PUT"},{environment:"FUNDED"},{destination:"broker"},
    {quantity:"1"},{instrument_id:"SPXW261218C00726000"},{permissions:["EXTERNAL"]},{reference_bid:9}]){
    assert(!ledger.frameOK(frame({...signal(),...patch})));
  }
  const bad=frame();bad.accounts[account].symbols=['x"><input onfocus>']; assert(!ledger.frameOK(bad));
  const ticket={op:"ticket",accounts:[account],code,qty:1,type:"MARKET",action:null,trigger:null,limit:null};
  assert(ledger.commandOK(ticket));assert(ledger.commandOK({op:"stop",account:null}));
  for(const m of [{...ticket,destination:"x"},{...ticket,qty:-1},{...ticket,accounts:["REAL"]},
    {op:"ack",id},{op:"hello"},{op:"online"},{op:"mode",value:"Real"},{op:"execute",id,account:"BROKER"}])
    assert(!ledger.commandOK(m));
});

function harness(local=area(),session=area()) {
  const callbacks={}, links=[], sent=[], panelURL="chrome-extension://lab/index.html";
  const listen=k=>({addListener:f=>callbacks[k]=f});
  const chrome={
    runtime:{id:"lab",getURL:p=>"chrome-extension://lab/"+p,onConnect:listen("connect"),onMessage:listen("message")},
    storage:{session,local},sidePanel:{setPanelBehavior(){}},alarms:{create(){},onAlarm:listen("alarm")}
  };
  const sandbox=vm.createContext({chrome,console,crypto:webcrypto,setTimeout,clearTimeout,Date,TextEncoder,structuredClone,
    connectMock:(key,emit,offline,client,guard)=>{
      const link={emit,offline,guard,send:m=>sent.push(m),close(){}};
      links.push(link);return link;
    }});
  sandbox.importScripts=(...names)=>names.forEach(name=>{
    if(name!=="link.js") vm.runInContext(fs.readFileSync(dir+name,"utf8"),sandbox);
  });
  vm.runInContext(fs.readFileSync(dir+"worker.js","utf8"),sandbox);
  const sender={id:"lab",url:panelURL,frameId:0};
  const call=(m,who=sender)=>new Promise(resolve=>{
    if(!callbacks.message(m,who,resolve))resolve(null);
  });
  function connect(who=sender){
    const pair={onMessage:listen("port"),onDisconnect:listen("end"),name:"mock-panel",sender:who,
      postMessage(s){pair.latest=s;},disconnect(){pair.dead=true;}};
    callbacks.connect(pair);
    return pair;
  }
  return {callbacks,links,sent,connect,call,sender};
}

test("strict extension panel sender, locked commands fail before/after restart",async()=>{
  const a=area(),session=area(),r=harness(a,session);
  for(const patch of [{id:"other"},{url:"https://invalid.test/"},{url:r.sender.url+"#other"},
    {url:r.sender.url+"?other"},{url:undefined},{frameId:5}]){
    const who={...r.sender,...patch};
    assert.equal((await r.call(req("lock"),who))?.ok??false,false);
    r.connect(who);
    assert(!r.callbacks.port);
  }
  assert.equal((await r.call(req("read"))).locked,false);
  assert.equal((await r.call(req("read"),{...r.sender,url:r.sender.url+"#qd-gateway"})).ok,true);
  r.connect();
  await r.callbacks.port({op:"connect",key:"X".repeat(43)+"="});
  assert.equal(r.links.length,1);
  r.links[0].emit(frame());
  await r.callbacks.port({op:"mode",value:"Mock Manual"});
  assert.equal(r.sent.at(-1).value,"Mock Manual");
  await r.callbacks.port({op:"execute",id,account:id});
  assert.equal(r.sent.length,1);
  r.links[0].emit({...frame({...signal(),_manual:true}),mode:"Mock Manual",wall:Date.now()});
  await r.callbacks.port({op:"execute",id,account:id});
  assert.equal(r.sent.at(-1).op,"execute");
  await r.callbacks.port({op:"ack",id});
  await r.callbacks.port({op:"ticket",account:"REAL"});
  assert.equal(r.sent.length,2);
  assert.equal((await r.call(req("lock"))).locked,true);
  assert.equal(r.sent.at(-1).op,"stop");
  await r.callbacks.port({op:"mode",value:"Mock Automatic"});
  assert.equal(r.sent.length,3);
  const other=harness(a,session);
  assert.equal((await other.call(req("read"))).locked,true);
  other.connect();
  await other.callbacks.port({op:"connect",key:"Y".repeat(43)+"="});
  assert.equal(other.links.length,0);
  assert.equal((await other.call(req("unlock"))).locked,false);
  assert.equal(other.sent.length,0);
});
