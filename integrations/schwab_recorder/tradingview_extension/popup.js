const ids=["apiKey","symbol","dte","expiry","minPremium","maxStrikes","dailyCallBudget"];
const el=id=>document.getElementById(id);
for(const [days,text] of QDesk.scopes){
  const o=document.createElement("option");
  o.value=days===null?"all":String(days);o.textContent=text;el("dte").append(o);
}
const exactOption=document.createElement("option");exactOption.value="exact";exactOption.textContent="Specific expiry…";el("dte").append(exactOption);
const defaults={apiKey:"",symbol:"SPY",dte:0,expiry:null,minPremium:100000,maxStrikes:4,dailyCallBudget:8000};
function fill(id,value){
  if(id==="expiry"){
    el("expiry").value=value??"";
    if(QDesk.validExpiry(value))el("dte").value="exact";
    el("exactWrap").hidden=el("dte").value!=="exact";return;
  }
  el(id).value=id==="dte"&&value===null?"all":String(value??defaults[id]);
}
const edited=new Set();
el("dte").addEventListener("change",()=>{
  el("exactWrap").hidden=el("dte").value!=="exact";edited.add("dte");edited.add("expiry");
});
for(const id of ids)el(id).addEventListener("input",()=>edited.add(id));
chrome.storage.local.get(ids).then(settings=>{
  for(const id of ids)if(!edited.has(id))fill(id,Object.hasOwn(settings,id)?settings[id]:defaults[id]);
});
chrome.storage.onChanged.addListener(async(changes,area)=>{
  if(area!=="local")return;
  for(const id of ids)if(!["dte","expiry"].includes(id)&&id in changes&&!edited.has(id))fill(id,changes[id].newValue);
  if(("dte" in changes||"expiry" in changes)&&!edited.has("dte")&&!edited.has("expiry")){
    const values=await chrome.storage.local.get(["dte","expiry"]);
    if(!edited.has("dte")&&!edited.has("expiry")){
      fill("dte",values.dte===undefined?0:values.dte);fill("expiry",values.expiry);
    }
  }
});
el("save").addEventListener("click",async()=>{
  const symbol=el("symbol").value.trim().toUpperCase(),minPremium=Number(el("minPremium").value);
  const maxStrikes=Number(el("maxStrikes").value),dte=["all","exact"].includes(el("dte").value)?null:Number(el("dte").value);
  const dailyCallBudget=Number(el("dailyCallBudget").value);
  const expiry=el("dte").value==="exact"?el("expiry").value:null;
  if(!Number.isSafeInteger(dailyCallBudget)||dailyCallBudget<100||dailyCallBudget>50000||(el("dte").value==="exact"&&!QDesk.validExpiry(expiry))||!QDesk.validSymbol(symbol)||!QDesk.validFilters(dte,minPremium)||!Number.isInteger(maxStrikes)||maxStrikes<0||maxStrikes>8){
    el("status").textContent="Check the symbol, premium ($25,000 minimum), expiry and strikes.";return;
  }
  try{
    const values={apiKey:el("apiKey").value.trim(),symbol,dte,expiry,minPremium,maxStrikes,dailyCallBudget};
    // Avoid overwriting filters concurrently changed on the chart while this popup was open.
    const changes=Object.fromEntries([...edited].map(id=>[id,values[id]]));
    if(Object.keys(changes).length)await chrome.storage.local.set(changes);
    edited.clear();
    el("status").textContent="Saved. Defaults apply to new chart profiles.";
  }catch{el("status").textContent="Could not save. Reopen the popup and try again.";}
});
