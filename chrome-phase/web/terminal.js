/* Synthetic DOM only. There is no browser driver, endpoint, transport, or broker here. */
"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const now = () => performance.timeOrigin + performance.now();
  const local = () => location.origin === "http://127.0.0.1:8776" && location.pathname === "/" &&
    !location.search && window === window.top && !document.querySelector("form,iframe,embed,object,base");
  if (!local()) throw Error("Local fixture required");
  const set = (el, text) => { el.textContent = text; return el; };
  const fmt = n => n.toFixed(2);
  const positive = n => typeof n === "number" && n > 0 && n < 100000 && Math.round(n*100)/100 === n;
  const signalKeys = ("id created expires strategy symbol code expiration strike option_type order_side quantity "+
    "order_type limit_price reference_bid reference_ask environment source zone evidence received validated").split(" ");
  const codes = ["SPY","QQQ","SPX","SPXW"];
  const validDate = d => /^20\d\d-\d\d-\d\d$/.test(d) && Number.isFinite(Date.parse(d)) &&
    new Date(d).toISOString().slice(0,10) === d;
  const has = (n, key) => Object.prototype.hasOwnProperty.call(n, key);
  const toCode = r => r.symbol+r.expiration.replaceAll("-","").slice(2)+r.option_type[0]+
    String(Math.round(1000*r.strike)).padStart(8,"0");
  const check = (ok, reason) => { if (!ok) throw Error(reason); };
  const visible = n => n?.isConnected && n.getClientRects().length &&
    !n.closest("[hidden],[aria-hidden=true],[aria-busy=true],[inert],[aria-disabled=true]") &&
    n.checkVisibility({checkOpacity:true,checkVisibilityCSS:true});
  const unobscured = n => {
    if (!visible(n)) return false;
    const b = n.getBoundingClientRect();
    return document.elementFromPoint(b.x+b.width/2,b.y+b.height/2) === n;
  };
  const fields = {account:"Account",code:"Contract",symbol:"Root",expiration:"Expiration",
    strike:"Strike",option_type:"Call or put",order_side:"Order side",quantity:"Quantity",
    order_type:"Order type",limit:"Limit Price"};
  const inputs = {};
  for (const [key,title] of Object.entries(fields)) {
    const l = set(document.createElement("label"),title), f = document.createElement("input");
    f.type="text"; f.id=key; f.autocomplete="off"; f.setAttribute("aria-label",title);
    f.readOnly=key!=="limit";
    l.append(f); $("ticket").append(l); inputs[key]=f;
  }
  const limit=inputs.limit, chain=$("chain"), sw=$("switch"), popup=$("popup");
  const faults = {
    none:"Standard chain", reorder:"Reordered rows", prices:"Changing premiums", virtual:"Virtualized rows",
    symbol:"Wrong root",expiry:"Wrong expiration",strike:"Nearby strike",right:"Wrong call or put",
    ambiguous:"Duplicate exact contract",unavailable:"Missing contract",hidden:"Hidden Bid",
    obscured:"Obscured Bid",oneclick:"One-click enabled",unknown:"One-click unknown",account:"Wrong account",
    occupied:"Occupied ticket",popup:"Unexpected modal",confirmation:"Unexpected confirmation",
    focus:"Window loses focus",stale:"Stale signal",duplicate:"Duplicate signal",disabled:"Disabled price field",
    side:"Wrong side",quantity:"Wrong quantity",market:"Market order",rerender:"Replace Bid before click",
    tracking:"Moving limit",limit:"Incorrect price readback",contract:"Wrong contract on ticket"
  };
  for (const [value,title] of Object.entries(faults)) $("fault").add(new Option(title,value));
  const controls=[$("behavior"),$("fault"),$("strict"),sw];
  const consumed=new Set(), caps=new WeakMap();
  let s, lease, armed, fault, stage, reason, timing, events, timer, refresh, initial, current,
      trustedDown, trustedField, typed, keyReady, inputCount, manualCount=0,startCount=0,simulated=false;
  const active=()=>stage==="ready" || stage==="draft";
  function read() {
    const row=Object.fromEntries(Object.entries(inputs).map(([k,v])=>[k,v.value]));
    if (Object.values(row).every(v=>v==="")) return null;
    row.quantity=Number(row.quantity); row.strike=Number(row.strike);
    row.limit_price=/^(0|[1-9]\d{0,6})\.\d{2}$/.test(row.limit)?Number(row.limit):null;
    delete row.limit;
    return row;
  }
  function snapshot() {
    return {stage,reason,lease,ticket:read(),timing:{...timing},events:events.map(x=>({...x})),submissions:manualCount-startCount,strict:$("strict").checked};
  }
  const tips = {
    idle:"Wait for a new mock signal. Adjust fixture settings below before it arrives.",
    ready:"Exact match found. Only the highlighted premium can open a mock draft.",
    draft:"Click Limit Price once, type the exact signal limit with two decimals, then press Tab.",
    verified:"Mock draft matched at readback. No order sent. Reset before the next signal.",
    blocked:"Stopped. Inspect the reason, reset, and use a fresh signal."
  };
  function transition(next,error="") {
    stage=next; reason=error;
    document.body.dataset.stage=next;
    set($("stage"),next);set($("instructions"),tips[next]);set($("reason"),error);
    $("simulate").disabled=stage!=="idle";
    $("reset").disabled=active();
    $("stop").disabled=!active();
    for (const n of controls) n.disabled=stage!=="idle" && n!==sw;
    limit.disabled=stage!=="draft";
    if(limit.disabled){delete limit.dataset.selected;delete limit.dataset.focused;}
    if (!active()) {clearTimeout(timer);clearInterval(refresh);}
    if (stage!=="ready") {
      for (const b of chain.querySelectorAll("button")) {b.disabled=true; delete b.dataset.target;}
    }
    if (timing.T6) set($("elapsed"),((timing.T10||now())-timing.T6).toFixed(1)+" ms since match");
    drawLog();
    window.dispatchEvent(new Event("qd-stage"));
    return snapshot();
  }
  function block(err) {
    if (stage==="blocked") return snapshot();
    const message=typeof err==="string" ? err : err?.message;
    return transition("blocked",/^[A-Z_]{1,60}$/.test(message)?message:"UNEXPECTED_STATE");
  }
  function drawLog() {
    if (!events.length) return;
    set($("trace"),events.map(e=>e.target+"."+e.name+(e.trusted?"":"*")).join(" · "));
  }
  function log(e,target) {
    check(events.length<80,"EVENT_LIMIT");
    events.push({name:e.type,target,trusted:e.isTrusted,at:now()});
  }
  function guard() {
    check(local() && !document.hidden && document.hasFocus() && fault!=="focus","FOCUS_LOST");
    check(Date.now()>=s.created && Date.now()<s.expires && now()<s.expires && fault!=="stale","EXPIRED");
    check(!document.querySelector("dialog[open],[role=dialog],[aria-modal=true],:popover-open"),"POPUP");
    check($("switch")===sw && sw.type==="checkbox" && !sw.checked && !sw.indeterminate &&
      !sw.disabled && visible(sw) && fault!=="oneclick" && fault!=="unknown","ONE_CLICK");
    check(fault!=="account" && $("strict").checked===armed.strict &&
      $("behavior").value===armed.side && $("fault").value===fault,"CONTEXT_CHANGED");
    check($("chain")===chain && $("ticket").querySelectorAll("input,textarea,select,button").length===10,
      "LAYOUT");
    for(const [name,f] of Object.entries(inputs))
      check($(name)===f && visible(f) && $("ticket").contains(f) &&
        f.readOnly===(name!=="limit") && !f.form && !f.hasAttribute("form") &&
        f.type==="text" && f.getAttribute("aria-label")===fields[name] &&
        document.querySelectorAll("#"+name).length===1 && (!f.disabled || f===limit),"LAYOUT");
  }
  function validate(x) {
    check(x && Object.keys(x).length===signalKeys.length && signalKeys.every(k=>has(x,k)),"SCHEMA");
    check(x && x.environment==="MOCK" && x.zone==="America/New_York" && x.evidence==="OCC+terms" &&
      typeof x.strategy==="string" && /^[A-Za-z0-9][A-Za-z0-9 ._\/+()&:-]{0,99}$/.test(x.strategy) &&
      typeof x.id==="string" && (x.source==="Demo" ? /^demo-[\w.:-]{1,90}$/.test(x.id) :
        x.source==="Paper snapshot" && /^paper-[\w.+:-]{1,160}-\d{1,8}$/.test(x.id)),"SIGNAL");
    check(Number.isSafeInteger(x.created) && Number.isSafeInteger(x.expires) &&
      x.expires>x.created && x.expires-x.created<=(x.source==="Demo"?30000:5000) &&
      Number.isSafeInteger(x.received) && Number.isSafeInteger(x.validated) && x.validated<=Date.now()+1 &&
      x.created<=x.received && x.received<=x.validated && x.validated<x.expires,"CLOCK");
    check(codes.includes(x.symbol) && validDate(x.expiration) && x.expiration>=new Date().toISOString().slice(0,10) &&
      ["CALL","PUT"].includes(x.option_type) && x.strike>0 && x.strike<100000 &&
      Math.round(x.strike*1000)/1000===x.strike && x.code===toCode(x),"CONTRACT");
    check([1,2].includes(x.quantity) && ["BUY TO OPEN","SELL TO CLOSE"].includes(x.order_side) &&
      x.order_type==="LIMIT" && positive(x.limit_price) && positive(x.reference_bid) &&
      positive(x.reference_ask) && x.reference_bid<=x.reference_ask &&
      (x.source==="Demo" || x.order_side!=="BUY TO OPEN" || x.limit_price<=x.reference_ask),"TERMS");
  }
  // The synthetic book is replayed around a decoded OCC code. It does not represent market availability.
  function decode(code) {
    const [,symbol,y,m,d,right,k]=code.match(/^([A-Z]+)(\d\d)(\d\d)(\d\d)(C|P)(\d{8})$/);
    return {symbol,expiration:"20"+y+"-"+m+"-"+d,option_type:right==="C"?"CALL":"PUT",strike:+k/1000};
  }
  function makeRow(group, k, idx, premiumStep) {
    const r=group.tBodies[0].insertRow();
    r.dataset.strike=String(k);r.dataset.key=group.dataset.expiry+"."+k;
    for (const right of ["CALL","PUT"]) {
      if (right==="PUT") {
        const th=set(document.createElement("th"),k);th.scope="row";r.append(th);
      }
      const record={symbol:group.dataset.root,expiration:group.dataset.expiry,strike:k,option_type:right};
      record.code=toCode(record);
      const cents= s && s.source==="Paper snapshot" && record.code===s.code ? Math.round(s.reference_bid*100) : (right==="CALL"?123:207)+idx*(right==="CALL"?-3:3)+premiumStep;
      for (const column of ["bid","ask"]) {
        const cell=r.insertCell();
        const b=set(document.createElement("button"),s && s.source==="Paper snapshot" && record.code===s.code && column==="ask"?fmt(s.reference_ask):fmt((cents+(column==="ask"?3:0))/100));
        b.type="button"; b.tabIndex=-1;
        b.setAttribute("aria-label",(column==="ask"?"Ask":"Bid")+" premium "+record.code);
        Object.assign(b.dataset,{column,code:record.code});
        b.disabled=!s || column!==targetColumn() || record.code!==s.code;
        cell.append(b);
        caps.set(b,Object.freeze({...record,column,premium:b.textContent}));
      }
    }
    return r;
  }
  function render(base,offset=0,tick=0) {
    chain.replaceChildren();
    const x=decode(base);
    const second=new Date(Date.parse(x.expiration)+(x.expiration==="2027-01-22"?-7:7)*86400000)
      .toISOString().slice(0,10);
    if (fault==="symbol") x.symbol=x.symbol==="SPX"?"SPXW":"SPX";
    set($("root"),x.symbol);
    const groups=fault==="expiry"?[second]:[x.expiration,second];
    for (const [index,expiration] of groups.entries()) {
      const table=document.createElement("table");
      Object.assign(table.dataset,{root:x.symbol,expiry:expiration});
      set(table.createCaption(),x.symbol+"  ·  "+expiration);
      const h=table.createTHead().insertRow();
      for (const label of ["Call Bid","Call Ask","Strike","Put Bid","Put Ask"]) {
        const th=set(document.createElement("th"),label);th.scope="col";h.append(th);
      }
      table.createTBody();
      const indexes=[-2,-1,0,1,2].map(n=>n+offset);
      if (fault==="reorder") indexes.reverse();
      for (const idx of indexes) {
        if (idx===0 && fault==="unavailable") continue;
        const k=Math.round((x.strike+idx+(fault==="strike"?0.001:0))*1000)/1000;
        if (k<=0 || k>=100000) continue;
        const r=makeRow(table,k,idx,index*19+tick);
        if (idx===0 && fault==="ambiguous") makeRow(table,k,idx,index*19+tick);
        if (idx===0 && fault==="right") r.querySelectorAll('[data-code="'+base+'"]').forEach(n=>n.remove());
      }
      chain.append(table);
    }
    chain.scrollTop=0;
  }
  const targetColumn=()=>s?.order_side==="BUY TO OPEN"?"ask":"bid";
  function resolve() {
    const hits=chain.querySelectorAll('button[data-code="'+s.code+'"][data-column="'+targetColumn()+'"]');
    check(hits.length===1,hits.length?"AMBIGUOUS":"NOT_FOUND");
    const b=hits[0], rec=caps.get(b), r=b.closest("tr"), t=b.closest("table"), ix=(s.option_type==="CALL"?0:3)+(targetColumn()==="ask"?1:0);
    const quote=targetColumn()==="ask"?"Ask":"Bid";
    check(rec?.column===targetColumn(),"COLUMN");
    check(rec && ["symbol","expiration","option_type","strike","code"].every(k=>rec[k]===s[k]) &&
      t.dataset.root===s.symbol && t.dataset.expiry===s.expiration &&
      t.caption.textContent===s.symbol+"  ·  "+s.expiration && $("root").textContent===s.symbol &&
      r.dataset.key===s.expiration+"."+s.strike && r.dataset.strike===String(s.strike) &&
      r.cells[2].textContent===String(s.strike) && r.cells.length===5 && r.cells[ix]===b.parentElement &&
      t.tHead.rows[0].cells[ix].textContent===((s.option_type==="CALL"?"Call ":"Put ")+quote) &&
      b.getAttribute("aria-label")===quote+" premium "+s.code && b.type==="button" &&
      !b.form && !b.hasAttribute("form") && rec.premium===b.textContent,"CONTRACT");
    check(!b.disabled && unobscured(b) && fault!=="obscured","TARGET_HIDDEN");
    return b;
  }
  function openModal(title) {
    set($("dialog-title"),title);
    set($("dialog-note"),simulated?"Add one to the disconnected mock counter?":"Dismiss this injected interruption, then reset.");
    $("accept").hidden=!simulated;
    popup.showModal();
  }
  function arm(intent,key) {
    if (stage!=="idle" || read()) return block("OCCUPIED");
    try {
      check(typeof key==="string" && key.length>0,"LEASE");
      lease=key;
      validate(intent); check(intent.environment==="MOCK","MOCK_ONLY");
      s=Object.freeze({...intent});
      armed=Object.freeze({side:$("behavior").value,strict:$("strict").checked});
      fault=$("fault").value;
      check(!consumed.has(s.id) && fault!=="duplicate","DUPLICATE");consumed.add(s.id);
      set($("signal-id"),s.id);set($("request"),s.code);
      set($("instruction"),s.order_side+" · "+s.quantity+" × $"+fmt(s.limit_price));
      if (["popup","confirmation"].includes(fault)) openModal(fault==="popup"?"Unexpected dialog":"Unexpected confirmation");
      check(fault!=="occupied","OCCUPIED"); guard();
      render(s.code);
      if (fault==="hidden") chain.querySelector('[data-code="'+s.code+'"][data-column="'+targetColumn()+'"]').hidden=true;
      current=resolve();current.dataset.target="yes";
      timing.T6=now();
      timer=setTimeout(()=>{if(active())block("EXPIRED");},Math.max(0,s.expires-now()));
      if (fault==="prices") refresh=setInterval(()=>{
        if(stage!=="ready")return;
        // A quote change before pointer down keeps the identity, never the old price.
        const rec=caps.get(current), price=fmt(+rec.premium+0.01);
        if (trustedDown) return;
        set(current,price);caps.set(current,Object.freeze({...rec,premium:price}));
        const cell=current.closest("td");
        if(rec.column==="ask") set(cell.previousElementSibling.firstChild,fmt(+price-0.03));
        else set(cell.nextElementSibling.firstChild,fmt(+price+0.03));
      },300);
      return transition("ready");
    } catch (err) {return block(err);}
  }
  function checkDraft() {
    guard();
    const row=read();
    check(row && row.account==="MOCK-1" && ["symbol","expiration","strike","option_type","code"]
      .every(k=>row[k]===s[k]) && row.code===toCode(row),"TICKET_CONTRACT");
    check(row.order_side===s.order_side,"SIDE_MISMATCH");
    check(row.quantity===s.quantity && inputs.quantity.value===String(s.quantity),"QUANTITY_MISMATCH");
    check(row.order_type===s.order_type && row.order_type==="LIMIT","ORDER_TYPE");
    check(limit.dataset.code===s.code && !limit.disabled && fault!=="tracking","LIMIT_UNSAFE");
    return row;
  }
  function openDraft(b) {
    timing.T7=now();
    const rec=caps.get(b);
    initial=rec.premium;
    const row={...rec,account:"MOCK-1",order_side:fault==="side"?"SELL TO OPEN":(rec.column==="ask"?"BUY TO OPEN":armed.side),
      quantity:fault==="quantity"?(s.quantity===1?2:1):s.quantity,order_type:fault==="market"?"MARKET":"LIMIT",limit:initial};
    if (fault==="contract") row.code=toCode({...rec,option_type:rec.option_type==="CALL"?"PUT":"CALL"});
    for (const [k,f] of Object.entries(inputs)) f.value=f.defaultValue=row[k];
    limit.dataset.code=row.code;limit.disabled=fault==="disabled";
    b.classList.add("hit");
    timing.T8=now();
    checkDraft();
    check(limit.value===initial && unobscured(limit),"LIMIT_HIDDEN");
    if(initial===fmt(s.limit_price)){
      timing.T10=now();transition("verified");
    }else transition("draft");
  }
  for (const name of ["pointerdown","mousedown","focus","mouseup","pointerup","click"]) {
    chain.addEventListener(name,e=>{
      if(stage!=="ready" || !e.target.matches("button")) return;
      try {
        log(e,targetColumn());
        guard();
        if(name==="pointerdown" && fault==="rerender") render(s.code);
        check(!read() && e.target===current && resolve()===current && current.dataset.target==="yes","BID_CHANGED");
        if (armed.strict) {
          check(e.isTrusted,"UNTRUSTED_CLICK");
          if (name==="pointerdown") trustedDown=e.button===0 && e.pointerType==="mouse";
          if (name==="click") check(trustedDown && e.button===0 && e.detail===1,"POINTER_REQUIRED");
        }
        if(name==="click")openDraft(e.target);
      } catch (err) {block(err);}
    },true);
  }
  for (const name of ["pointerdown","mousedown","focus","mouseup","click","keydown","beforeinput","input","change","blur"]) {
    limit.addEventListener(name,e=>{
      if(stage!=="draft") return;
      try {
        log(e,"limit");
        if(name==="focus" && e.isTrusted && document.activeElement===limit)limit.dataset.focused="yes";
        if(name==="blur")delete limit.dataset.focused;
        checkDraft();
        check(unobscured(limit),"LIMIT_HIDDEN");
        if (armed.strict) check(e.isTrusted,"UNTRUSTED_EDIT");
        if(name==="pointerdown") trustedField=e.isTrusted && e.button===0 && e.pointerType==="mouse";
        if(name==="click" || name==="focus") {
          check(inputCount===0 && limit.value===initial,"PRICE_CHANGED");
          limit.select();
          if (name==="click" && e.isTrusted && trustedField && document.activeElement===limit &&
              limit.selectionStart===0 && limit.selectionEnd===limit.value.length)
            limit.dataset.selected="yes";
        }
        if(name==="keydown" && e.key!=="Tab") {
          check(!e.altKey && !e.metaKey && !e.ctrlKey && /^[.0-9]$/.test(e.key),"KEY_BLOCKED");
          if (!inputCount && armed.strict) check(limit.dataset.selected==="yes" && limit.selectionStart===0 &&
            limit.selectionEnd===limit.value.length,"SELECTION_LOST");
          keyReady=e.isTrusted;
        }
        if(name==="beforeinput" || name==="input") {
          delete limit.dataset.selected;
          check(!armed.strict || (trustedField && keyReady && document.activeElement===limit &&
            e.inputType==="insertText"),"KEYBOARD_REQUIRED");
          if(name==="input") {
            keyReady=false; inputCount++;
            check(inputCount<=10 && /^(0|[1-9]\d{0,6})(\.\d{0,2})?$/.test(limit.value),"PRICE_FORMAT");
            typed=limit.value; limit.defaultValue=typed;
          }
        }
        if(name==="change" || name==="blur") {
          check(inputCount && typed===limit.value,"MISSING_INPUT");
          timing.T9=now();
          check(name==="change" || !armed.strict,"NO_CHANGE");
          if(fault==="limit")limit.value=limit.defaultValue=fmt(s.limit_price+0.01);
          check(checkDraft().limit_price===s.limit_price && limit.value===fmt(s.limit_price),"LIMIT_MISMATCH");
          timing.T10=now();
          transition("verified");
        }
      } catch (err) {e.preventDefault();block(err);}
    });
  }
  function reset() {
    if(active())return block("RESET_WHILE_ACTIVE");
    if(popup.open)popup.close();
    simulated=false; startCount=manualCount; lease="";s=null;current=null;typed="";fault="none";
    trustedField=trustedDown=keyReady=false;inputCount=0;timing={};events=[];
    for (const f of Object.values(inputs)) f.value=f.defaultValue="";
    delete limit.dataset.code;
    for(const key of ["elapsed","signal-id","request","instruction"])set($(key),"—");
    set($("trace"),"Pointer and edit events appear here. No key values are recorded.");
    render("SPY270115C00722000");
    return transition("idle");
  }
  const stop=()=>block("STOPPED");
  function emergency(e) {
    e.preventDefault();
    if (active()) {stop();window.dispatchEvent(new Event("qd-stop"));}
  }
  $("stop").addEventListener("pointerdown",emergency);
  $("stop").addEventListener("click",emergency);
  document.addEventListener("selectionchange",()=>{
    if (document.activeElement!==limit || limit.selectionStart!==0 || limit.selectionEnd!==limit.value.length)
      delete limit.dataset.selected;
  });
  $("reset").addEventListener("click",reset);
  for(const el of controls)el.addEventListener("change",()=>{if(active())block("CONTEXT_CHANGED");});
  document.addEventListener("visibilitychange",()=>{if(document.hidden && active())block("FOCUS_LOST");});
  window.addEventListener("blur",()=>{if(active())block("FOCUS_LOST");});
  for(const key of ["keydown","keyup","keypress"]) document.addEventListener(key,e=>{
    if(e.key==="Enter") {
      e.preventDefault();e.stopImmediatePropagation();
      if(stage==="draft")block("ENTER_BLOCKED");
    }
  },true);
  chain.addEventListener("wheel",e=>{
    if(stage!=="ready" || fault!=="virtual")return;
    e.preventDefault();
    render(s.code,Math.sign(e.deltaY)*5); block("ROW_RECYCLED");
  },{passive:false});
  $("simulate").onclick=e=>{
    if(e.isTrusted && stage==="idle" && read()===null) {simulated=true; openModal("Disconnected confirmation");}
  };
  $("accept").onclick=e=>{
    if(e.isTrusted && simulated && popup.open && stage==="idle" && !read()) {
      set($("count"),++manualCount+" mock confirmation(s)");popup.close();
    }
  };
  $("cancel").onclick=()=>popup.close();
  popup.addEventListener("close",()=>{simulated=false;});
  window.terminal=Object.freeze({arm,snapshot,reset,stop});
  reset();
})();
