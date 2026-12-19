"use strict";
// Extension UI only. The website receives a finite inspection request, never
// a workflow, gateway data, an account, or a callable extension API.
(() => {
  if (location.protocol!=="chrome-extension:" || !document.getElementById("qd-mode")) return;
  const el=id=>document.getElementById(id), q=id=>el("qd-"+id);
  const all=selector=>[...document.querySelectorAll(selector)];
  const F=globalThis.QDFlow, VQ=DXTRADE_TARGETS.vanquish;
  const fieldNames=["symbol","expiration","strike","option_type","order_side","quantity","limit_price","order_type","time_in_force","chain","quote"];
  const actions=["locate","verify","navigate","enter","clear","select","scroll","read","wait","state","compare","branch","stop","manual"];
  const profiles={
    vanquish:["Vanquish DXtrade XT","Exact visible options and ticket comparison. Website edits locked."],
    tradovate:["Tradovate","Read-only MES and MNQ diagnostics on the Dashboard."],
    ninjatrader:["NinjaTrader 8","Desktop bridge unavailable. No browser permission."],
    rithmic:["Rithmic","No authorized interface connected."],
    wealthcharts:["WealthCharts","No authorized interface connected."],
    local:["Local simulation","Isolated option and futures exercises. No broker account."]
  };
  const storageKey="qd-studio-1", maxSteps=50;
  const empty=()=>({schema:1,profiles:[],flows:[]});
  let store=empty(), mode="observer", locked=true, ready=false, view="dashboard";
  let pin=null, job=null, inspect=null, recorder=null, recordExpiry, definition=null, tested=false;
  let steps=[],stepIndex=0, rows=[], progress="Idle", latest=null, connected="Disconnected", match="No match yet";
  let lastDemo=null, simulator=null, demoHistory=[], activeFlow="", lastSignal=null, state=null, priceTimer;
  const platform=()=>q("platform").value;
  const active=()=>ready && !locked;
  const error=message=>Object.assign(new Error(message),{name:"WorkflowError"});
  const safe=e=>e?.name==="WorkflowError"?e.message:"Operation unavailable. Check access and the active tab.";
  const requireState=(ok,msg)=>{if(!ok)throw error(msg);};
  const show=(id,msg,bad=false)=>{q(id).textContent=msg;q(id).classList.toggle("qd-bad",bad);};
  const status=(msg,bad)=>show("status",msg,bad);
  const et=n=>Number.isFinite(n)?new Date(n).toLocaleTimeString("en-US",{timeZone:"America/New_York",hour12:false,fractionalSecondDigits:3,hour:"2-digit",minute:"2-digit",second:"2-digit"})+" ET":"unknown";
  const format=n=>Number.isFinite(n)?"$"+n.toFixed(4).replace(/0{1,2}$/,"").padEnd(4,"0"):"unknown";
  const node=(tag,text,cls)=>{const e=document.createElement(tag);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e;};
  function line(key,value) {
    const n=node("div",null,"qd-stat");
    n.append(node("small",key),node("strong",String(value)));return n;
  }
  function item(title,body) {
    const n=node("div",null,"qd-item");n.append(node("h3",title),node("p",body));return n;
  }
  function on(button,fn) {
    button.addEventListener("click",ev=>{
      if (!ev.isTrusted || button.disabled) return;
      Promise.resolve().then(fn).catch(e=>status(safe(e),true));
    });
  }
  const bind=(id,fn)=>on(q(id),fn);
  function button(text,fn) {
    const b=node("button",text); b.type="button"; on(b,fn); return b;
  }
  function switchView(to) {
    if (!all("[data-view]").some(b=>b.dataset.view===to)) return;
    view=to;
    for(const b of all("[data-view]")) b.setAttribute("aria-pressed",String(b.dataset.view===to));
    for(const area of all("[data-pane]")) area.hidden=area.dataset.pane!==to;
    if (view==="diagnostics") refresh();
    if (view==="dashboard") summary();
    el("pane-"+to).focus({preventScroll:true});
    window.scrollTo(0,0);
  }
  all("[data-view]").forEach(b=>on(b,()=>switchView(b.dataset.view)));
  bind("go-demo",()=>switchView("demo"));
  function summary() {
    const age=latest?Math.max(0,Date.now()-latest.at):null;
    const nodes=[line("Paper Mirror",connected),line("Current step",progress),
      line("Latest signal",latest?latest.label+" · "+(age/1000).toFixed(1)+"s":"None received"),
      line("Contract check",match)];
    if (latest?.quote) nodes.push(line("Quote comparison",latest.quote));
    if (latest?.duration!=null) nodes.push(line("Workflow to match",latest.duration+" ms"));
    q("summary").replaceChildren(...nodes);
  }
  function controls() {
    const idle=active()&&!job&&!inspect&&!recorder;
    const vq=platform()==="vanquish" && el("dx-target").value==="vanquish";
    const local=q("env").value==="local";
    const demo=idle && (mode==="demo" && (local||vq) || mode==="simulation" && local);
    const builder=idle && mode==="learning" && vq;
    q("mode").disabled=!active();
    q("platform").disabled=!active() || !!job || !!recorder || !!inspect;
    q("env").disabled=!active()||!!job;
    q("unlock").hidden=!ready||!locked;
    q("lock").textContent=ready&&locked?"Emergency locked":"Emergency stop";
    const enable=(names,when)=>{for(const id of names.split(" ")) q(id).disabled=!when;};
    enable("pick",idle && mode==="inspector" && vq);
    enable("cancel",active()&&!!inspect);
    enable("highlight test-element",idle && mode==="inspector" && vq && !!definition);
    enable("save-element",idle && mode==="inspector" && vq && tested && !!definition);
    enable("record",builder);
    enable("pause",active()&&recorder&&!recorder.pending&&!recorder.paused);
    enable("resume",active()&&recorder&&!recorder.pending&&recorder.paused);
    enable("stop-record",active()&&recorder&&!recorder.pending);
    enable("add",builder && steps.length<maxSteps);
    enable("save-flow",builder && steps.length);
    enable("edit delete",builder && !!activeFlow);
    enable("rollback",builder && currentFlow()?.versions.length>1);
    enable("step replay",demo && steps.length);
    enable("workflow-auto",idle && vq && mode==="assisted" && !!activeFlow);
    enable("sample",idle && vq && !!pin && !!el("dx-picker").value && !el("dx-picker").dataset.signal);
    enable("reveal",demo && !local && vq);
    enable("simulate",demo && local && mode==="simulation" && !!simulator);
    enable("forget clear-history",idle);
    enable("export",ready&&rows.length);
    for (const b of all("[data-demo]")) b.disabled=!demo || b.dataset.demo==="last" && !lastDemo ||
      !local && /^(mes|mnq)/.test(b.dataset.demo) ||
      (["bid","ask"].includes(b.dataset.demo) && (!local && !pin?.checked ||
        /^(MES|MNQ)$/i.test(q("symbol").value.trim())));
    for(const input of all("#pane-demo .qd-form input,#pane-demo .qd-form select")) input.disabled=!!job;
    for (const b of all("#qd-steps button,#qd-steps select,#qd-steps input")) b.disabled=!builder && b.type!=="radio";
    for (const id of ["pair","mode","account","expand","panel","live"]) if(el(id)) el(id).inert=locked;
    for(const nav of all("#qd-gateway nav")) nav.inert=locked;
    el("dx-preview").inert=!active() || !vq || !["observer","assisted"].includes(mode);
    el("dx-paper").inert=el("dx-preview").inert;
    el("dx-demo").inert=!active() || !vq || !["observer","demo"].includes(mode);
    el("dxtrade").inert=!active()||!!job||!!inspect||!!recorder;
    q("flows").disabled=!idle;
    q("elements").disabled=!builder;
    q("title").disabled=!builder;
    summary();
  }
  async function ledger(op,id,data) {
    const request={v:1,channel:"qd-ledger",op};
    if(id)request.id=id;
    if(data)request.data=data;
    const reply=await chrome.runtime.sendMessage(request).catch(()=>null);
    requireState(typeof reply?.ok==="boolean","Timing service unavailable. Reopen Executor.");
    if (Array.isArray(reply.rows)) {rows=reply.rows.slice(0,200);if(view==='diagnostics')diagnostics();}
    if (reply.locked && !locked) lockHere();
    return reply;
  }
  async function refresh() {
    try { const r=await ledger("read"); if(r.ok) controls(); }
    catch(e){status(safe(e),true);}
  }
  // Keep the worker sender URL stable, including when following a keyboard link.
  for(const a of all('a[href^="#qd-"]')) a.addEventListener("click",event=>{
    event.preventDefault();
    const target=el(a.getAttribute("href").slice(1));
    target?.scrollIntoView({block:"center"});
    target?.focus({preventScroll:true});
  });
  function cancel(reason) {
    job?.abort();job=null;
    clearPrice();
    for(const x of [inspect,recorder]) if(x?.tab) clean(x);
    inspect=recorder=simulator=null;
    clearTimeout(recordExpiry);
    tested=false;
    q("workflow-auto").checked=false; q("reveal").checked=false;
    globalThis.QDStopReview?.();
    progress="Idle";
    if(reason) status(reason);
    controls();
  }
  function lockHere() {
    locked=true; pin=null;
    cancel();
    definition=null;
    q("element").replaceChildren();
    show("build-note","Recorder stopped. No pending steps will run.");
    status("Emergency locked · All workflows stopped. Return to Observer to restart.",true);
    controls();
  }
  q("lock").addEventListener("click",ev=>{
    ev.stopImmediatePropagation();
    if (!ev.isTrusted) return;
    lockHere();
    ledger("lock").then(r=>{if(!r.ok)throw error("Lock unavailable");}).catch(()=>{
      status("This panel is locked. Worker unavailable. Close other panels and disconnect the simulator.",true);
    });
  },true);
  bind("unlock",async()=>{
    const result=await ledger("unlock");
    requireState(result.ok && !result.locked,"Could not verify unlock. Reopen Executor.");
    locked=false; q("mode").value=mode="observer";pin=null;cancel("Observer · Recheck the site before continuing.");
  });
  chrome.storage.onChanged.addListener((changes,area)=>{
    if (area==="local" && changes["qd-lock-v1"]?.newValue===true) lockHere();
  });
  function resetSite() {
    if (pin||inspect||recorder||job) cancel("Site context changed. Run Check site again.");
    pin=definition=null;tested=false;
    q("element").replaceChildren();
    controls();
  }
  function modeChanged(){
    if(!active())return;
    mode=q("mode").value;
    cancel(q("mode").selectedOptions[0].text+" · "+modeHint());
    if (!["inspector","learning"].includes(mode)) definition=null;
    controls(); renderProfiles();
  }
  function modeHint(){
    return {observer:"Read-only. Run Check site for quotes.",inspector:"Use Inspector to hover over a supported element.",
      learning:"Start recording explicitly in Workflows.",demo:"Choose a test environment in Demo testing.",
      simulation:"Local simulation only. Select Local simulation in Demo testing.",
      assisted:"Check site, then Follow signals. Website orders stay manual."}[mode];
  }
  q("mode").onchange=modeChanged;
  q("platform").onchange=()=>{resetSite();cancel(profiles[platform()][1]);renderProfiles();};
  q("env").onchange=()=>{q("reveal").checked=false;simulator=null;clearPrice();controls();};
  for (const input of all("#pane-demo .qd-form input,#pane-demo .qd-form select")) {
    input.addEventListener("input",()=>{clearPrice();simulator=null;controls();});
  }
  document.addEventListener("visibilitychange",()=>{if(document.hidden)resetSite();});
  window.addEventListener("pagehide",()=>cancel());
  el("dx-picker").addEventListener("change",()=>{clearPrice();setTimeout(controls,0);});
  el("dx-target").addEventListener("change",()=>setTimeout(controls,0));
  // User-configured profiles are versioned data, never JS or arbitrary CSS queries.
  const currentFlow=()=>store.flows.find(x=>x.id===activeFlow);
  function allowedElement(e) {
    return e?.schema===1 && fieldNames.includes(e.field) && Array.isArray(e.selectors) &&
      e.selectors.length>0 && e.selectors.length<=12 && e.selectors.every(s=>typeof s==="string"&&s.length<=320) &&
      ["chain","navigation","ticket"].includes(e.scope) && JSON.stringify(e).length<=5000;
  }
  async function persist(next) {
    requireState(active() && next.profiles.length<=32 && next.flows.length<=16 &&
      JSON.stringify(next).length<=700000,"Profile limit reached. Remove an older entry.");
    const operation=async()=>{
      const existing=(await chrome.storage.local.get(storageKey))[storageKey];
      requireState((existing?.revision||0)===(store.revision||0),"Another panel edited profiles. Reopen this panel.");
      next.revision=(store.revision||0)+1;
      await chrome.storage.local.set({[storageKey]:next});store=next;
    };
    if(navigator.locks) await navigator.locks.request("qd-profiles",operation);
    else await operation();
    renderProfiles();renderFlows();controls();
  }
  function renderProfiles() {
    q("profiles").replaceChildren(...Object.values(profiles).map(([title,detail])=>item(title,detail)));
    const block=q("saved-elements");
    block.replaceChildren("Only verified Vanquish definitions are saved here.");
    for(const profile of store.profiles){
      const saved=profile.versions.at(-1), e=saved.element;
      const card=item(e.field+" · v"+saved.version,e.selectors.join(" · ")+" · tested "+et(saved.at));
      card.append(button("Inspect",()=>{
        requireState(active() && mode==="inspector" && platform()==="vanquish","Choose Inspector mode and Vanquish.");
        definition=e;tested=false;renderElement();switchView("inspector");controls();
      }));
      if(profile.versions.length>1) card.append(button("Roll back",async()=>{
        requireState(mode==="inspector","Choose Inspector mode.");
        const next=structuredClone(store);
        next.profiles.find(v=>v.id===profile.id).versions.pop();await persist(next);
      }));
      card.append(button("Delete",async()=>{
        requireState(mode==="inspector","Choose Inspector mode.");
        if(confirm("Remove this saved selector? Saved workflows keep their own copies.")){
          const next=structuredClone(store);next.profiles=next.profiles.filter(x=>x.id!==profile.id);await persist(next);
        }
      }));
      block.append(card);
    }
    q("elements").replaceChildren(new Option("Exact contract quote",""),
      ...store.profiles.map(p=>new Option(p.versions.at(-1).element.field+" · "+p.versions.at(-1).element.name,p.id)));
  }
  function renderElement() {
    const e=definition;if(!e)return;
    q("element").replaceChildren(...["field","tag","text","name","role","id","classes","data","type","enabled","visible","parent","frame","shadow","scope","behavior","selectors"].map(k=>{
      const v=e[k];return line(k,Array.isArray(v)?v.join(" · "):v&&typeof v==="object"?JSON.stringify(v):v??"unknown");
    }));
  }
  function validTab(tab) {
    return tab?.active && pin && tab.id===pin.id && tab.windowId===pin.windowId && tab.url===pin.url &&
      new URL(tab.url).origin===VQ && platform()==="vanquish" && !document.hidden;
  }
  async function context(){
    const original=pin;
    requireState(active() && original && validTab(await chrome.tabs.get(original.id)) && active() && original===pin,
      "Keep Vanquish active. Run Check site in Dashboard first.");
    return pin;
  }
  function clean(x) {
    if(!x?.tab || x.cancelled)return;
    x.cancelled=true;
    chrome.scripting.executeScript({target:{tabId:x.tab.id,documentIds:[x.tab.documentId]},
      func:qdInspect,args:[{op:"cancel",token:x.token}]}).catch(()=>{});
  }
  async function inspectRequest(session,op,extra={}) {
    const tab=await context();
    const live=()=>active() && !session.cancelled && !session.abort?.aborted && !session.step?.aborted &&
      (!session.current || session.current()) && (!extra.expires || Date.now()<extra.expires);
    requireState(tab===session.tab && live(),"Page changed. Start again.");
    const frames=await chrome.scripting.executeScript({target:{tabId:tab.id,documentIds:[tab.documentId]},
      func:qdInspect,args:[{op,token:session.token,...extra}]});
    requireState(live() && await context()===tab && live() && frames?.length===1 &&
      frames[0].documentId===tab.documentId && frames[0].frameId===0,"Document changed. Start again.");
    return frames[0].result;
  }
  async function inspectAction(op) {
    requireState(active()&&mode==="inspector"&&!inspect,"Choose Inspector mode.");
    const task=inspect={token:crypto.randomUUID(),tab:pin};
    tested=op==="highlight"&&tested;
    controls();
    show("inspect-note",op==="pick"?"Hover for one second. Do not click.":"Checking visible control…");
    try{
      const r=await inspectRequest(task,op,op==="pick"?{}:{element:definition});
      if(task!==inspect)return;
      requireState(r?.ok,r?.error||"Control not verified.");
      if(op==="pick") {requireState(allowedElement(r.element),"Control outside the supported profile.");definition=r.element;}
      if(op==="test") {
        tested=true;
        if(allowedElement(r.element)) definition=r.element;
      }
      renderElement();
      show("inspect-note",r.recovered?"Recovered candidate · review before saving.":
        op==="pick"?"Selected. Test the selector before saving.":op==="test"?"Selector verified.":"Highlighted on the active site.");
    }catch(e){if(task===inspect)show("inspect-note",safe(e),true);}
    finally{if(task===inspect){inspect=null;controls();}}
  }
  for(const [id,op] of [["pick","pick"],["highlight","highlight"],["test-element","test"]])bind(id,()=>inspectAction(op));
  bind("cancel",()=>{if(inspect)clean(inspect);inspect=null;controls();show("inspect-note","Inspection cancelled.");});
  bind("save-element",async()=>{
    requireState(mode==="inspector"&&tested&&allowedElement(definition),"Test the selector first.");
    const next=structuredClone(store),e=definition;
    let p=next.profiles.find(x=>{
      const d=x.versions.at(-1).element;
      return d.field===e.field && d.scope===e.scope && d.pane===e.pane && d.name===e.name;
    });
    if(!p){p={id:crypto.randomUUID(),platform:"vanquish",versions:[]};next.profiles.push(p);}
    p.versions.push({element:e,at:Date.now(),version:(p.versions.at(-1)?.version||0)+1});
    p.versions=p.versions.slice(-4);await persist(next);show("inspect-note","Saved locally in the Vanquish profile.");
  });
  // Recording stores only allowlisted semantics and variable names. No key stream.
  async function record(op) {
    requireState(active()&&mode==="learning"&&!job&&platform()==="vanquish","Choose Learning mode on Vanquish.");
    if(op==="record"){
      requireState(!recorder,"Recorder busy.");
      if(steps.length && !confirm("Replace the current working steps with a new recording?"))return;
      recorder={token:crypto.randomUUID(),tab:pin};
    }
    const r=recorder;
    if(!r||r.pending)return;
    r.pending=true;controls();
    try{
      const result=await inspectRequest(r,op);
      if(recorder!==r)return;
      requireState(result?.ok&&Array.isArray(result.steps),result?.error||"Recorder unavailable.");
      requireState(result.steps.length<=maxSteps && result.steps.every(s=>actions.includes(s.action)&&
        allowedElement(s.element)&&s.field===s.element.field),"Unrecognized step. Recording discarded.");
      steps=result.steps.map(s=>({action:s.action,field:s.field,element:s.element,timeout:1800,retries:0}));
      stepIndex=0;renderSteps();
      r.paused=result.paused;
      if(op==="record"){
        activeFlow="";q("title").value="";renderFlows();
        recordExpiry=setTimeout(()=>{if(recorder===r) record("stop");},85000);
      }
      if(op==="stop"){recorder=null;clearTimeout(recordExpiry);}
      show("build-note",(op==="stop"?"Stopped. Review before saving.":r.paused?"Paused.":"Recording navigation · 85s maximum. Avoid trade controls.")+
        " "+steps.length+" captured steps.");
      status(op==="stop"?"Recording stopped":r.paused?"Recording paused":"Recording allowed navigation · Pause or stop in Workflows.");
    }catch(e){
      if(r===recorder){clean(r);recorder=null;clearTimeout(recordExpiry);show("build-note",safe(e),true);}
    }finally{r.pending=false;controls();}
  }
  for(const [id,op] of [["record","record"],["pause","pause"],["resume","resume"],["stop-record","stop"]])bind(id,()=>record(op));
  function renderFlows() {
    const entries=store.flows.map(f=>new Option(f.title+" · v"+f.versions.at(-1).version,f.id));
    q("flows").replaceChildren(new Option("New workflow",""),...entries);
    q("flows").value=activeFlow;
  }
  function loadSteps(){
    const f=currentFlow();
    steps=structuredClone(f?.versions.at(-1).steps||[]);
    stepIndex=0;
    q("title").value=f?.title||"";
    q("workflow-auto").checked=false;
    renderFlows();renderSteps();controls();
  }
  q("flows").onchange=()=>{activeFlow=q("flows").value;loadSteps();};
  bind("edit",()=>{loadSteps();show("build-note","Edit steps below. Saving creates a revision.");});
  function renderSteps() {
    const area=q("steps");area.replaceChildren();
    if(!steps.length)area.append("Choose a saved element or add an exact quote check.");
    steps.forEach((s,i)=>{
      const card=node("div",null,"qd-row");
      const selector=node("input");selector.type="radio";selector.name="qd-active";selector.checked=i===stepIndex;
      selector.onchange=()=>{stepIndex=i;};
      const label=node("label");label.append(selector,"Step "+(i+1)+" · $"+s.field);
      const detail=node("details"),title=node("summary",s.action+" · "+(s.timeout||2000)+" ms");
      detail.append(title);
      function choice(name,values,initial,fn){
        const input=node("select");input.replaceChildren(...values.map(v=>new Option(String(v),String(v))));
        input.value=String(initial);input.onchange=()=>{fn(input.value);renderSteps();controls();};
        const wrap=node("label",name);wrap.append(input);detail.append(wrap);
      }
      choice("Action",actions,s.action,v=>{
        s.action=v;s.retries=0;
        if(v==="branch"){s.ifTrue=i+1;s.ifFalse=i+2;}else{delete s.ifTrue;delete s.ifFalse;}
      });
      if(!s.element)choice("Field",fieldNames,s.field,v=>s.field=v);
      choice("Timeout (ms)",[500,1000,1800,2000,2500,5000],s.timeout||2000,v=>s.timeout=Number(v));
      if(["read","wait","locate","verify","compare","state"].includes(s.action))
        choice("Missing element retries",[0,1,2],s.retries||0,v=>s.retries=Number(v));
      if(s.action==="branch"){
        const to=steps.map((_,k)=>k+1).filter(k=>k>i+1);
        for(const k of ["ifTrue","ifFalse"]) choice(k==="ifTrue"?"Match → step":"Mismatch → step",to,s[k]+1,v=>s[k]=Number(v)-1);
      }
      detail.append(node("small","Verify against $"+s.field+". Stop on uncertainty. Site edits stay blocked."));
      const move=delta=>{
        if(!active()||mode!=="learning"||recorder||job||i+delta<0||i+delta>=steps.length)return;
        [steps[i],steps[i+delta]]=[steps[i+delta],steps[i]];stepIndex=i+delta;renderSteps();controls();
      };
      card.append(label,detail,button("Up",()=>move(-1)),button("Down",()=>move(1)),button("Remove",()=>{
        if(mode!=="learning"||recorder||job)return;
        steps.splice(i,1);stepIndex=0;renderSteps();controls();
      }));
      area.append(card);
    });
  }
  bind("add",()=>{
    const e=store.profiles.find(x=>x.id===q("elements").value)?.versions.at(-1).element;
    steps.push({action:!e||e.field==="quote"?"read":"verify",field:e?.field||"quote",...(e?{element:e}:{}),timeout:1800,retries:0});
    stepIndex=steps.length-1;renderSteps();controls();
  });
  bind("save-flow",async()=>{
    const title=q("title").value.trim()||"Chain review";
    requireState(/^[a-zA-Z][a-zA-Z ._-]{0,35}$/.test(title),"Use a generic name with letters and spaces only.");
    requireState(steps.length>0 && steps.length<=maxSteps && steps.every((s,i)=>actions.includes(s.action)&&
      fieldNames.includes(s.field)&&(!s.element||allowedElement(s.element))&&
      (s.action!=="branch"||[s.ifTrue,s.ifFalse].every(k=>Number.isInteger(k)&&k>i&&k<steps.length))),
      "Review every step. Branches must target later steps.");
    const next=structuredClone(store);
    let f=next.flows.find(x=>x.id===activeFlow);
    if(!f){f={id:crypto.randomUUID(),platform:"vanquish",versions:[]};next.flows.push(f);}
    f.title=title;
    f.versions.push({version:(f.versions.at(-1)?.version||0)+1,steps:structuredClone(steps),at:Date.now()});
    f.versions=f.versions.slice(-4);
    await persist(next);activeFlow=f.id;loadSteps();show("build-note","Workflow saved locally. Test it in Demo mode.");
  });
  bind("rollback",async()=>{
    const next=structuredClone(store);next.flows.find(x=>x.id===activeFlow).versions.pop();
    await persist(next);loadSteps();show("build-note","Restored the prior workflow.");
  });
  bind("delete",async()=>{
    if(!confirm("Delete this workflow and its revisions?"))return;
    const next=structuredClone(store);next.flows=next.flows.filter(f=>f.id!==activeFlow);
    await persist(next);activeFlow="";loadSteps();
  });
  function cleanRows(){
    const keys=["kind","platform","origin","intent","created","sent","arrival","start","search","match",
      "quote","prepared","verified","confirmed","outcome","reason","recovered","failed","duplicates"];
    return rows.filter(r=>!r.backlog).map(r=>Object.fromEntries(keys.filter(k=>r[k]!=null).map(k=>[k,r[k]])));
  }
  function diagnostics(){
    const data=cleanRows(), blocks=[], tips=[];
    const rate=(n,d)=>d?(100*n/d).toFixed(1)+"% ("+n+"/"+d+")":"No samples";
    for(const kind of ["paper","demo"]){
      for(const host of ["vanquish","local","tradovate",null]){
        const group=data.filter(r=>r.kind===kind&&(r.platform?.toLowerCase()||null)===host);
        if(!group.length)continue;
        const n=group.length, matched=group.filter(x=>x.outcome==="match").length;
        const failures=group.filter(x=>x.failed===true).length, recovered=group.filter(x=>x.recovered===true).length;
        const title=(kind==="paper"?"Paper Mirror":"DEMO")+" · "+(host||"unassigned");
        const b=item(title,n+" events");
        b.append(line("Exact matches",rate(matched,matched+group.filter(x=>x.outcome==="mismatch").length)),
          line("Failures",rate(failures,group.filter(x=>typeof x.failed==="boolean").length)),
          line("Selector recovery",rate(recovered,group.filter(x=>x.recovered||x.reason==="selector").length)));
        for(const [label,a,z] of [["Origin to paper entry","origin","created"],["Creation to gateway stamp","created","sent"],
          ["Stamp to arrival","sent","arrival"],["Arrival to start","arrival","start"],["Start to search","start","search"],
          ["Arrival to match","arrival","match"],["Start to match","start","match"],["Match to draft","match","prepared"],
          ["Draft to verification","prepared","verified"]]){
          const values=group.filter(r=>(a!=="origin"||r.intent==="entry")&&Number.isFinite(r[a])&&Number.isFinite(r[z])&&
            r[z]>=r[a]&&(z!=="match"||r.outcome==="match")).map(r=>r[z]-r[a]).sort((a,b)=>a-b);
          const len=values.length;if(!len)continue;
          const avg=values.reduce((x,y)=>x+y,0)/len;
          const med=(values[Math.floor((len-1)/2)]+values[Math.floor(len/2)])/2;
          const p95=values[Math.ceil(.95*len)-1];
          b.append(line(label+" · "+len, "Avg "+avg.toFixed(1)+" · Median "+med+" · P95 "+p95+" · Max "+values[len-1]+" ms"));
          if(p95>1000)tips.push(title+" · "+label+" P95 exceeds 1s. Inspect this stage before changing the workflow.");
        }
        for(const [reason,text] of Object.entries({selector:"Test saved selectors and review the current pane.",layout:"Inspect headers and expiry controls again.",
          contract:"Verify root, series, side and strike.",price:"Recheck the displayed spread. Keep the limit unchanged.",
          expired:"Check source age and gateway timing.",disconnect:"Recheck the connection.",account:"Confirm the account display manually."})){
          const count=group.filter(r=>r.reason===reason).length;
          if(count>=2)tips.push(title+" · "+count+" "+reason+" events. "+text);
        }
        blocks.push(b);
      }
    }
    q("metrics").replaceChildren(...(blocks.length?blocks:["No local timing samples."]));
    q("suggestions").replaceChildren(...(tips.length?tips.map(t=>node("p",t)):["No repeated issues identified. No settings changed."]));
    q("events").replaceChildren(...data.slice(0,25).map(r=>{
      const n=node("details");n.append(node("summary",r.kind+" · "+et(r.arrival??r.start)+" · "+(r.outcome||"arrival only")));
      for(const k of ["origin","created","sent","arrival","start","search","match","quote","prepared","verified","confirmed"])
        n.append(line(k,et(r[k])));
      n.append(line("Reason",r.reason||"—"),line("Duplicates",r.duplicates||0));return n;
    }));
  }
  bind("export",()=>{
    const file={schema:"qd-workflow-1",version:"2.3.3",rows:cleanRows()};
    const a=node("a");a.download="Executor-diagnostics-2.3.3.json";a.textContent="Download diagnostics";
    a.href=URL.createObjectURL(new Blob([JSON.stringify(file,null,2)],{type:"application/json"}));
    q("events").prepend(a);a.focus();setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove();},30000);
  });
  bind("clear-history",async()=>{
    if(!confirm("Remove timing history? Recent signal fingerprints remain to prevent duplicate processing."))return;
    requireState((await ledger("clear")).ok,"Could not clear history.");
    demoHistory=[];lastDemo=latest=null;match="No match yet";simulator=null;
    q("demo-history").replaceChildren();q("demo-result").replaceChildren();q("trace").replaceChildren();
    controls();
  });
  bind("forget",async()=>{
    if(!confirm("Remove saved selectors and workflows, including all revisions?"))return;
    await persist(empty());definition=null;tested=false;activeFlow="";q("element").replaceChildren();
    loadSteps();status("Removed saved profiles and workflows. Timings are managed separately.");
  });
  function trace(area,results) {
    const list=node("details"), heading=node("summary",results.length+(results.length===1?" step":" steps")+" · "+results.filter(r=>r.ok).length+" verified");
    list.append(heading);
    for(const r of results)list.append(line((r.index+1)+". "+r.action+" $"+r.field+" · "+et(r.endedAt),
      (r.ok?r.recovered?"Recovered":"OK":r.error)+" · "+r.durationMs+" ms · "+r.attempts+" attempts"));
    area.append(list);
  }
  function ticketReview(ticket,s){
    const t=ticketFields(ticket);
    const fields={root:s.symbol,expiry:s.expiration,strike:String(s.strike),right:s.option_type,
      side:s.order_side,qty:String(s.quantity),type:s.order_type,limit:s.limit_price};
    if(!Object.keys(t).length) return ticketDiagnostic(ticket)+" Terms and account unknown.";
    const diffs=Object.keys(fields).filter(k=>t[k]!==fields[k]);
    return (diffs.length?"Ticket differs · "+diffs.join(", "):"Displayed ticket terms match.")+
      " Account and duration unknown. Ticket untouched.";
  }
  function variables(s) {
    return {symbol:s.symbol,expiration:s.expiration,strike:s.strike,option_type:s.option_type};
  }
  function siteAdapter(s,task,facts) {
    const session={token:crypto.randomUUID(),tab:pin,abort:task.signal};
    const site=pin;
    const acceptable=()=>active() && job===task && !task.signal.aborted && site && site===pin &&
      (!task.check || task.check()) && el("dx-target").value==="vanquish";
    session.current=acceptable;
    task.signal.addEventListener("abort",()=>{if(site)clean(session);},{once:true});
    async function quote() {
      if (!acceptable()||await context()!==site||!acceptable()||Date.now()>=s.expires) return {ok:false,code:"CONTEXT"};
      const frames=await site.read(site.id,s.code,VQ,false,true,s.demo===true);
      if(!acceptable()||await context()!==site || frames.length!==1 ||
        frames[0].documentId!==site.documentId || (frames[0].frameId??0)!==0) return {ok:false,code:"CONTEXT"};
      const r=frames[0].result;
      if(r?.status!=="observed" || r.code!==s.code || !Number.isSafeInteger(r.capturedAt)){
        facts.detail=formatDxtradeSnapshot(r?.status==="observed"?{status:"not_found"}:r);
        facts.reason=r?.status==="unsupported_layout"?"layout":"contract";
        return {ok:false,code:r?.status==="ambiguous"?"AMBIGUOUS":r?.status==="not_found"?"MISSING":"MISMATCH"};
      }
      if(site.continuity!==r.continuity || r.labelCheck==="different" || (!s.demo&&!site.continuity)){
        facts.detail="Account display unavailable or changed. Check site again.";
        facts.reason="account";return {ok:false,code:"CONTEXT"};
      }
      if(!acceptable())return {ok:false,code:"CANCELLED"};
      facts.frames=frames;
      return {ok:true,value:{code:r.code,bid:r.bid,ask:r.ask,capturedAt:r.capturedAt}};
    }
    return async(step,expected,abort)=>{
      if(!acceptable()||abort?.aborted)return {ok:false,code:"CANCELLED"};
      if(step.field==="quote")return quote();
      if(!step.element || !allowedElement(step.element)) return {ok:false,code:"MANUAL"};
      if(step.element.scope==="ticket") {
        if(!["verify","compare","read","state"].includes(step.action))return {ok:false,code:"UNSAFE"};
        const observed=await quote();if(!observed.ok)return observed;
        const t=ticketFields(facts.frames[0].result.ticket);
        const key=({symbol:"root",expiration:"expiry",strike:"strike",option_type:"right",order_side:"side",
          quantity:"qty",order_type:"type",limit_price:"limit"})[step.field];
        return key&&t[key]!=null?{ok:true,value:t[key]}:{ok:false,code:"MANUAL"};
      }
      // Recorded edits can confirm an already displayed state on the real site.
      // Their only write implementation is the isolated local simulator.
      const scroll=step.action==="scroll";
      if(scroll && !(s.demo?q("reveal").checked:mode==="assisted"&&q("workflow-auto").checked)){
        facts.detail="Scrolling is off. Enable the exact-strike option or scroll manually.";
        return {ok:false,code:"MANUAL"};
      }
      session.step=abort;
      abort?.addEventListener("abort",()=>clean(session),{once:true});
      const op=scroll?"navigate":["wait","state"].includes(step.action)?"wait":"resolve";
      const result=await inspectRequest(session,op,{action:step.action,element:step.element,
        variables:variables(s),expires:s.expires,timeoutMs:Math.max(100,step.timeout-100)});
      if(!acceptable()||abort.aborted)return {ok:false,code:"CANCELLED"};
      if(!result?.ok){
        facts.reason="selector";facts.detail=result?.error||"Selector not verified.";
        return {ok:false,code:/ambiguous/i.test(facts.detail)?"AMBIGUOUS":"MISSING"};
      }
      let value=result.value;
      if(step.action==="locate")value=true;
      if(step.action==="scroll")value=result.verified && result.value===true;
      if(step.field==="chain" && value==="selected"){
        const idx=await inspectRequest(session,"index",{variables:variables(s)});
        if(!idx?.ok)return {ok:false,code:"MANUAL"};
        value=idx.value;
      }
      if(["navigate","enter","clear","select"].includes(step.action) && value!==expected){
        facts.detail="Open the exact series manually. This website control has no verified draft-only behavior.";
        return {ok:false,code:"MANUAL"};
      }
      return {ok:true,value,recovered:!!result.recovered,confidence:result.confidence};
    };
  }
  function clearPrice(){
    clearTimeout(priceTimer);
    if(q("price-preview"))show("demo-result","Run another test to refresh the displayed quote.");
  }
  function pricePair(s,quote) {
    const pair=node("div",null,"qd-grid qd-price-tests");
    pair.setAttribute("role","group");
    pair.setAttribute("aria-label","Retest the same displayed option in Executor");
    for(const side of ["bid","ask"]) {
      const label=side==="bid"?"Bid":"Ask";
      const b=button("",()=>{
        requireState(pair.isConnected && !job && active() && mode==="demo" &&
          q("env").value==="vanquish" && pin?.checked && Date.now()<s.expires,
          "Price test expired or context changed. Run the test again.");
        return demoRun(side,false,{signal:s,price:quote[side]});
      });
      b.dataset.priceSide=side;
      b.append(node("strong",label+" "+format(quote[side])),node("span",side==="bid"?"Retest sell":"Retest buy"));
      pair.append(b);
    }
    priceTimer=setTimeout(()=>{
      if(!pair.isConnected)return;
      for(const b of pair.children)b.disabled=true;
      pair.after(node("small","Test expired. Run a new test above."));
    },Math.max(0,s.expires-Date.now()));
    // Short-lived view only. Results are snapshots and cannot arm an order.
    return pair;
  }
  // A panel-only observation. Never use the spread button or the option
  // right to infer buy/sell. Each test has its own signal and fresh read.
  function pricePreview(s,quote,local,frame,previous) {
    const buy=s.order_side==="BUY TO OPEN", field=buy?"ask":"bid", label=buy?"Ask":"Bid";
    const price=quote[field], box=node("div",null,"qd-price-card");
    box.id="qd-price-preview";
    const heading=node("div",null,"qd-price-top");
    heading.append(node("strong",s.symbol+" "+s.strike+" "+s.option_type),
      node("span",s.expiration));
    const focus=node("div",null,"qd-price-focus");
    focus.append(node("b",label+" "+format(price)),node("span",buy?"Buy to open":"Sell to close"));
    const within=!quote.outsideLimit;
    const diff=within?"Within limit":buy?"Ask above limit":"Bid below limit";
    box.append(heading,focus,line("Limit kept",format(s.limit_price)),
      line("Quantity",s.quantity),node("strong",diff,within?"qd-good":"qd-bad"));
    if(!local) {
      const evidence=frame?.priceControls?.[field];
      const note=evidence==="button"?"Price button visible":evidence==="disabled"?"Price button disabled":
        evidence==="ambiguous"?"Price control ambiguous":"Price control unverified";
      if(previous && previous.price!==price)
        box.append(node("small",label+" changed from "+format(previous.price)+" to "+format(price)+"."));
      box.append(line("Observed",et(quote.capturedAt)),node("small",note+" · Read only. No website click."),
        pricePair(s,quote),node("small","Tap a price to recheck this contract in Executor. Quantity and limit stay the same."));
    }
    box.append(node("small","DEMO · No order or fill. "+(local?"Synthetic quote.":"Quote freshness unverified.")));
    return box;
  }
  function reportResult(s,facts,run,local,individual,priceOnly,previous) {
    const quote=facts.quote, area=q("demo-result");
    const title="DEMO · "+(local?"Local simulation":"Vanquish display");
    const msg=s.order_side+" "+s.quantity+" × "+s.code+" · "+s.order_type+" "+format(s.limit_price)+" · "+s.time_in_force;
    area.replaceChildren(node("strong",title),node("p",msg));
    if(s.historical)area.append(node("small","Historical expiration · display exercise only."));
    if(priceOnly && run.ok && quote?.code===s.code && !individual && s.kind==="option")
      area.append(pricePreview(s,quote,local,facts.frames?.[0]?.result,previous));
    if(quote && (!priceOnly || local))area.append(line("Bid / ask",format(quote.bid)+" / "+format(quote.ask)),
      line("Observed",et(quote.capturedAt)),node("p",latest.quote));
    if(!run.ok)area.append(node("p","Stopped · "+(facts.detail||run.error),"qd-bad"));
    else if(local) {
      const book=local.snapshot();
      area.append(node("p",book.verified?"Local ticket prepared and verified. No orders sent.":"Step verified. No order sent.", "qd-good"));
      if(book.verified)area.append(line("Readback",book.ticket.code+" · "+book.ticket.order_side+" × "+book.ticket.quantity+
        " · "+book.ticket.order_type+" "+format(book.ticket.limit_price)+" · "+book.ticket.time_in_force));
    }else{
      if(!priceOnly)area.append(node("p",individual?"Step verified.":"Exact displayed contract verified. Quote freshness unverified.","qd-good"));
      const observed=facts.frames?.[0]?.result, edge=observed?.strikeControl;
      if (!priceOnly && !individual && observed?.code===s.code && edge) {
        const call=s.option_type==="CALL", column=call?"ask":"bid";
        const message=edge.status==="observed" && edge.column===column ?
          (call?"Call · Ask":"Put · Bid") + (edge.bothColumns?" · both columns have controls":"") :
          edge.status==="ambiguous"?"Multiple controls in one row":
          edge.status==="disabled"?"Disabled":edge.status==="conflict"?"Conflicting row evidence":"Unverified";
        area.append(line("Spread control near strike",message),
          node("small","Display only. Action unverified. No control clicked."));
      }
      area.append(node("p",ticketReview(facts.frames?.[0]?.result?.ticket,s)),
        node("small","Native prefill blocked. No verified draft path or one-click OFF state."));
    }
    trace(area,run.results);
    demoHistory.unshift(et(Date.now())+" · "+title+" · "+msg+" · "+(run.ok?"Verified":"Stopped"));
    demoHistory=demoHistory.slice(0,10);
    q("demo-history").replaceChildren(...demoHistory.map(t=>node("p",t)));
  }
  async function processSignal(raw,{demo,host,program,individual=false,check,source,automated=false,priceOnly=false,previous=null}) {
    requireState(active() && !job && !recorder && !inspect,"Another operation is active or Executor is locked.");
    const start=Date.now(), task=new AbortController();task.check=check;task.assisted=automated;task.seq=raw.seq;job=task;
    const id=demo?raw.id:raw.signal_id, kind=demo?"demo":"paper";
    const data={kind,platform:host,start};
    if(demo){data.created=raw.created;data.arrival=start;}
    const current=()=>active() && job===task && !task.signal.aborted && (!check || check());
    const valid=F.validate(raw,{now:start,demo,platform:host,state:source});
    let reserved=false, recorded=false, first=null;
    simulator=null;progress="Validating signal";controls();
    try{
      const claim=await ledger("reserve",id,data);
      requireState(claim.ok&&claim.fresh,claim.error==="duplicate"?"Duplicate signal skipped.":
        claim.error==="backlog"?"Historical event skipped.":"Signal origin or storage unavailable.");
      reserved=true;
      requireState(current(),"Context changed.");
      if(!valid.ok) {
        const expired=valid.code==="EXPIRED"||/stale|expired/i.test(valid.error);
        await ledger("record",id,{outcome:expired?"expired":"invalid",reason:expired?"expired":"other",failed:true});
        recorded=true;throw error(valid.error);
      }
      const s=valid.signal;
      const facts={}, local=host==="local"?F.local(s):null;
      latest={label:(demo?"DEMO ":"Paper ")+s.order_side+" "+s.code,at:s.created};
      const plan=program?.length?structuredClone(program):local?F.plan(s):[];
      if(!local && !individual && (plan.at(-1)?.field!=="quote"||plan.at(-1)?.action!=="read"))
        plan.push({action:"read",field:"quote",timeout:2300});
      if(!local){
        const site=await context();
        requireState(current() && site.checked && (demo||site.continuity),"Check the original site and displayed account first.");
        if(!demo){
          requireState(!el("dx-code").value || el("dx-code").value===s.code,"Manual selection differs. Check site again.");
        }
        if(automated && !demo) requireState(mode==="assisted"&&q("workflow-auto").checked,"Assisted workflow disabled.");
      }
      if (local && program?.length && !program.some(step=>["enter","navigate","select","clear"].includes(step.action))) {
        // Test a read-only recorded step against a fully resolved local fixture.
        // A partial test can never authorize the local lifecycle.
        const seed=await F.run(F.plan(s),s,{perform:local.perform,signal:task.signal});
        requireState(seed.ok && current(),"Local setup failed.");
      }
      if(!local && !priceOnly && (automated || (demo&&q("reveal").checked))) {
        const session={token:crypto.randomUUID(),tab:pin,abort:task.signal};
        task.signal.addEventListener("abort",()=>clean(session),{once:true});
        session.current=current;
        const r=await inspectRequest(session,"locate",{variables:variables(s),scroll:true,expires:s.expires});
        requireState(current(),"Context changed during location.");
        if(r?.ok && r.verified)data.search=Date.now();
        else if (r?.code!=="NO_CHAIN") {
          const mismatch=["MISMATCH","AMBIGUOUS","NO_STRIKE","NO_EXPIRY","ROOT"].includes(r?.code);
          await ledger("record",id,mismatch?{outcome:"mismatch",reason:"contract",match:Date.now(),failed:true}:
            {outcome:r?.code==="EXPIRED"?"expired":"blocked",reason:r?.code==="EXPIRED"?"expired":"selector",failed:true});
          recorded=true;
          throw error(r?.error||"No exact expanded series and strike.");
        }
      }
      const perform=local?local.perform:siteAdapter(s,task,facts);
      match="Checking "+s.code;progress="Locating exact contract";summary();
      const run=await F.run(plan,s,{perform,signal:task.signal,onStep:r=>{
        if(!current()){task.abort();return;}
        progress=(r.index+1)+"/"+plan.length+" · "+r.action+" "+r.field;
        if(r.field==="symbol" && r.ok && data.search===undefined)data.search=r.endedAt;
        if(r.recovered)data.recovered=true;
        if(r.field==="quote" && r.ok && r.value?.code===s.code){
          facts.quote=r.value;
          data.match??=r.endedAt;data.quote??=r.value.capturedAt;
          // A single exact site scan combines lookup, row join and quote read.
          data.search??=r.endedAt;
          first??=ledger("record",id,{match:data.match,quote:data.quote,search:data.search,outcome:"match"})
            .then(r=>r.ok,()=>false);
        }
        if(local&&r.ok&&facts.quote&&["enter","select"].includes(r.action)) data.prepared=r.endedAt;
        summary();
      }});
      if(first)requireState(await first,"First result could not be saved.");
      if(run.ok && local?.snapshot().verified && data.prepared) data.verified=run.results.at(-1)?.endedAt;
      requireState(current(),"Workflow cancelled or superseded.");
      const quote=facts.quote, ok=run.ok && (individual||!!quote);
      const outcome=quote?"match":run.code==="EXPIRED"?"expired":run.code==="CANCELLED"?"cancelled":
        facts.reason==="contract"?"mismatch":"blocked";
      if(!ok && outcome==="mismatch")data.match??=Date.now();
      if(!local && !individual && !quote && run.ok)throw error("Workflow ended without an exact quote.");
      if(!local && ok && !individual && !facts.frames)throw error("Missing site observation.");
      if(quote) {
        latest.duration=data.match-start;
        latest.quote=format(quote.bid)+" / "+format(quote.ask)+" · "+
          (quote.outsideLimit===null?"Market exit":quote.outsideLimit?"Outside limit · unchanged":"Within limit")+" · "+
          (local?"synthetic":"freshness unverified");
      }
      match=ok?individual?"Step verified":"Exact contract matched":"Stopped · "+(facts.detail||run.error||"No quote");
      data.failed=!ok;
      if(!ok)data.reason=facts.reason||({EXPIRED:"expired",CONTEXT:"account",MISMATCH:"contract",MISSING:"selector"})[run.code]||"other";
      else if(quote?.outsideLimit)data.reason="price";
      const saved=await ledger("record",id,{...data,outcome});
      recorded=saved.ok;
      requireState(recorded && current(),"Workflow stopped. Verify the local timing log.");
      if(demo){
        reportResult(s,facts,run,local,individual,priceOnly,previous);
        q("trace").replaceChildren(node("p",match));trace(q("trace"),run.results);
        if(local && !program?.length && mode==="simulation" && run.ok && local.snapshot().verified)
          simulator={local,expires:s.expires};
      }
      return {ok,error:ok?"":match,frames:facts.frames};
    }catch(e){
      if(reserved&&!recorded&&!locked) await ledger("record",id,{outcome:current()?"blocked":"cancelled",failed:true,reason:"other"}).catch(()=>{});
      if(job===task) match=safe(e);
      return {ok:false,error:safe(e)};
    }finally{
      if(job===task){job=null;progress="Idle";controls();}
    }
  }
  // Explicit demos have a new ID on replay. They cannot enter the gateway.
  const day=new Intl.DateTimeFormat("sv-SE",{timeZone:"America/New_York"});
  q("expiry").value=day.format(Date.now()+7*86400000);
  function demoInput(action,previous=null) {
    const now=Date.now();
    const common={id:"demo-"+crypto.randomUUID(),demo:true,created:now,expires:now+90000};
    if(previous) {
      const s=previous.signal;
      requireState(["ask","bid"].includes(action) && s.demo && s.platform==="vanquish" &&
        s.kind==="option" && s.order_type==="LIMIT" && s.created<=now && now<s.expires,
        "Retest expired. Run a new test.");
      return {...common,strategy:s.strategy,symbol:s.symbol,kind:s.kind,code:s.code,
        expiration:s.expiration,strike:s.strike,option_type:s.option_type,
        order_side:action==="ask"?"BUY TO OPEN":"SELL TO CLOSE",quantity:s.quantity,
        limit_price:s.limit_price,order_type:s.order_type,time_in_force:s.time_in_force};
    }
    if(action==="last"){
      requireState(lastDemo && lastDemo.host===q("env").value,"Replay must use the original environment.");
      return {...lastDemo.raw,...common};
    }
    const future=/^(mes|mnq)-(long|short)$/.test(action);
    const symbol=future?action.split("-")[0].toUpperCase():q("symbol").value.trim().toUpperCase();
    const futures=["MES","MNQ"].includes(symbol);
    const side=future?action.split("-")[1].toUpperCase():["sell","bid"].includes(action)?"SELL TO CLOSE":
      ["put","call","ask"].includes(action)?"BUY TO OPEN":q("side").value;
    const right=action==="call"?"CALL":action==="put"?"PUT":q("right").value;
    requireState(!futures || future || ["custom","workflow"].includes(action),"Choose an option symbol first.");
    return {...common,strategy:"Panel demo",symbol,kind:futures?"future":"option",
      expiration:q("expiry").value,strike:futures?null:Number(q("strike").value),
      option_type:futures?null:right,order_side:side,quantity:Number(q("qty").value),
      limit_price:Number(q("limit").value),order_type:"LIMIT",time_in_force:"DAY"};
  }
  async function demoRun(action,individual=false,previous=null){
    const host=q("env").value;
    requireState(mode==="demo"||mode==="simulation"&&host==="local","Choose Demo or local Simulation mode.");
    clearPrice();
    const priceOnly=["bid","ask"].includes(action) || (action==="last" && !!lastDemo?.priceOnly);
    const raw=demoInput(action,previous);
    if(priceOnly && action!=="last" && !previous) q("side").value=raw.order_side;
    // These two tests and their replays read only the currently visible quote.
    // Skip saved navigation and optional scrolling, even when enabled elsewhere.
    const program=priceOnly?null:action==="workflow"?(individual?[steps[stepIndex]]:steps):
      host==="vanquish"&&activeFlow?currentFlow().versions.at(-1).steps:null;
    const area=action==="workflow"?"trace":"demo-result";
    show(area,"DEMO · Checking "+raw.symbol+"…");
    const r=await processSignal(raw,{demo:true,host,program,individual,automated:false,priceOnly,previous});
    if(!active())return;
    if(r.ok){lastDemo={raw,host,priceOnly};status("DEMO · "+match+". No order sent.");}
    else{show(area,"DEMO · Stopped · "+r.error,true);status("DEMO · "+r.error,true);}
    controls();
    if(view===(area==="trace"?"builder":"demo"))q(area).scrollIntoView({block:"start"});
  }
  for(const b of all("[data-demo]"))on(b,()=>demoRun(b.dataset.demo));
  bind("step",()=>demoRun("workflow",true));
  bind("replay",()=>demoRun("workflow"));
  bind("simulate",()=>{
    requireState(active() && mode==="simulation" && simulator && q("env").value==="local" &&
      Date.now()<simulator.expires,"Run a fresh local test in Simulation execution.");
    const sim=simulator;simulator=null;controls();
    const r=sim.local.complete();
    requireState(r.ok,"Local exercise expired or failed verification.");
    q("demo-result").append(node("p","DEMO · Local only · "+r.events.join(" → ")+" · position "+r.position));
  });
  bind("sample",async()=>{
    const t=await context(),id=el("dx-picker").value;
    const m=/^(SPXW?|SPY|QQQ)(\d\d)(\d\d)(\d\d)([CP])(\d{8})$/.exec(id);
    requireState(m&&t.checked&&!el("dx-picker").dataset.signal&&el("dx-code").value===id,"Choose a visible contract on the Dashboard.");
    clearPrice();simulator=null;
    q("symbol").value=m[1];q("expiry").value="20"+m[2]+"-"+m[3]+"-"+m[4];q("strike").value=Number(m[6])/1000;
    q("right").value=m[5]==="C"?"CALL":"PUT";
    status("Loaded "+id+". Side, quantity and limit are unchanged.");
    controls();
  });
  function frame(next){
    state=next;
    connected=!state?.connected?"Disconnected":state.halt?"Halted":!state.paper?"Synthetic gateway":
      !state.source_ok?"Stale":"Connected · "+state.mode;
    if(job?.check && ((job.assisted && state?.seq!==job.seq) || !state?.connected || !state.paper || state.mode!=="Observer" || state.halt || !state.source_ok))
      cancel("Connection changed. Pending workflow stopped.");
    if(state?.paper && state.seen?.length){
      const s=state.seen.at(-1);
      if(s?.signal_id!==lastSignal && /^(SPXW?|QQQ|SPY)\d{6}[CP]\d{8}$/.test(s?.instrument_id)){
        lastSignal=s.signal_id;
        latest={label:"Paper · "+s.instrument_id,at:s.created};
        match="Awaiting a fresh check";
      }
    }
    if(view==="dashboard")summary();
  }
  // A Follow or Preview event must cross both the worker's durable claim and
  // the same workflow validator/adapter used for a site demo.
  async function follow(raw,source,check,quoteOnly=false) {
    if(!active() || !["observer","assisted"].includes(mode) || platform()!=="vanquish" || !pin?.checked)
      return {ok:false,error:"Choose Observer or Assisted mode and check Vanquish."};
    const automated=!quoteOnly && mode==="assisted" && q("workflow-auto").checked;
    const saved=automated?currentFlow()?.versions.at(-1):null;
    if(automated&&!saved)return {ok:false,error:"Choose a verified workflow first."};
    const stillCurrent=()=>check() && (!automated || (mode==="assisted" && q("workflow-auto").checked &&
      state?.seq===raw.seq && state.seen?.at(-1)?.signal_id===raw.signal_id && state.targets?.length===1 &&
      state.targets[0]===raw.accounts?.[0]));
    return processSignal(raw,{demo:false,source,host:"vanquish",program:saved?.steps,check:stillCurrent,automated});
  }
  globalThis.QDStudio={
    reset:resetSite, frame, follow, isLocked:()=>!active(),
    checked(tab,frame,read,checked){
      if(!active() || !tab?.active || !frame?.documentId || !Number.isInteger(tab.windowId) ||
          new URL(tab.url).origin!==VQ || platform()!=="vanquish")return;
      pin={id:tab.id,windowId:tab.windowId,url:tab.url,documentId:frame.documentId,
        continuity:frame.result?.continuity,read,checked};
      if(!checked)status("Inspector available. Quote workflow requires a verified chain.");
      controls();
    }
  };
  async function init(){
    document.documentElement.classList.add("qd-ready");
    for(const element of all(".qd-studio"))element.hidden=false;
    controls();
    const [r,local]=await Promise.all([ledger("read"),chrome.storage.local.get(storageKey)]);
    requireState(r.ok && F && typeof qdInspect==="function","Startup checks failed. Reload the extension.");
    const saved=local[storageKey];
    if(saved){
      requireState(saved.schema===1 && Array.isArray(saved.profiles) && Array.isArray(saved.flows) &&
        saved.profiles.length<=32 && saved.flows.length<=16 &&
        saved.profiles.every(p=>p.platform==="vanquish" && p.versions.length && p.versions.every(v=>allowedElement(v.element))) &&
        saved.flows.every(f=>f.platform==="vanquish"&&f.versions.length&&f.versions.every(v=>Array.isArray(v.steps)&&v.steps.length<=maxSteps &&
          v.steps.every(s=>fieldNames.includes(s.field)&&actions.includes(s.action)&&(!s.element||allowedElement(s.element))))),
        "Saved profile is incompatible. Keep the backup and roll back.");
      store=saved;
    }
    locked=!!r.locked;ready=true;
    renderProfiles();loadSteps();
    if(locked)lockHere();else status(modeHint());
    controls();
  }
  init().catch(e=>{lockHere();status(safe(e),true);});
})();
