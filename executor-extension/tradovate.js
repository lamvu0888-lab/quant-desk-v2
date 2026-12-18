"use strict";
// This isolated-world function returns presence flags, never account values or page text.
function observeTradovate() {
  if (location.origin !== "https://trader.tradovate.com" || window !== window.top)
    return {status:"wrong origin"};
  const visible = el => el.getClientRects().length && el.checkVisibility({opacityProperty:true,visibilityProperty:true});
  if ([...document.querySelectorAll('input[type=password]')].some(visible)) return {status:"login required"};
  const text = document.body.innerText.slice(0,200000);
  if (!navigator.onLine || /disconnected|reconnecting|connection lost/i.test(text)) return {status:"disconnected"};
  if (/log in|sign in|session expired/i.test(text)) return {status:"login required"};
  const roots = [...new Set((text.match(/\bM(?:ES|NQ)[HMUZ]\d{1,2}\b/gi)||[]).map(x=>x.toUpperCase()))];
  const labels = [...document.querySelectorAll('button,[role=button],[aria-label],th,[role=tab],[role=columnheader],label,select')]
    .filter(visible).slice(0,2000).map(e=>(e.getAttribute("aria-label")||e.innerText||"").trim()).filter(x=>x.length<80);
  const probes = {account:/\baccount\b/i,contract:/symbol|contract|instrument/i,chart:/chart/i,
    buy:/^buy\b/i,sell:/^sell\b/i,quantity:/qty|quantity/i,market:/^market$|\bmkt\b/i,
    limit:/^limit$|\blmt\b/i,stop:/^stop$|\bstp\b/i,stopLimit:/stop.limit/i,bracket:/bracket|oco/i,
    positions:/positions?/i,working:/working/i,executions:/fills|executions/i,equity:/balance|equity/i,
    pnl:/p&l|pnl/i,connection:/connection|connected/i,disabled:/trading disabled/i,rejected:/rejected/i};
  const found = Object.keys(probes).filter(k=>labels.some(v=>probes[k].test(v)));
  if ([...document.querySelectorAll('dialog,[role=dialog]')].some(visible)) found.push("dialog");
  return {status:roots.length>1?"multiple contracts":roots.length===0?"contract missing":"visible symbol only",
    contract:roots.length===1?roots[0]:null,found,missing:Object.keys(probes).filter(k=>!found.includes(k)),
    environment:/\bsim(ulation)?\b/i.test(text)?"simulation label only":"unknown",authorized:false};
}
function bindTradovate(){
  const origin="https://trader.tradovate.com", pattern=origin+"/*";
  const el=id=>document.getElementById(id), out=el("tv-observation"), button=el("tv-read");
  let rev=0;
  const clear=()=>{rev++;out.textContent="Observation cleared. Scan again."};
  el("tv-open").onclick=()=>chrome.tabs.create({url:origin+"/"});
  if (!globalThis.chrome?.scripting) {button.disabled=true;el("tv-open").disabled=true;return}
  chrome.tabs.onUpdated.addListener((id,change)=>{if(change.status==="loading")clear()});
  chrome.tabs.onRemoved.addListener(clear);
  button.onclick=async()=>{
    const current=++rev;
    button.disabled=true;out.textContent="Checking site permission…";
    try{
      if(!await chrome.permissions.request({origins:[pattern]})){out.textContent="Permission declined.";return}
      const query=()=>chrome.tabs.query({url:pattern});
      const tabs=await query();
      if(tabs.length!==1||!tabs[0].active||new URL(tabs[0].url).origin!==origin){
        out.textContent="Make one Tradovate tab active and close other Tradovate tabs.";return;
      }
      const [frame]=await chrome.scripting.executeScript({target:{tabId:tabs[0].id},func:observeTradovate});
      const after=await query();
      if(rev!==current||after.length!==1||!after[0].active||after[0].id!==tabs[0].id||after[0].url!==tabs[0].url||frame.frameId!==0){
        clear();return;
      }
      const r=frame.result;
      out.textContent=[r.status,r.contract,r.environment,r.found&&"Visible labels: "+(r.found.join(", ")||"none"),
        r.missing&&"Unverified: "+r.missing.join(", "),"Account unverified · Orders locked"].filter(Boolean).join("\n");
      setTimeout(()=>{if(rev===current)clear()},30000);
    }catch{out.textContent="Inspection unavailable. External orders locked."}
    finally{button.disabled=false}
  };
}
if(typeof document!=="undefined")bindTradovate();
