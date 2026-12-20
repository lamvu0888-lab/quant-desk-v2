import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import "./common.js";
import "./research.js";
import "./spreads.js";
import "./chart_layers.js";

const now=Date.parse("2026-12-11T15:11:10Z"), at=(age=0)=>new Date(now-age*1000).toISOString();
const {priceAt, dealer, pressure, disagreement, digest}=QDeskResearch;
const quote={symbol:"SPX",price:7101,time:at(14),received_at:at(13)};
const row={symbol:"SPX",time:at(10),expiry:"2026-12-11",id:1,contract:"SPXW261211C07100000",
  type:"call",side:"bought",strike:7100,premium_usd:150000,mid_price:15,size:100};
assert.equal(priceAt("SPX",[],now)(row),null);
assert.equal(priceAt("SPX",[quote],now)(row).spot,7101);
for(const bad of [{symbol:"SPY"},{stale:true},{delayed:true},{time:at(16)},{received_at:at(9)},
                  {time:at(9)},{price:null},{received_at:""},{time:"2026-12-11T15:10:56"}]){
  assert.equal(priceAt("SPX",[{...quote,...bad}],now)(row),null);
}
assert.equal(priceAt("SPX",[quote,{...quote,price:7099}],now)(row),null);
const packet=data=>({data,received_at:at(2)});
const data={symbol:"SPX",view:"strikes",time:at(10),spot_at:at(14),date:"2026-12-11",
  spot:7101,total:-1200000,unit:"usd_per_1pct_move",levels:{call_wall:7110,put_wall:7100,flip:7101.2},
  rows:[{strike:7100,net:-3200000},{strike:7110,net:2000000}]};
const prior=dealer(packet({...data,time:at(40),spot_at:at(41),levels:{...data.levels,call_wall:7120}}),now);
const valid=dealer(packet(data),now,prior);
assert.deepEqual(valid.changes,["Call 7120 → 7110"]);
assert.deepEqual(dealer(packet(data),now,valid),valid);
for(const bad of [{symbol:"SPY"},{unit:"shares"},{date:"2026-12-10"},{view:"timeline"},{delay_minutes:15},
                  {time:at(1)},{spot_at:at(-1)},{spot_at:null},{time:at(80)},{total:NaN}]){
  assert.equal(dealer(packet({...data,...bad}),now),null);
}
assert.equal(dealer({...packet(data),meta:{stale:true}},now),null);
assert.equal(dealer({...packet(data),received_at:at(-2)},now),null);
assert.equal(dealer({...packet(data),qd_error:"cached"},now),null);
assert.equal(dealer(packet(data),now+62000),null);
const bins=[1,2,6].map((n,i)=>({time:at(190-i*60),net_premium_usd:n*1000}));
const p=pressure(packet([...bins,{time:at(10),net_premium_usd:1e7}]),now);
assert.equal(p.net,9000);
assert.equal(p.acceleration,3000);
for(const invalid of [bins.slice(1),bins.concat(bins[0]),bins.map(b=>({...b,net_premium_usd:null}))]){
  assert.equal(pressure(packet(invalid),now),null);
}
assert.equal(pressure({...packet(bins),received_at:at(20)},now),null);
const cvd={source:"/ES",symbol:"SPX",available:true,last_trade:now/1000-2,scope:"full",mode:"estimated",
  points:[0,1,2,3].map(n=>({t:now/1000-250+n*60,value:-n,epoch:1}))};
assert(disagreement(p,cvd,"SPX",now));
for(const invalid of [{source:"/NQ"},{symbol:"SPY"},{historical:true},{scope:"3m"},{available:false},
                      {last_trade:now/1000-17},{points:cvd.points.slice(1)}]){
  assert(!disagreement(p,{...cvd,...invalid},"SPX",now));
}
assert.equal(digest(packet({time:at(-1),summary:"no"}),now),null);
assert.equal(digest(packet({time:at(2600),summary:"older"}),now).historical,true);

const files=new URL("./",import.meta.url);
const registered={}, calls=[];
let settings={feedMode:"shared",apiKey:"fixture",symbol:"SPX",dte:0,minPremium:100000,maxStrikes:4};
let token="local-test";
const chrome={storage:{local:{get:async()=>settings,set:async v=>Object.assign(settings,v)},
  session:{get:async()=>({gatewayToken:token})},onChanged:{addListener:fn=>registered.changed=fn}},
  runtime:{onMessage:{addListener:fn=>registered.message=fn}}};
let gateway={symbol:"SPX",dealer:packet(data),flow:packet([row,{...row,id:2,time:at(25)}]),
  quotes:[quote],timeline:packet(bins),insights:packet({summary:"cached digest",time:at(40)})};
