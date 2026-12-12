import assert from "node:assert/strict";
import "./common.js";
function storage(){
  const data={};
  return {get:async keys=>{
    if(keys==null)return {...data};
    return Object.fromEntries((Array.isArray(keys)?keys:[keys]).filter(k=>k in data).map(k=>[k,data[k]]));
  },set:async values=>Object.assign(data,values),remove:async keys=>(Array.isArray(keys)?keys:[keys]).forEach(k=>delete data[k])};
}
globalThis.chrome={storage:{local:storage(),session:storage()}};
await import("./view_settings.js");
const profile=await QDeskViews.get(1,"SPX");
await QDeskViews.save(1,"SPX",{minPremium:350000,cvdScope:"overnight",cvdSource:"/MES"});
assert.equal((await QDeskViews.get(1,"QQQ")).cvdScope,"full");
assert.notEqual((await QDeskViews.get(2,"SPX",profile.chartProfileId)).chartProfileId,profile.chartProfileId);
chrome.storage.session=storage();
const restored=await QDeskViews.get(77,"SPX",profile.chartProfileId);
assert.equal(restored.minPremium,350000);
assert.equal(restored.cvdScope,"overnight");
assert.equal(restored.cvdSource,"/MES");
const points=[0,1,2,3].map(i=>({t:i*60,value:i*10,epoch:1}));
assert.equal(QDesk.completedDelta(points,240),30);
points[3].epoch=2;
assert.equal(QDesk.completedDelta(points,240),null);
console.log("Restored tab, ticker isolation, duplicated tab and rolling gap checks passed.");
