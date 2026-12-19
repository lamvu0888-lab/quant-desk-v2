"use strict";
(() => {
  if (location.protocol!=="chrome-extension:" || !globalThis.QDPadIntent) return;
  const callbacks=new Set(), M=QDPadIntent;
  const base={connected:false,pad:false,terminal:false,queue:0,stage:"offline",armed:false,paper:false};
  let state={...base,locked:true,rows:[],last:null,error:""}, channel, timer, request=0, seen=0, generation=0;
  let sendTime=0, response=0, sentSeq=0, target, frame, waiting=false, inFlight=null, expectedID=null, tabId=null, lastFrame=0;
  const paint=changes=>{state={...state,...changes}; for(const f of callbacks) f(state);};
  const error=msg=>paint({error:msg});
  const ledger=(op,extra={})=>chrome.runtime.sendMessage({v:1,channel:"qd-ledger",op,...extra});
  const ready=()=>state.connected&&state.pad&&state.terminal&&!state.locked&&state.stage==="idle"&&
    !state.queue&&!waiting&&!inFlight&&tabId!=null;
  const permission={permissions:["nativeMessaging"]};
  const check=(ok,reason)=>{if(!ok)throw Error(reason);};
  function post(op,extra={}){
    if (!channel) return false;
    try {
      channel.postMessage({v:1,request:++request,op,...extra});
      if (!sendTime) sendTime=performance.now();
      return true;
    } catch {close("Companion disconnected. Nothing will replay.");return false;}
  }
  function close(msg="",lock=false){
    generation++;
    clearInterval(timer);
    const old=channel; channel=null;
    try {old?.disconnect();} catch {}
    waiting=false;inFlight=null;expectedID=null;target=null;tabId=null;
    paint({...base,locked:lock||state.locked,error:msg,last:null});
  }
  function stop(){
    if (channel) post("stop");
    close("Stopped",true);
  }
  function disconnect(){
    if(channel) post("stop");
    close();
  }
  function compact(row){
    const {mode,id,code,limit_price,verified_code,verified_limit,ok,reason,ms}=row;
    const validCode=v=>typeof v==="string" && /^(?:|(?:SPY|SPXW?|QQQ)\d{6}[CP]\d{8})$/.test(v);
    check(["A","B","C"].includes(mode)&&typeof id==="string"&&/^[a-zA-Z0-9.:-]{0,100}$/.test(id)&&
      validCode(code)&&validCode(verified_code)&&[limit_price,verified_limit].every(p=>p===null||Number.isFinite(p)&&p>0)&&
      typeof ok==="boolean" && typeof reason==="string"&&/^[A-Z_]{2,50}$/.test(reason) &&
      (ms===null||Number.isFinite(ms)&&ms>=0&&ms<=60000) &&
      (!ok || code&&code===verified_code&&limit_price>0&&verified_limit===limit_price&&reason==="VERIFIED"),"LOG");
    return {mode,id,code,limit_price,verified_code,verified_limit,ok,reason,ms};
  }
  function message(m){
    check(m.v===1&&m.request===response+1&&m.request<=request,"SEQUENCE");
    response=m.request;if(response===request)sendTime=0;
    const s=m.status;
    check(s && [0,1].includes(s.queue)&&["idle","offline","pending","ready","draft","verified","reset","stopped"].includes(s.stage)&&
      Number.isSafeInteger(s.n)&&s.n>=seen&&typeof s.terminal==="boolean"&&typeof s.pad==="boolean" &&
      typeof s.error==="string" && /^[A-Z_]{0,50}$/.test(s.error),"FRAME");
    if(s.stage==="stopped"){stop();ledger("lock").catch(()=>{});return;}
    if(m.op==="open"){
      check(/^[0-9a-f]{64}$/.test(m.fragment),"TERMINAL");
      const g=generation;
      chrome.tabs.create({url:"http://127.0.0.1:8775/#"+m.fragment,active:true})
        .then(t=>{if(g===generation)tabId=t.id;}).catch(()=>close("Could not open isolated terminal."));
    }
    const next={connected:true,stage:s.stage,terminal:s.terminal,pad:s.pad,queue:s.queue};
    if (m.op==="intent") {check(waiting && typeof m.accepted==="boolean","REPLY"); waiting=false;}
    if (seen<s.n) {
      check(s.n===seen+1,"GAP");
      seen=s.n;
      const r=compact(s.latest);
      check(r.mode==="C" && (!r.ok || (inFlight&&inFlight.code===r.code&&inFlight.limit_price===r.limit_price&&
        r.id===expectedID&&!s.queue)), "RESULT");
      const timing={};
      for(const [k,v] of Object.entries(s.latest.timing??{}))
        if (/^(T(?:[0-9]|10)|host_end|gateway_sent|target_recheck)$/.test(k)&&Number.isFinite(v))timing[k]=v;
      timing.T11=performance.timeOrigin+performance.now();
      next.rows=[...state.rows.filter(x=>x.imported),...[...state.rows.filter(x=>!x.imported),{...r,timing}].slice(-300)];
      next.error=r.ok?"":"Blocked · "+r.reason;
      if (!s.queue) {
        if (inFlight?.source==="Paper snapshot"){
          const data={kind:"paper",outcome:r.ok?"match":"blocked",platform:"local",failed:!r.ok};
          if (timing.T6) data.search=Math.round(timing.T6);
          if (r.ok) data.verified=Math.round(timing.T10);
          ledger("record",{id:inFlight.id,data}).catch(()=>{});
        }
        inFlight=null;expectedID=null;next.last=null;
      }
    }
    if(state.armed&&(!s.terminal||!s.pad)){next.armed=false;next.error="Local readiness lost. Watch cancelled.";}
    paint(next);
  }
  async function connect(){
    if(channel||waiting||state.locked)return;
    const g=generation;
    try{
      if(!await chrome.permissions.request(permission)) return error("Native messaging permission declined.");
      if(g!==generation || channel || state.locked) return;
      const port=channel=chrome.runtime.connectNative("com.quantdesk.padlab");
      request=response=seen=sendTime=0;
      port.onDisconnect.addListener(()=>{
        void chrome.runtime.lastError;
        if(channel===port)close("Companion unavailable. Check this test extension’s registration.");
      });
      port.onMessage.addListener(m=>{
        if(channel!==port)return;
        try{message(m);}catch{close("Invalid companion response. Stopped.");}
      });
      paint({error:""});
      timer=setInterval(()=>{
        if(sendTime&&performance.now()-sendTime>2500)return close("Companion timed out.");
        if(lastFrame&&Date.now()-lastFrame>2400&&state.paper)observe(null);
        if(!sendTime) post("status");
      },200);
      post("status");
    }catch{close("Allow Native Messaging and check the Windows installation.");}
  }
  function open(){if(state.connected&&!state.terminal&&!waiting&&!state.queue&&!state.armed)post("open");}
  function arm(value){
    if(!value){generation++;waiting=false;paint({armed:false});return;}
    if(!ready()||!M.observer(frame)||!state.paper||Date.now()-lastFrame>1900)return error("Fresh Observer connection required.");
    target=frame.targets[0];sentSeq=frame.seq;
    paint({armed:true,error:""});
  }
  function launch(i,sent=null,expected=i.id){
    check(channel&&i.expires>Date.now()&&!state.locked&&!state.queue&&!inFlight,"EXPIRED");
    inFlight=i;expectedID=expected;
    paint({queue:1,armed:false,error:"",last:{id:i.source==="Demo"?i.id:"Paper Mirror",code:i.code,limit_price:i.limit_price}});
    post("intent",{intent:i,sent});
  }
  async function demo(fields){
    if(!ready()||state.armed)return;
    const g=generation;waiting=true;
    try{
      const i=M.demo(fields);
      const r=await ledger("reserve",{id:i.id,data:{kind:"demo",platform:"local",start:Date.now()}});
      if(g!==generation)return;
      check(r.ok&&r.fresh&&!r.locked,"DUPLICATE_OR_STOP");
      launch(i);
    }catch(e){if(g===generation){waiting=false;error("Demo blocked · "+String(e.message).slice(0,60));}}
  }
  async function observe(f){
    try {
      frame=f;lastFrame=Date.now();
      const usable=M.observer(f);
      if(usable!==state.paper)paint({paper:usable});
      if(inFlight?.source==="Paper snapshot" && (!usable||f.targets[0]!==target||f.seq!==sentSeq)){
        disconnect();error("Mirror context changed. Stopped.");return;
      }
      if(!state.armed)return;
      check(usable&&f.targets[0]===target&&f.seq>=sentSeq,"MIRROR_CHANGED");
      if(f.seq===sentSeq)return;
      check(!waiting&&ready(),"NOT_READY");
      const candidates=f.seen.filter(r=>r.seq>sentSeq);
      check(candidates.length===1 && f.seq===sentSeq+1 && candidates[0].seq===f.seq,"AMBIGUOUS");
      const raw=candidates[0],g=generation;
      sentSeq=f.seq;waiting=true;
      const r=await ledger("reserve",{id:raw.signal_id,data:{kind:"paper",platform:"local",start:Date.now()}});
      if(g!==generation)return;
      const record=r.rows?.find(row=>row.key===r.key);
      check(r.ok&&r.fresh&&!r.locked&&record?.arrival&&!record.backlog&&state.armed&&frame.seq===sentSeq,"STALE_OR_DUPLICATE");
      const intent=M.paper(raw,frame,record.arrival);
      check(/^[a-f0-9]{64}$/.test(r.key),"LEDGER");
      launch(intent,raw._sent,r.key.slice(0,16));
    }catch(e){
      generation++;waiting=false;paint({paper:M.observer(frame),armed:false,error:"Paper signal blocked · "+
        (/^[A-Z_]+$/.test(e.message)?e.message:"Invalid context")});
    }
  }
  function exportLog(){
    const a=document.createElement("a");
    a.href=URL.createObjectURL(new Blob([JSON.stringify({version:1,rows:state.rows.filter(r=>!r.imported)})],{type:"application/json"}));
    a.download="QD-PAD-local-results.json";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  }
  async function importLog(file){
    try{
      check(!state.queue&&!state.armed&&file.size<=2000000);
      const d=JSON.parse(await file.text());
      check(d.version===1&&Array.isArray(d.rows)&&d.rows.length<=300&&!state.queue&&!state.armed);
      const rows=d.rows.map(row=>({...compact(row),imported:true}));
      paint({rows:[...rows,...state.rows.filter(r=>!r.imported)],info:"Local comparison data imported",error:""});
    }catch{error("Unsupported local results file.");}
  }
  const subscribe=f=>{callbacks.add(f);f(state);};
  globalThis.PAD=Object.freeze({connect,disconnect,stop,open,demo,arm,observe,exportLog,importLog,subscribe});
  addEventListener("click",e=>{if(e.isTrusted&&e.target.closest?.("#qd-lock"))stop();},true);
  addEventListener("pagehide",disconnect);
  chrome.storage.onChanged.addListener((c,area)=>{
    if(area!=="local"||!c["qd-lock-v1"])return;
    if(c["qd-lock-v1"].newValue===false)paint({locked:false});else stop();
  });
  chrome.tabs.onRemoved?.addListener(id=>{if(id===tabId)close("Isolated terminal closed.");});
  chrome.permissions.onRemoved?.addListener(p=>{if(p.permissions?.includes("nativeMessaging"))disconnect();});
  const start=generation;
  ledger("read").then(r=>{if(generation===start&&r.ok&&!r.locked)paint({locked:false});}).catch(()=>{});
})();