gateway.flow.meta={incomplete_sample:true};
const fetch=async(url,opts)=>{
  calls.push({url:url.href,headers:opts.headers});
  const direct=url.hostname==="tradytics.com";
  if(!direct && gateway===null)throw Error("Unavailable");
  const json=direct ? (url.pathname.endsWith("0dte") ? packet(data) : packet([row])) : gateway;
  return {ok:true,json:async()=>json};
};
class TestDate extends Date{
  constructor(...args){super(...(args.length?args:[now]));}
  static now(){return now;}
}
const ctx=vm.createContext({chrome,Intl,AbortSignal,fetch,URL,Date:TestDate,AbortController,setTimeout,clearTimeout});
const run=f=>vm.runInContext(fs.readFileSync(new URL(f,files),"utf8"),ctx);
ctx.importScripts=(...files)=>files.forEach(run);
run("background.js");
const snapshot=()=>new Promise(resolve=>registered.message({type:"GET_SNAPSHOT",force:true},null,resolve));
const [shared,again]=await Promise.all([snapshot(),snapshot()]);
assert.equal(shared.ok,true,shared.error);
assert.equal(calls.length,1);
assert.equal(calls[0].url,"http://127.0.0.1:8767/v1/snapshot?symbol=SPX");
assert.equal(calls[0].headers.Authorization,"Bearer local-test");
assert(!/local-test|fixture/.test(JSON.stringify(shared)));
assert.equal(again.data.levels.length,3);
// ICU versions can retain or omit trailing zeroes in compact currency.
assert.match(shared.data.levels[0].label,/\+\$2(?:\.0{1,2})?M$/);
assert.equal(shared.data.orders[0].spot,7101);
assert.equal(shared.data.orders[0].mid,15);
assert.equal(shared.data.orders[1].spot,null);
assert(shared.data.errors.some(message=>message.startsWith("Partial options tape")));
assert.equal(shared.data.pressure.net,9000);
assert.equal(shared.data.digest.summary,"cached digest");
gateway.symbol="QQQ";
assert.equal((await snapshot()).ok,false);
gateway=null;
assert.equal((await snapshot()).ok,false);
token="";
assert.equal((await snapshot()).ok,false);
assert(calls.every(c=>!c.url.includes("tradytics.com")));
settings.feedMode="fast";
registered.changed({feedMode:{}},"local");
calls.length=0;
assert.equal((await snapshot()).data.dealer.total,-1200000);
assert.equal(calls.length,2);
assert(calls.some(c=>c.url.includes("/options/exposure/0dte?symbol=SPX&view=strikes")));
assert(!calls.some(c=>c.headers?.Authorization));

// Draw a real price marker and an independent time-only print. Never add time-only orders to price cells.
class FakeNode {
  style={setProperty(){}};
  setAttribute(){}
  append(){}
  prepend(){}
  replaceChildren(){}
  getContext(){return {setTransform(){},clearRect(){},fillRect(){}};}
}
globalThis.document={createElement:()=>new FakeNode(),createElementNS:()=>new FakeNode(),documentElement:new FakeNode()};
globalThis.window={devicePixelRatio:1};
const chart=QDeskChart.create();
const axis={seconds:60,bars:[[now/1000-70,0,120],[now/1000-10,121,242]]};
const map={chartRect:{left:0,top:0,height:300,width:250},at:price=>price-7000};
const report=chart.draw(map,axis,{...shared.data,levels:[]}, "flow",null,0,true,65,50);
assert.equal(report.prints,2);
assert.equal(report.timeOnly,1);
assert.equal(report.cells,1);
assert.equal(chart.near(90,15)[0].item.id,"2");
assert.equal(chart.near(121,101)[0].item.id,"1");
console.log("Passed shared-cache isolation, dealer freshness and migration, cash alignment, preview, flow, CVD, digest, and chart coordinates.");

// Validate popup wiring without Chromium, a Schwab recorder, keys or a network.
const markup=fs.readFileSync(new URL("popup.html",files),"utf8");
const nodes=Object.fromEntries([...markup.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,{
  value:"",addEventListener(event,callback){this[event]=callback;},append(){}
}]));
const saved={},session={},messages=[];
const store=state=>({get:async()=>state,set:async v=>Object.assign(state,v),remove:async k=>delete state[k]});
const popup=vm.createContext({
  document:{getElementById:id=>nodes[id],createElement:()=>({})},
  chrome:{storage:{local:store(saved),session:store(session),onChanged:{addListener(){}}},
    runtime:{id:"extension-id",sendMessage:async msg=>{messages.push(msg.type);return {ok:true};}}},QDesk
});
vm.runInContext(fs.readFileSync(new URL("popup.js",files),"utf8"),popup);
await new Promise(resolve=>setImmediate(resolve));
nodes.feedMode.value="shared";
nodes.feedMode.change();
nodes.feedMode.input();
assert(nodes.direct.hidden && !nodes.gateway.hidden);
nodes.gatewayToken.value="bad";
await nodes.save.click();
assert(!session.gatewayToken);
nodes.gatewayToken.value="X".repeat(32);
await nodes.save.click();
assert.equal(saved.feedMode,"shared");
assert.equal(session.gatewayToken,"X".repeat(32));
assert(!saved.gatewayToken && !nodes.gatewayToken.value);
nodes.feedMode.value="direct";
nodes.feedMode.change();
nodes.feedMode.input();
await nodes.save.click();
assert.equal(saved.feedMode,"direct");
assert(!session.gatewayToken);
assert.equal(nodes.morningId.textContent,"extension-id");
assert.equal(nodes.morningEnabled.checked,false);
assert(!Object.hasOwn(saved,"morningEnabled"));
await nodes.morningPair.onclick({currentTarget:nodes.morningPair});
await nodes.morningDry.onclick({currentTarget:nodes.morningDry});
await nodes.morningAll.onclick({currentTarget:nodes.morningAll});
assert.deepEqual(messages,["QD_MORNING_PAIR","QD_MORNING_TEST","QD_MORNING_TEST_ALL"]);
assert(!Object.hasOwn(saved,"morningEnabled"));
nodes.morningEnabled.checked=true;
await nodes.morningEnabled.change();
assert.equal(saved.morningEnabled,true);
nodes.morningEnabled.checked=false;
await nodes.morningEnabled.change();
assert.equal(saved.morningEnabled,false);
console.log("Passed popup validation, source switching and session-only token checks.");
