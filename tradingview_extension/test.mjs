import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const registered={};
let settings={apiKey:"test-key",symbol:"SPY",dte:0,minPremium:100000,maxStrikes:2};
const calls=[];
const response=(data,meta={as_of:"2026-11-18T15:30:00Z"})=>({ok:true,json:async()=>({data,meta})});
const chrome={
  storage:{local:{get:async()=>settings,set:async values=>Object.assign(settings,values)},
    onChanged:{addListener:fn=>registered.changed=fn}},
  runtime:{onMessage:{addListener:fn=>registered.message=fn}}
};
const fetch=async url=>{
  const u=new URL(url);calls.push(u);
  if(u.pathname.endsWith("/options/exposure"))return response({symbol:"SPY",greek:"gamma",time:"2026-11-18T15:29:00Z",
    spot:600,levels:{call_wall:605,put_wall:595,flip:600,max_pain:null},
    rows:[{strike:601,net:1000000},{strike:604,net:-800000},{strike:700,net:90000000}]});
  if(u.pathname.endsWith("/darkpool/levels"))return response([{price:599.5,notional_usd:5000000}]);
  if(u.pathname.endsWith("/options/flow"))return response([
    {id:1,symbol:"SPY",time:"2026-11-18T15:28:00Z",expiry:"2026-11-18",strike:600,size:400,price:6.25,spot:600.2,type:"call",side:"bought",premium_usd:250000},
    {id:2,symbol:"SPY",time:"2026-11-18T15:27:00Z",type:"put",premium_usd:300000},
    {id:3,symbol:"QQQ",time:"2026-11-18T15:26:00Z",spot:600,type:"call",premium_usd:500000}
  ]);
  throw Error("Unexpected URL");
};
const context=vm.createContext({chrome,Intl,AbortSignal,fetch,URL,Date,Number,Object,Math,Promise,Set,Map,String,Boolean,
  AbortController,setTimeout,clearTimeout});
const runFile=file=>vm.runInContext(fs.readFileSync(new URL(file,import.meta.url),"utf8"),context);
context.importScripts=(...files)=>files.forEach(runFile);
runFile("./background.js");
const result=await new Promise(resolve=>registered.message({type:"GET_SNAPSHOT"},null,resolve));
assert.equal(result.ok,true);
assert.equal(result.data.levels.length,6);
assert.equal(result.data.orders.length,2);
assert.equal(result.data.orders[1].spot,null);
assert(calls.every(u=>u.hostname==="tradytics.com"&&u.searchParams.get("apiKey")==="test-key"));
assert(!JSON.stringify(result.data).includes("test-key"));
assert.equal(result.data.orders[0].size,400);
assert.equal(result.data.orders[0].dte,0);
assert.equal(calls.find(u=>u.pathname.endsWith("/flow")).searchParams.get("dte"),"0");
for(const [type,side,color,filled] of [
  ["call","bought","#00864f",true], ["put","sold","#00864f",false],
  ["put","bought","#c73145",true], ["call","sold","#c73145",false]]){
  const g=context.QDesk.glyph(type,side);
  assert.equal(g.color,color);assert.equal(g.fill,filled);assert.equal(g.dotted,false);
}
assert.equal(context.QDesk.glyph("put","mid").dotted,true);
assert.equal(context.QDesk.printDte("2026-11-18T01:00:00Z","2026-11-18"),1);
assert.equal(context.QDesk.validExpiry("2026-02-30"),false);
const request=msg=>new Promise(resolve=>registered.message(msg,null,resolve));
settings={...settings,dte:null,expiry:"2026-11-18"};
registered.changed({dte:{},expiry:{}},"local");calls.length=0;
const exact=await request({type:"GET_SNAPSHOT"});
assert.equal(exact.data.orders.length,1);
assert(calls.filter(u=>u.pathname.includes("/options/")).every(u=>!u.searchParams.has("dte")&&u.searchParams.get("expiry")==="2026-11-18"));
const invalid=await request({type:"GET_DEPTH",symbol:"XSP",from:1,to:10});
assert.equal(invalid.ok,false);
assert(!calls.some(u=>u.hostname==="127.0.0.1"));
settings={...settings,apiKey:""};
assert.equal((await request({type:"GET_SNAPSHOT"})).data.symbol,"SPY");
console.log("Passed: normalization, all bubble styles, ET dates, exact expiry, requested API scopes and index isolation.");
