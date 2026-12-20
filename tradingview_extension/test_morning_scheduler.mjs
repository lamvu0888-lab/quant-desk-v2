// Isolated Chromium API mocks. Never contact the host, TradingView or OpenAI.
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import {setImmediate as tick} from "node:timers/promises";

const read=name=>fs.readFileSync(new URL(name,import.meta.url),"utf8");
const manifest=JSON.parse(read("manifest.json"));
assert.equal(manifest.version,"0.5.1");
assert.deepEqual(manifest.permissions,["storage","alarms","nativeMessaging"]);
assert(!manifest.host_permissions.includes("<all_urls>"));
assert(manifest.content_scripts.some(s=>s.js.includes("morning_canvas.js") && !s.all_frames && s.world!=="MAIN"));
assert(read("background.js").includes('"morning_scheduler.js"'));
for (const f of ["content.js","axis_capture.js"]) {
  vm.runInNewContext(read(f),{URL,location:{href:"https://www.tradingview.com/chart/?qd_morning=1"}});
}

const days=["SPX","SPY","QQQ"];
const intervals=["5","10","15","60","120","240","1D"];
const sample=interval=>"data:image/jpeg;base64,"+Buffer.from([255,216,255,intervals.indexOf(interval),255,217]).toString("base64");
const goodTime="2026-12-15T13:45:00Z";

function browser(options={}) {
  let time=Date.parse(options.start||goodTime);
  const listeners={}, events=k=>({addListener:fn=>{listeners[k]=fn;}});
  const storage={morningEnabled:!options.off};
  const history=[], submissions=[], host=[], captured=[], removed=[], windows=[], navigated=[], alarms=[];
  const runtimeID="self", url="chrome-extension://self/";
  const win=97, id=147;
  let tab, nextTimer=0;
  class FakeDate extends Date {
    constructor(...args) { super(...(args.length ? args : [time])); }
    static now(){return time;}
  }
  const chrome={
    alarms:{create:async(name,params)=>{alarms.push([name,params.when]);},clear:async name=>alarms.push([name,null]),
      onAlarm:events("alarm")},
    runtime:{id:runtimeID,getURL:path=>url+path,onMessage:events("message"),onInstalled:events("installed"),onStartup:events("startup"),
      async sendNativeMessage(name,payload) {
        assert.equal(name,"com.quantdesk.morning");
        host.push(payload.action);
        if (payload.action==="status") {
          if (options.failed) throw Error("Private credential text");
          return {ok:true,session:options.session||"2026-12-15",eligible:!options.closed,received:options.received||[]};
        }
        assert.equal(payload.action,"submit");
        submissions.push(JSON.parse(JSON.stringify(payload)));
        return {ok:!options.reject,received:[payload.symbol.split(":")[1]]};
      }},
    storage:{local:{get:async key=>({[key]:storage[key]}),set:async changes=>{
      assert(!JSON.stringify(changes).includes("base64"));
      Object.assign(storage,changes);
      history.push(changes);
    }},onChanged:events("change")},
    windows:{create:async config=>{
      windows.push(config);
      tab={id,windowId:win,status:"complete",url:config.url,active:true};
      return {id:win,tabs:[tab]};
    }},
    tabs:{
      query:async opts=>{
        assert.equal(opts.windowId,win);
        return options.newTab && captured.length ? [tab,{id:id+1}] : [tab];
      },
      update:async (target,{url})=>{assert.equal(target,id);navigated.push(url);tab.url=url;},
      sendMessage:async (target,req,opts)=>{
        const query=new URL(tab.url);
        assert.equal(target,id);
        assert.equal(opts.frameId,0);
        assert.equal(query.origin,"https://www.tradingview.com");
        assert.equal(query.pathname,"/chart/");
        assert.equal(query.searchParams.get("qd_morning"),"1");
        assert.equal(query.searchParams.get("symbol"),req.symbol);
        assert.equal(query.searchParams.get("interval"),req.interval);
        assert.equal(req.type,"QD_MORNING_CAPTURE");
        assert.equal(req.session,"2026-12-15");
        captured.push(req);
        if (options.interrupt && captured.length===1) {
          time=Date.parse(goodTime);
          listeners.alarm({name:"qd.morning"});
        }
        if (options.redirect) tab.url=options.redirect;
        if (options.cancel) {
          storage.morningEnabled=false;
          listeners.change({morningEnabled:{newValue:false}},"local");
        }
        if (options.failure && (!options.once || captured.length===1)) return {ok:false,reason:options.failure};
        if (options.late) time=Date.parse("2026-12-15T13:59:45Z");
        const source=options.venue ? options.venue(req) : req.symbol;
        return {ok:true,source,image:options.image||sample(req.interval),capturedAt:new FakeDate(time-(options.stale?60000:0)).toISOString()};
      },
      remove:async target=>removed.push(target)
    }
  };
  const env=vm.createContext({chrome,Date:FakeDate,Intl,URL,clearTimeout:()=>{},setTimeout:(fn,ms)=>{
    if (ms===1200) { time+=ms;queueMicrotask(fn); }
    return ++nextTimer;
  }});
  vm.runInContext(read("morning_scheduler.js"),env);
  const fire=async event=>{listeners[event]({name:"qd.morning"}); await tick();};
  const message=async (type,source=url+"popup.html")=>{
    let answer;
    listeners.message({type},{id:runtimeID,url:source},value=>{answer=value;});
    await tick();
    return answer;
  };
  return {fire,message,storage,history,submissions,host,captured,removed,windows,navigated,alarms,listeners};
}

