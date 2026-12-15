const ids=["feedMode","apiKey","symbol","dte","expiry","minPremium","maxStrikes","dailyCallBudget"];
const el=id=>document.getElementById(id);
for(const [days,text] of QDesk.scopes){
  const o=document.createElement("option");
  o.value=days===null?"all":String(days);o.textContent=text;el("dte").append(o);
}
const exactOption=document.createElement("option");exactOption.value="exact";exactOption.textContent="Specific expiry…";el("dte").append(exactOption);
const defaults={feedMode:"direct",apiKey:"",symbol:"SPY",dte:0,expiry:null,minPremium:100000,maxStrikes:4,dailyCallBudget:8000};
function showSource(){
  const shared = el("feedMode").value === "shared";
  el("gateway").hidden = !shared;
  el("direct").hidden = shared;
}
el("feedMode").addEventListener("change",showSource);
chrome.storage.session.get("gatewayToken").then(({gatewayToken})=>{
  if (gatewayToken) el("gatewayToken").placeholder="Configured for this session";
});
function fill(id,value){
  if(id==="expiry"){
    el("expiry").value=value??"";
    if(QDesk.validExpiry(value))el("dte").value="exact";
    el("exactWrap").hidden=el("dte").value!=="exact";return;
  }
  el(id).value=id==="dte"&&value===null?"all":String(value??defaults[id]);
  if(id==="feedMode")showSource();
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
    const feedMode=el("feedMode").value;
    const gatewayToken=el("gatewayToken").value.trim();
    if (feedMode==="shared" && gatewayToken) {
      if (/^tdy_|^sk-/i.test(gatewayToken) || !/^[!-~]{32,}$/.test(gatewayToken)) {
        el("status").textContent="Use the private cache token with at least 32 printable characters and no spaces.";return;
      }
      await chrome.storage.session.set({gatewayToken});
      el("gatewayToken").value="";
      el("gatewayToken").placeholder="Configured for this session";
    }
    if (feedMode==="shared" && !(await chrome.storage.session.get("gatewayToken")).gatewayToken) {
      el("status").textContent="Enter your private cache session token.";return;
    }
    const values={feedMode,apiKey:el("apiKey").value.trim(),symbol,dte,expiry,minPremium,maxStrikes,dailyCallBudget};
    // Avoid overwriting filters concurrently changed on the chart while this popup was open.
    const changes=Object.fromEntries([...edited].map(id=>[id,values[id]]));
    if(Object.keys(changes).length)await chrome.storage.local.set(changes);
    if(feedMode!=="shared")await chrome.storage.session.remove("gatewayToken");
    edited.clear();
    el("status").textContent="Saved. Defaults apply to new chart profiles.";
  }catch{el("status").textContent="Could not save. Reopen the popup and try again.";}
});

// Keep schedule consent independent of the chart settings form.
(() => {
  const toggle=el("morningEnabled"), pair=el("morningPairResult");
  el("morningId").textContent=chrome.runtime.id;
  const stamp=new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",month:"short",day:"numeric",
    hour:"numeric",minute:"2-digit"});
  function display(key,value) {
    if (key==="morningEnabled") {
      toggle.checked=value===true;
      el("morningMode").textContent=toggle.checked?"On":"Off";
    } else {
      const label=key==="morningReport" ? "morningState" : "morningTest";
      el(label).textContent=value?.message ? stamp.format(value.at)+" ET · "+value.message : "";
    }
  }
  const keys=["morningEnabled","morningReport","morningTest"];
  chrome.storage.local.get(keys).then(items=>{
    keys.forEach(key=>display(key,items[key]));
    toggle.disabled=false;
  }).catch(()=>{pair.textContent="Reopen the popup to check morning settings.";});
  chrome.storage.onChanged.addListener((changes,area)=>{
    if (area==="local") for (const key of keys) if (key in changes) display(key,changes[key].newValue);
  });
  toggle.addEventListener("change",async()=>{
    const chosen=toggle.checked;
    toggle.disabled=true;
    try { await chrome.storage.local.set({morningEnabled:chosen}); }
    catch { display("morningEnabled",!chosen); pair.textContent="Could not save the morning schedule."; }
    finally { toggle.disabled=false; }
  });
  async function check(button,type) {
    button.disabled=true;
    pair.textContent="Checking…";
    try {
      const response=await chrome.runtime.sendMessage({type});
      pair.textContent=type==="QD_MORNING_PAIR"
        ? (response?.ok ? "Host paired. The exchange calendar controls collection." : response?.message || "Check the host installation.")
        : (response?.ok ? "Testing charts locally…" : response?.message || "A chart check is already in progress.");
    } catch { pair.textContent="Check the extension and reopen this popup."; }
    finally { button.disabled=false; }
  }
  el("morningPair").onclick=e=>check(e.currentTarget,"QD_MORNING_PAIR");
  el("morningDry").onclick=e=>check(e.currentTarget,"QD_MORNING_TEST");
  el("morningAll").onclick=e=>check(e.currentTarget,"QD_MORNING_TEST_ALL");
})();
