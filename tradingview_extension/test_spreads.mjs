import fs from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";
const ctx=vm.createContext({Intl,Date,console});
for(const file of ["common.js","spreads.js"])vm.runInContext(fs.readFileSync(new URL(file,import.meta.url),"utf8"),ctx);
const {group,glyph}=ctx.QDeskSpreads;
function leg(id,type,strike,side,premium,extra={}){
  return {id:String(id),time:"2026-11-19T16:00:00Z",type,strike,side,premium_usd:premium,size:1000,
    contract:"SPY261120"+(type==="call"?"C":"P")+String(strike*1000).padStart(8,"0"),
    expiry:"2026-11-20",dte:1,spot:735,condition:"spread",side_checked:true,...extra};
}
for(const [type,buyStrike,sellStrike,buyPremium,sellPremium,name,direction,fill,color] of [
  ["call",730,735,400000,200000,"call debit","bullish",true,"#00864f"],
  ["call",735,730,200000,400000,"call credit","bearish",false,"#c73145"],
  ["put",735,730,400000,200000,"put debit","bearish",true,"#c73145"],
  ["put",730,735,200000,400000,"put credit","bullish",false,"#00864f"]
]){
  const legs=[leg(1,type,buyStrike,"bought",buyPremium),leg(2,type,sellStrike,"sold",sellPremium)];
  const [result]=group(legs,true,500000);
  assert(result&&result.legs.length===2);
  assert.equal(result.label,"Possible "+name);assert.equal(result.direction,direction);
  assert.equal(result.net_premium_usd,200000);assert.equal(result.premium_usd,600000);
  assert.equal(glyph(result).color,color);assert.equal(glyph(result).fill,fill);assert(glyph(result).dotted);
  assert.equal(group(legs,false,100000).length,2);
}
const pair=[leg(1,"call",730,"bought",400000),leg(2,"call",735,"sold",200000)];
for(const field of [{side:"mid"},{side_checked:false},{premium_usd:600000},{strike:730}]){
  const [unknown]=group([pair[0],{...pair[1],...field}],true,100000);
  assert.equal(unknown.direction,null);assert.equal(glyph(unknown).color,"#717c89");
}
const timeOnly=group(pair.map(l=>({...l,spot:null})),true,500000);
assert.equal(timeOnly.length,1);
assert.equal(timeOnly[0].spot,null);
assert.equal(timeOnly[0].direction,"bullish");
const untagged=pair.map(l=>({...l,condition:null}));
assert.equal(group(untagged,true,100000).length,2,"visual overlap alone cannot create a spread");
assert.equal(group([pair[0],{...pair[1],time:"2026-11-19T16:00:01Z"}],true,100000).length,2);
assert.equal(group(pair.map(l=>({...l,incomplete_sample:true})),true,100000).length,2);
const condor=[...pair,leg(3,"put",730,"bought",200000),leg(4,"put",735,"sold",400000)];
const [neutral]=group(condor,true,100000);
assert.equal(neutral.legs.length,4);assert.equal(neutral.direction,null);
assert.equal(glyph(pair[0]).color,"#717c89","a tagged isolated leg stays neutral");
const small=leg(2,"call",735,"sold",50000);
const [smallLeg]=group([pair[0],small],true,100000);
assert.equal(smallLeg.legs.length,2,"display threshold is applied after grouping");
console.log("Passed four vertical structures, net/gross premiums, unclear sides, complex packages, missing legs and overlap safeguards.");