const good=browser();
good.listeners.startup();
await good.fire("alarm");
assert.equal(good.windows.length,1);
assert.equal(good.windows[0].type,"popup");
assert.equal(good.navigated.length,20);
assert.equal(good.captured.length,21);
assert.deepEqual(good.removed,[147]);
assert.deepEqual(good.host,["status","submit","submit","submit"]);
assert.deepEqual(good.submissions.map(s=>s.symbol),["SPREADEX:SPX","AMEX:SPY","NASDAQ:QQQ"]);
for (const batch of good.submissions) {
  assert.deepEqual(batch.frames.map(f=>f.interval),intervals);
  assert(batch.frames.every(f=>f.image===sample(f.interval) && f.captured_at.endsWith("Z")));
}
await good.fire("alarm");
assert.equal(good.windows.length,1);
assert.equal(good.storage.morningReport.done,true);
assert.match(good.storage.morningReport.message,/3\/3/);

const cboe=browser({venue:req=>req.symbol.endsWith("SPX") ? req.symbol : "BATS:"+req.symbol.split(":")[1]});
await cboe.fire("alarm");
assert.deepEqual(cboe.submissions.map(s=>s.symbol),["SPREADEX:SPX","BATS:SPY","BATS:QQQ"]);
const mixed=browser({venue:req=>req.interval==="10" ? "BATS:"+req.symbol.split(":")[1] : req.symbol});
await mixed.fire("alarm");
assert.deepEqual(mixed.submissions,[]);
const off=browser({off:true});
await off.fire("installed");
assert.equal(off.alarms[0][1],null);
assert.deepEqual(off.host,[]);
assert.equal(await off.message("QD_MORNING_TEST","https://www.tradingview.com/chart/"),undefined);
assert.equal(off.windows.length,0);
assert((await off.message("QD_MORNING_TEST")).ok);
assert.equal(off.captured.length,1);
assert.deepEqual(off.host,[]);
assert.match(off.storage.morningTest.message,/locally/);
assert((await off.message("QD_MORNING_PAIR")).ok);
assert.deepEqual(off.host,["status"]);
assert(!(await off.message("QD_MORNING_TEST_ALL")).ok);

const outside="2026-12-15T14:30Z";
for (const options of [{},{newTab:true},{redirect:"https://example.org/"},{image:sample("5")}]) {
  const b=browser({off:true,start:outside,...options});
  assert.equal(await b.message("QD_MORNING_TEST_ALL","https://www.tradingview.com/chart/"),undefined);
  assert.equal(b.windows.length,0);
  assert((await b.message("QD_MORNING_TEST_ALL")).ok);
  assert.deepEqual(b.host,[]);
  assert.deepEqual(b.submissions,[]);
  assert.equal(b.storage.morningEnabled,false);
  assert.equal(b.storage.morningReport,undefined);
  if (options.newTab || options.redirect) {
    assert.equal(b.captured.length,1);
    assert.deepEqual(b.removed,[]);
    assert.deepEqual(b.navigated,[]);
    assert.match(b.storage.morningTest.message,/changed or closed/);
  } else {
    assert.equal(b.captured.length,21);
    assert.match(b.storage.morningTest.message,options.image?/3\/21.*same image/:/21\/21.*locally/);
  }
}
const collision=browser({start:"2026-12-15T13:44Z",interrupt:true});
assert((await collision.message("QD_MORNING_TEST_ALL")).ok);
assert.match(collision.storage.morningTest.message,/priority/);
assert.equal(collision.windows.length,2);
assert.equal(collision.captured.length,22);
assert.equal(collision.submissions.length,3);
assert.match(collision.storage.morningReport.message,/3\/3/);

for (const [start,goal] of [
  ["2026-03-06T15:00Z","2026-03-09T12:45Z"],
  ["2026-10-31T14:34Z","2026-11-02T13:45Z"],
  ["2026-12-15T13:44Z","2026-12-15T13:45Z"],
  ["2026-12-15T13:59:45Z","2026-12-16T13:45Z"]
]) {
  const b=browser({start});
  await b.fire("startup");
  assert.equal(b.alarms[0][1],Date.parse(goal));
  assert.deepEqual(b.host,[]);
}

for (const options of [{closed:true},{failed:true},{session:"2026-12-14"},{received:days}]) {
  const b=browser(options);
  await b.fire("alarm");
  assert.deepEqual(b.windows,[]);
  assert(!JSON.stringify(b.storage).includes("credential"));
}
const partial=browser({received:["SPY"],failure:"not_ready",once:true});
await partial.fire("alarm");
assert.equal(partial.captured.length,15);
assert.deepEqual(partial.submissions.map(s=>s.symbol),["SPREADEX:SPX","NASDAQ:QQQ"]);

for (const options of [{cancel:true},{late:true},{stale:true},{failure:"identity"},{failure:"blocked"},
    {failure:"empty"},{failure:"tainted"},{image:"data:image/png;base64,/9j/2Q=="},{image:sample("5")+"A".repeat(305000)},
    {image:sample("5")},
    {redirect:"https://www.tradingview.com/chart/?symbol=AMEX%3ASPY&interval=5&qd_morning=1"},
    {redirect:"https://example.org/"}]) {
  const b=browser(options);
  await b.fire("alarm");
  assert.equal(b.submissions.length,0);
  assert(b.captured.length<=63);
  if (options.redirect) assert.equal(b.removed.length,0);
  if (options.failure==="blocked") assert.equal(b.captured.length,1);
  if (options.failure==="identity") assert.match(b.storage.morningReport.message,/SPREADEX:SPX 5m/);
}

console.log("Morning scheduler passed opt-in, ET clock and DST, exact sources, 21 frames, pairing, test mode, duplicate and failure checks.");
