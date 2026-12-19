"use strict";
// Injected in the isolated top frame, one request at a time. No page bridge,
// dynamic CSS input, key logging, quote clicks, form editing or network I/O.
function qdInspect(req) {
  const fail = error => ({ok:false,error});
  const origin = "https://trade.vanquishtrader.com";
  if (window !== window.top || location.origin !== origin)
    return fail("Use the Vanquish top-level tab.");
  if (!req || typeof req.token!=="string" || !/^[A-Za-z0-9_-]{16,96}$/.test(req.token))
    return fail("Invalid inspection session.");
  const {op,token} = req;
  // The isolated world survives several executeScript calls in one document.
  // Never put the session token, event queue or handles in the website DOM.
  const key=Symbol.for("qd.inspection.1");
  const state=globalThis[key] ??= {session:null,mark:null};
  const abort=()=>state.session?.close("Observation stopped.");
  const removeMark=()=>{
    if (!state.mark) return;
    clearTimeout(state.mark.timer);
    state.mark.node.remove();
    state.mark=null;
  };
  if (op==="cancel") {
    if (state.session?.token===token) abort();
    if (state.mark?.token===token) removeMark();
    return {ok:true};
  }

  const wrapper=".optionChainNew__wrapper";
  const group="li.list--itemGroup.list--itemGroup-level0";
  const dateClass=".optionChainNewHeadline__datesValue";
  const strikeCell=".optionChainNew__gridsContainer .optionChainNew__grid_strike table.table--main td";
  const tabs='[role="tab"]';
  const target=[
    "input","select",'[role="combobox"]',tabs,".widget-tab__container_active",dateClass,
    ".optionChainNew__headers th",".optionChainNew__upperHeader .optionChainNew__callsCol",
    ".optionChainNew__upperHeader .optionChainNew__putsCol",strikeCell
  ].join(",");
  const secret='[contenteditable]:not([contenteditable="false"]),[role=log],[role=dialog],'+
    '[aria-modal=true],[data-private],[data-sensitive],[data-secret],[role=alertdialog],'+
    '[role=menu],[role=alert],textarea,[type=password]';
  const privateHint=/(?:account|balance|user|login|passw|passwd|access|auth|secret|key|token|email|phone|card|otp|message|chat|pin(?:$|[-_ ])|billing|payme|profile|contact|credential|security|verification|session|one.time|credit)/i;
  const monthNames="Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
  const canonicalDate=v=>{
    const m=/^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) (\d{1,2}), (\d{2}|20\d{2})$/.exec(v);
    if (m) v="20"+m[3].slice(-2)+"-"+String(monthNames.indexOf(m[1])+1).padStart(2,"0")+"-"+m[2].padStart(2,"0");
    return /^20\d{2}-\d\d-\d\d$/.test(v) && Number.isFinite(Date.parse(v)) &&
      new Date(v).toISOString().slice(0,10)===v ? v : "";
  };
  const strike=v=>/^(?:\d{1,5}|\d{1,2},\d{3})(?:\.\d{1,3})?$/.test(v) &&
    +v.replace(",","")>0 ? String(+v.replace(",","")) : "";
  const ticker=v=>/^(SPXW?|SPY|QQQ)$/.test(v) ? v : "";
  const up=el=>el.parentElement || el.getRootNode().host;
  const short=el=>el?.textContent?.length<=50 ? (el.innerText || "").trim().replace(/\s+/g," ") : "";
  const attr=(el,key)=>(el.getAttribute(key)||"").trim();
  const label=el=>{
    const id=attr(el,"aria-labelledby");
    const linked=id && !/\s/.test(id) ? el.getRootNode().getElementById(id) : null;
    return attr(el,"aria-label") || short(linked) || short(el.labels?.[0]) || attr(el,"placeholder");
  };
  const login=()=>[...document.querySelectorAll('input[type=password],#submitLogin')]
    .some(el=>el.getClientRects().length && getComputedStyle(el).visibility==="visible");
  const visible=(el,offscreen=false)=>{
    if (!el?.isConnected || !el.getClientRects().length) return false;
    for (let p=el;p;p=up(p)) {
      if (p.matches('[hidden],[inert],[aria-hidden=true],[aria-busy=true]')) return false;
      const css=getComputedStyle(p);
      if (css.display==="none" || css.visibility!=="visible" || css.contentVisibility==="hidden" || +css.opacity===0) return false;
    }
    const b=el.getBoundingClientRect();
    if (b.width<=0 || b.height<=0) return false;
    if (offscreen) return true;
    const x=b.left+b.width/2,y=b.top+b.height/2;
    for(let n=el;n;){
      const root=n.getRootNode(), front=root.elementFromPoint(x,y);
      if (!front || !n.contains(front)) return false;
      n=root.host;
    }
    return true;
  };
  const active=()=>!document.hidden && location.origin===origin && !login();
  if (!active()) {
    abort();
    removeMark();
    return fail("Keep the signed-in Vanquish tab visible.");
  }

  // Only known, public control words are allowed in returned attributes.
  // Unknown classes, generated IDs, row keys, labels and arbitrary data are omitted.
  const stable=/^(?:optionChainNew__(?:wrapper|headers|upperHeader|grid_(?:head|strike|calls|puts)|callsCol|putsCol|gridsContainer)|optionChainNewHeadline__datesValue|table--(?:columnTitle|main)|scrollable--content|list--itemGroup(?:-level0|-opened)?|(?:option[-_ ]?)?chain|(?:search[-_ ]?)?(?:symbol|instrument|ticker)(?:[-_ ]?(?:search|input|field))?|search(?:box)?|expiration(?:[-_ ]?date)?|expiry|strike|bid|ask|calls?|puts?|options|quantity|qty|limit[-_ ]?price|order[-_ ]?type|side|time[-_ ]?in[-_ ]?force|duration)$/i;
  const stableAttr=v=>v.length<=60 && stable.test(v);
  const labels=new Map([
    ["symbol",/^(?:(?:search|find|select) )?(?:symbol|instrument|ticker|underlying)(?: search)?$/i],
    ["expiration",/^(?:expiration(?: date)?|expiry(?: date)?)$/i],
    ["option_type",/^(?:type|option type|call or put|call\/put)$/i],
    ["strike",/^strike(?: price)?$/i],["quantity",/^(?:quantity|qty)$/i],
    ["limit_price",/^limit price$/i],["order_side",/^(?:order )?side$/i],
    ["order_type",/^order type$/i],["time_in_force",/^(?:time in force|duration)$/i]
  ]);
  const fieldOf=name=>[...labels].find(([,re])=>re.test(name))?.[0];
  const paneOf=el=>el.closest(".optionChainNew__grid_calls")?"calls":
    el.closest(".optionChainNew__grid_puts")?"puts":el.closest(".optionChainNew__grid_strike")?"strike":"";
  const controlScope=el=>{
    const td=el.closest("td");
    if (!td) return null;
    const table=td.closest("table");
    if (!table || table.rows.length!==2 || table.rows[1]!==td.parentElement) return null;
    const hs=[...table.rows[0].cells];
    if (hs.length!==table.rows[1].cells.length || hs.length>20 ||
        hs.some(c=>c.tagName!=="TH" || c.rowSpan!==1 || c.colSpan!==1) ||
        [...table.rows[1].cells].some(c=>c.rowSpan!==1 || c.colSpan!==1)) return null;
    const names=hs.map(short);
    if (!["Symbol","Account","Side","Quantity","Order Type"].every(s=>names.filter(h=>h===s).length===1)) return null;
    return names[td.cellIndex];
  };
  function describe(el,offscreen=false,readFilters=false) {
    if (!el?.matches(target)) return null;
    const tag=el.localName;
    if (!["th","td","div","span","button","input","select","li","label","a"].includes(tag)) return null;
    for(let p=el;p;p=up(p)) {
      if (p.matches(secret) || !p.isConnected) return null;
      for(const key of ["id","class","aria-label","name","autocomplete","data-field","data-testid","placeholder"]){
        if (privateHint.test(attr(p,key))) return null;
      }
    }
    if (!visible(el,offscreen)) return null;
    const type=tag==="input"?el.type:tag==="select"?"select":tag==="button"?el.type:"";
    if ((tag==="input" && !["text","search","number"].includes(type)) ||
        (tag==="button" && type!=="button") || el.multiple ||
        (el.autocomplete && !["on","off"].includes(el.autocomplete))) return null;
    const inside=el.closest(wrapper);
    let field="",name="",text="",scope="chain",pane="",value="",context="";
    const role=attr(el,"role") || ({th:"columnheader",td:"cell",select:"combobox",
      input:type==="search"?"searchbox":type==="number"?"spinbutton":"textbox",button:"button"})[tag] || "generic";
    if (!["columnheader","cell","gridcell","combobox","textbox","searchbox","spinbutton","button","tab","generic","heading"].includes(role)) return null;
    if (el.matches(tabs) || el.matches(".widgetNew__container .widget-tab__container_active")) {
      if (el.closest("form,table") || el.matches("input,select")) return null;
      const widget=el.closest(".widgetNew__container");
      if (widget) {
        const chains=[...el.getRootNode().querySelectorAll(wrapper)].filter(e=>visible(e,true));
        if (chains.length!==1) return null;
        const proof=widgetEvidence(chains[0]);
        if (!proof?.root || proof.semantic!==el) return null;
        field="chain";scope="navigation";name=text="Option Chain";value="selected";
      } else {
        const title=attr(el,"aria-label") || short(el);
        if (!/^(?:options|option chain)$/i.test(title) || (short(el) && !/^(?:options|option chain)$/i.test(short(el))) ||
            el.closest("form,table") || el.matches("input,select")) return null;
        if (!el.getRootNode().querySelector(wrapper)) return null;
        field="chain";scope="navigation";name=title;text=short(el);
        value=attr(el,"aria-selected")==="true"?"selected":"";
      }
      context=el.matches(tabs)?tabs:".widget-tab__container_active";
    } else if (inside && el.matches(dateClass)) {
      value=canonicalDate(short(el));
      if (!value || !el.closest(group)) return null;
      field="expiration";text=short(el);name=text;context=dateClass;
    } else if (inside && el.matches(strikeCell)) {
      value=strike(short(el));
      if (!value || !el.closest(group) || !el.closest('tr[data-row-id]')) return null;
      field="strike";text=short(el);name=text;pane="strike";context=strikeCell;
    } else if (inside && tag==="th") {
      const title=short(el);
      pane=paneOf(el);
      if (!el.closest(".optionChainNew__grid_head") || !pane) return null;
      if (pane==="strike" && /^strike$/i.test(title)) field="strike";
      if (pane!=="strike" && /^(?:bid|ask)$/i.test(title)) field="quote";
      if (!field) return null;
      text=name=title;context=".optionChainNew__grid_head.optionChainNew__grid_"+pane+" th";
    } else if (inside && el.closest(".optionChainNew__upperHeader")) {
      if (el.classList.contains("optionChainNew__callsCol") && /^calls$/i.test(short(el))) value="CALL";
      if (el.classList.contains("optionChainNew__putsCol") && /^puts$/i.test(short(el))) value="PUT";
      if (!value) return null;
      field="option_type";text=name=short(el);context=".optionChainNew__upperHeader";
    } else if (el.matches(":is(.widgetNew__header,.adaptive-toolbar__widget-header) .multiasset-suggest__container input")) {
      const hosts=[...el.getRootNode().querySelectorAll(wrapper)].filter(e=>visible(e,true));
      const proof=hosts.length===1 && widgetEvidence(hosts[0]);
      if (!proof?.root || proof.search!==el) return null;
      field="symbol";name="Add Symbol...";
      context=(proof.info.adaptive?".adaptive-toolbar__widget-header":".widgetNew__header")+" .multiasset-suggest__container input";
      if (readFilters) value=proof.root;
    } else if (el.matches("input,select,[role=combobox]")) {
      const ticketHeading=controlScope(el);
      const ticket=el.closest('[aria-label="Order Entry" i],[aria-label="Order ticket" i]');
      if (ticketHeading || ticket) scope="ticket";
      else if (!inside || el.closest("table,form")) return null;
      const declared=label(el);
      name=ticketHeading || declared;
      field=fieldOf(name);
      if (!field || (declared && fieldOf(declared)!==field) || (el.closest("td") && !ticketHeading)) return null;
      if (scope==="chain" && (!["symbol","expiration","option_type","strike"].includes(field) ||
          (field==="symbol" && (!["text","search"].includes(type) || tag!=="input")))) return null;
      context=scope==="chain"?wrapper+" "+tag:ticketHeading?"table td "+tag:'[aria-label="Order Entry" i] '+tag;
      // No ticket or form values are ever read. Read only validated chain filters.
      if (readFilters && scope==="chain" && field==="symbol") value=ticker(el.value.trim().toUpperCase());
      if (readFilters && scope==="chain" && tag==="select" && field==="expiration") value=canonicalDate(short(el.selectedOptions[0]));
      if (readFilters && scope==="chain" && tag==="select" && field==="strike") value=strike(short(el.selectedOptions[0]));
      if (readFilters && scope==="chain" && tag==="select" && field==="option_type") {
        const v=short(el.selectedOptions[0]).toUpperCase();
        value=["CALL","PUT"].includes(v)?v:"";
      }
    } else return null;
    const id=stableAttr(el.id)?el.id:"";
    const classes=[...el.classList].filter(stableAttr).sort().slice(0,6);
    const data={};
    for(const k of ["data-testid","data-field","data-role","data-column"]){
      const v=attr(el,k);
      if (stableAttr(v)) data[k]=v;
    }
    const parent=up(el);
    if (!parent) return null;
    const parentTag=/^(div|label|span|td|tr|th|li|section|header|main|nav|body|button|form|ul|article)$/.test(parent.localName)?parent.localName:"container";
    const parentClasses=[...parent.classList].filter(stableAttr).sort().slice(0,3);
    const selectors=[];
    if (name && name===attr(el,"aria-label") && fieldOf(name)) selectors.push(tag+'[aria-label="'+name+'"]');
    if (role===attr(el,"role")) selectors.push(tag+'[role="'+role+'"]');
    for(const [k,v] of Object.entries(data)) selectors.push(tag+'['+k+'="'+v+'"]');
    if (id) selectors.push("#"+CSS.escape(id));
    if (classes.length) selectors.push(tag+"."+classes.map(c=>CSS.escape(c)).join("."));
    if (context && context!==".optionChainNew__upperHeader") selectors.push(context);
    if (type && tag==="input") selectors.push('input[type="'+type+'"]');
    if (parentTag!=="container") selectors.push(parentTag+" > "+tag);
    selectors.push(tag);
    const enabled=!el.matches(":disabled,[readonly]") && !el.closest('[aria-disabled="true"]');
    const behavior=scope!=="ticket" && !(field==="chain" && el.closest(".widgetNew__container")) && field!=="quote" && field!=="option_type" && name!=="Add Symbol..." &&
      !el.closest("form") ? "scroll" : "observe";
    const element={schema:1,version:1,field,tag,text,name,role,id,classes,data,type,enabled,visible:true,
      parent:[parentTag,...parentClasses].join("."),frame:"top",shadow:el.getRootNode()===document?"none":"open",
      selectors:[...new Set(selectors)].slice(0,9),scope,pane,behavior};
    return {element,value,node:el};
  }
  function highlight(el,delay) {
    removeMark();
    const b=el.getBoundingClientRect();
    const node=document.createElement("div");
    node.inert=true;
    node.setAttribute("aria-hidden","true");
    for(const [k,v] of Object.entries({all:"initial",position:"fixed","pointer-events":"none",
      left:b.left+"px",top:b.top+"px",width:b.width+"px",height:b.height+"px",
      "box-sizing":"border-box","z-index":"2147483647",outline:"3px solid #07c9b5",
      "border-radius":"3px","box-shadow":"0 0 0 5px #152e47"})) node.style.setProperty(k,v,"important");
    document.documentElement.append(node);
    state.mark={node,token,timer:setTimeout(removeMark,delay)};
  }
  function eventTarget(event) {
    for(const n of event.composedPath()) {
      if (!(n instanceof Element)) continue;
      if (n.matches(target)) return n;
      if (n.matches("button,a,textarea,input,select,[role=button],form,iframe,[contenteditable]")) break;
    }
    return null;
  }
  function installSession(kind,done) {
    const ac=new AbortController();
    const options={capture:true,passive:true,signal:ac.signal};
    const steps=[];
    const session={token,kind,steps,paused:false,close};
    const lifespan=setTimeout(()=>close("Observation expired."),kind==="pick"?20000:90000);
    let pending=null, timer=null;
    function unarm() {
      clearTimeout(timer);
      pending=null;
      if (state.mark?.token===token) removeMark();
    }
    function close(reason,element) {
      if (state.session!==session) return;
      ac.abort();
      unarm();
      clearTimeout(lifespan);
      state.session=null;
      done?.(element ? {ok:true,element} : fail(reason));
    }
    state.session=session;
    const lost=()=>close("Tab, session or document changed.");
    for(const name of ["pagehide","popstate","hashchange"]) window.addEventListener(name,lost,options);
    window.navigation?.addEventListener("currententrychange",lost,options);
    document.addEventListener("visibilitychange",()=>{if(document.hidden) lost();},options);
    if (kind==="pick") {
      function hover(event) {
        if(!event.isTrusted || event.buttons) return;
        const el=eventTarget(event);
        if (el===pending) return;
        unarm();
        if (!el || !describe(el)) return;
        pending=el;
        const {clientX,clientY}=event;
        highlight(el,1000);
        timer=setTimeout(()=>{
          if (!active()) return lost();
          const found=describe(el);
          if (!found || !el.contains(el.getRootNode().elementFromPoint(clientX,clientY))) return unarm();
          close("",found.element);
        },900);
      }
      window.addEventListener("pointerover",hover,options);
      for(const name of ["pointerout","pointerdown","pointercancel","scroll","resize","blur"])
        window.addEventListener(name,unarm,options);
      return;
    }
    function record(event) {
      if (!event.isTrusted || session.paused || steps.length>=50) return;
      const el=eventTarget(event);
      if (!el || (event.type==="click" && !el.matches(tabs+","+dateClass))) return;
      if (!active()) return lost();
      const found=describe(el);
      if (!found?.element.enabled) return;
      const element=found.element;
      const {field,scope}=element;
      let action="verify";
      if (event.type==="click") {
        if (scope==="ticket" || el.closest("td,table,form,button[type=submit]")) return;
        if (field==="chain") action=element.behavior==="observe"?"verify":"navigate";
        else if (field==="expiration" && el.matches(dateClass)) {
          action="select";
          element.name=element.text="$expiration";
        } else return;
      } else if (scope==="chain") {
        if (field==="symbol") action=element.behavior==="observe"?"verify":"enter";
        else if (el.localName==="select") action="select";
        else return;
      }
      steps.push({action,field,element});
      if (steps.length>=50) session.paused=true;
    }
    window.addEventListener("change",record,options);
    window.addEventListener("click",record,options);
  }
  if (op==="pick" || op==="record") {
    if (state.session) return fail("Stop the current observation first.");
    removeMark();
    if (op==="pick") return new Promise(done=>installSession("pick",done));
    installSession("record");
    return {ok:true,steps:[],paused:false};
  }
  if (["pause","resume","stop","drain"].includes(op)) {
    const s=state.session;
    if (s?.kind!=="record" || token!==s.token) return fail("Recording expired or unavailable.");
    if (op==="pause") s.paused=true;
    if (op==="resume") {
      if (s.steps.length>=50) return fail("Step limit reached. Stop and save.");
      s.paused=false;
    }
    if (op==="stop") s.close();
    return {ok:true,steps:s.steps.slice(),paused:s.paused};
  }

  // Profiles contain human-readable selector suggestions. Never pass stored or
  // caller-supplied selectors into querySelector. Recompute the semantic match
  // from the packaged allowlist and compare the fingerprint as plain data.
  const vars=req.variables||{};
  const expired=()=>req.expires!==undefined && (!Number.isFinite(req.expires) || Date.now()>=req.expires);
  const expiryError=()=>({ok:false,code:"EXPIRED",error:"Signal expired. Request a fresh signal."});
  function roots() {
    const list=[document];
    let count=0;
    for (const root of list) {
      const walker=document.createTreeWalker(root,NodeFilter.SHOW_ELEMENT);
      while(walker.nextNode()){
        if (++count>40000 || list.length>24) return null;
        if (walker.currentNode.shadowRoot) list.push(walker.currentNode.shadowRoot);
      }
    }
    return list;
  }
  // Both injected functions are serialized independently by Chrome. Use the
  // same widget checks in both, without page state or a shared global.
  function widgetEvidence(chain) {
    const owner=".widgetNew__container", head=".widgetNew__header";
    const widget=chain?.closest(owner);
    if (!widget) return null;
    // Only a legacy shell may use the inline-title fallback.
    if (!widget.querySelector(".widget-tab__container_active,.multiasset-suggest__container,.optionChainNew__upperTable,[role=tablist]")) return null;
    const info={};
    function reject(reason,message) {
      return {root:"",nodes:[],info:{...info,reason},note:"Chain identity · "+message};
    }
    function rendered(el) {
      if (!el.getClientRects().length || el.closest('[hidden],[inert],[aria-hidden=true],[aria-busy=true]')) return false;
      for (let p=el;p;p=p.parentElement) {
        const style=getComputedStyle(p);
        if (style.display==="none" || style.visibility!=="visible" ||
            style.contentVisibility==="hidden" || +style.opacity===0) return false;
      }
      const r=el.getBoundingClientRect();
      return r.width>0 && r.height>0;
    }
    const owned=el=>el?.closest(owner)===widget;
    const all=selector=>[...widget.querySelectorAll(selector)].filter(el=>owned(el)&&rendered(el));
    function center(el) {
      const r=el.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;
      if (x<0 || x>=innerWidth || y<0 || y>=innerHeight) return "outside";
      return el.contains(el.getRootNode().elementFromPoint(x,y))?"clear":"covered";
    }
    const adaptiveHeader=".adaptive-toolbar__widget-header";
    const kit=".tab-component__tab_active___third-party-legacy-react-kit-components-tabs-theme-";
    const kitBase=".tab-component__tab___third-party-legacy-react-kit-components-tabs-theme-";
    const ticket='table,form,[aria-label="Order Entry" i],[aria-label="Order ticket" i],.orderEntry,.order-entry';
    const markers=all(kit);
    const baseTabs=all(kitBase);
    info.innerActive=markers.length;
    const sets={
      chain:all(".optionChainNew__wrapper"),
      activeTab:all(".widget-tab__container_active"),
      symbolField:all(":is("+head+","+adaptiveHeader+") .multiasset-suggest__container input")
        .filter(el=>!el.closest(ticket)),
      underlyingHeading:all(".optionChainNew__upperTable .optionChainNew__grid-header"),
      underlyingSymbol:all(".optionChainNew__upperTable .aggregationBlock__symbol")
    };
    // Offscreen duplicates are still candidates. Never choose one by position.
    const names={chain:"option chain",activeTab:"active tab",symbolField:"Add Symbol field",
      underlyingHeading:"Underlying heading",underlyingSymbol:"Underlying symbol"};
    for (const [key,list] of Object.entries(sets)) {
      info[key]={rendered:list.length,clear:list.filter(e=>center(e)==="clear").length};
    }
    for (const [key,list] of Object.entries(sets)) {
      if (list.length!==1) return reject(key+"Count","Expected one "+names[key]+", found "+list.length+".");
    }
    const [tab]=sets.activeTab,[search]=sets.symbolField,[heading]=sets.underlyingHeading,[symbol]=sets.underlyingSymbol;
    if (sets.chain[0]!==chain) return reject("wrongChain","The visible chain changed.");
    for (const key of ["activeTab","symbolField","underlyingHeading","underlyingSymbol"]) {
      const hit=center(sets[key][0]);
      if (hit!=="clear") return reject(key+"Center","The "+names[key]+" is "+(hit==="outside"?"outside the view.":"covered."));
    }
    const adaptive=search.closest(adaptiveHeader);
    const nested=markers[0];
    info.adaptive=!!adaptive;
    // The adaptive layout uses two nested active markers instead of ARIA.
    // Both must identify one rendered tab. Blank ticket inputs are never read.
    if (adaptive || markers.length || baseTabs.length) {
      if (markers.length!==1 || !tab.contains(nested) || tab===nested ||
          nested.closest(".widget-tab__container_active")!==tab ||
          (nested.closest(".widget-tab__container") && nested.closest(".widget-tab__container")!==tab))
        return reject("innerActive","The outer and inner active tabs disagree or are incomplete.");
      if (center(nested)!=="clear") return reject("innerCovered","The active caption is covered or offscreen.");
    }
    const tabHeader=tab.closest(head) || (adaptive && widget);
    const fieldHeader=adaptive || search.closest(head);
    const upper=heading.closest(".optionChainNew__upperTable");
    if (!owned(tabHeader) || !owned(fieldHeader) || !owned(upper) ||
        upper!==symbol.closest(".optionChainNew__upperTable") ||
        !upper.contains(symbol.closest("table.table--main")) || chain.contains(symbol) || chain.contains(search))
      return reject("owner","The header, symbol or Underlying row belongs to another region.");
    if (heading.innerText.trim()!=="Underlying") return reject("heading","The Underlying header is unrecognized.");
    if (search.type!=="text" || !(adaptive ? /^Add Symbol(?:\.\.\.|…)?$/.test(search.placeholder) : search.placeholder==="Add Symbol...") ||
        search.matches(':disabled,[readonly],[aria-labelledby]') ||
        /passw|token|secret|account|login|email|credential|auth|one.time|credit|session/i.test(search.id+" "+search.name) ||
        !["","off","on"].includes(search.autocomplete) ||
        !["","Add Symbol","Add Symbol...","Search symbol"].includes(search.getAttribute("aria-label")||"") ||
        search.closest('form,table,[aria-expanded=true],[aria-disabled=true],[role=dialog],[role=menu],[data-private],[data-sensitive],[data-secret],[contenteditable=true]'))
      return reject("fieldType","Add Symbol is not a verified symbol field.");
    const root=symbol.innerText.trim().toUpperCase();
    info.symbolsAgree=/^(SPY|QQQ|SPXW?)$/.test(root) && search.value.trim().toUpperCase()===root;
    if (!info.symbolsAgree) return reject("symbol","Add Symbol and Underlying must show the same supported symbol.");
    const related=el=>el===tab || tab.contains(el) || el.contains(tab);
    const roles=all("[role=tab]").filter(related);
    if (roles.length>1) return reject("tabRole","More than one semantic tab owns the active marker.");
    const semantic=roles[0]||tab;
    const list=semantic.closest("[role=tablist]");
    const stateNodes=all(":is([role=tab],.widget-tab__container,.widget-tab__container_active,"+kit+","+kitBase+")[aria-selected]").filter(e=>{
      const group=e.closest("[role=tablist]");
      // An independent display-mode tablist cannot select a chain.
      return !group || !list || group===list || group.querySelector(".widget-tab__container") ||
        /^option chain\b/i.test(e.innerText.trim()) || /^option chain\b/i.test(e.getAttribute("aria-label")||"");
    });
    const selected=stateNodes.filter(e=>e.getAttribute("aria-selected")==="true");
    info.selection=stateNodes.length?"conflict":"absent";
    if (stateNodes.length) {
      if (selected.length!==1 || !related(selected[0]) ||
          stateNodes.some(e=>e.getAttribute("aria-selected")!==(related(e)?"true":"false")))
        return reject("selectedTab","The active marker and selected tab disagree.");
      info.selection="agrees";
    }
    const activeNodes=new Set([tab,semantic,...markers]);
    if ([...activeNodes].some(el=>el.closest('[aria-disabled=true],[disabled]')))
      return reject("disabledTab","The active tab is disabled.");
    const nodes=[widget,tabHeader,fieldHeader,upper,...activeNodes,...selected,search,heading,symbol];
    // Keep ARIA relationships local. Raw IDs never enter the result or export.
    function uniqueRef(id) {
      if (!id || id.length>128 || /\s/.test(id)) return null;
      const hits=widget.getRootNode().querySelectorAll("#"+CSS.escape(id));
      return hits.length===1 && owned(hits[0]) ? hits[0] : null;
    }
    const panel=chain.closest('[role=tabpanel]');
    if (panel && owned(panel)) {
      nodes.push(panel);
      if (panel.hasAttribute("aria-labelledby")) {
        const ref=uniqueRef(panel.getAttribute("aria-labelledby").trim());
        if (!activeNodes.has(ref)) return reject("panelLabel","Another tab labels the chain panel.");
      }
    }
    for (const el of activeNodes) {
      if (!el.hasAttribute("aria-controls")) continue;
      const target=uniqueRef(el.getAttribute("aria-controls").trim());
      if (!target || target===widget || !target.contains(chain) || !rendered(target) ||
          (panel && owned(panel) && target!==panel && !panel.contains(target)))
        return reject("controls","The selected tab does not own the displayed chain.");
      nodes.push(target);
    }
    // Only exact allowed captions. No free-form title or accessible text leaves this function.
    const caption=/^Option Chain(?:\s*[•·:|–-]\s*(SPXW?|SPY|QQQ)|\s+(SPXW?|SPY|QQQ))?$/i;
    let explicit=false;
    function accepts(raw,short=false,requireTicker=false) {
      const value=raw.trim().replace(/\s+/g," ");
      const m=caption.exec(value);
      if (!m && !(short && /^(SPXW?|SPY|QQQ)$/i.test(value))) return false;
      const found=m?(m[1]||m[2]||""):value;
      if (found) explicit=true;
      return found ? found.toUpperCase()===root : !requireTicker;
    }
    // Some kit captions use two inline spans with a CSS gap and no text separator.
    // Only accept a literal pair of visible tokens within the active marker.
    function captionText(el) {
      const raw=el.innerText.trim();
      if (!/^Option Chain(?:SPXW?|SPY|QQQ)$/i.test(raw)) return raw;
      const parts=[...el.querySelectorAll("span")].filter(e=>!e.childElementCount && rendered(e) && e.innerText.trim());
      if (parts.length!==2 || parts[0].innerText.trim()!=="Option Chain" ||
          parts[1].innerText.trim().toUpperCase()!==root) return raw;
      nodes.push(...parts);
      return "Option Chain "+root;
    }
    if (!accepts(captionText(tab))) return reject("tabText","The active title is unsupported or names another symbol.");
    info.titleHasSymbol=explicit;
    // The matching ticker must be painted inside the active kit marker itself.
    if (adaptive && !accepts(captionText(nested),true,true))
      return reject("innerCaption","The active inner tab must display the matching ticker.");
    for (const el of activeNodes) {
      if (el!==tab && el.innerText.trim() && !accepts(captionText(el),true))
        return reject("tabText","The active tab has a conflicting caption.");
      for (const attr of ["aria-label","title"]) {
        if (el.hasAttribute(attr) && !accepts(el.getAttribute(attr),true))
          return reject("tabLabel","The active tab label is unverified or names another symbol.");
      }
      if (el.hasAttribute("aria-labelledby")) {
        const ids=el.getAttribute("aria-labelledby").trim().split(/\s+/);
        if (ids.length>2 || !ids[0]) return reject("labelRef","The active tab label is ambiguous.");
        const refs=ids.map(uniqueRef);
        if (refs.some(ref=>!ref || !tabHeader.contains(ref) || !rendered(ref) ||
            ref.closest("form,input,table,[data-private],[data-sensitive],[data-secret]")) ||
            !accepts(refs.map(e=>e.innerText).join(" "),true))
          return reject("labelRef","The active tab label could not be verified.");
        nodes.push(...refs);
      }
    }
    // A caption next to the active role is evidence only inside a one-tab group.
    const parent=semantic.parentElement;
    if (parent?.parentElement?.matches('[role=tablist]') && parent.querySelectorAll('[role=tab]').length===1) {
      for (const label of parent.children) {
        if (label===semantic || !rendered(label) || !label.innerText.trim()) continue;
        if (!accepts(label.innerText,true)) return reject("tabTicker","The adjacent active ticker disagrees.");
        nodes.push(label);
      }
    }
    info.tabHasSymbol=explicit;
    // Nested sibling headers require a shared header inside this very widget,
    // a positively selected tab and a corroborating ticker.
    const fieldTab=search.closest("[role=tab],.widget-tab__container");
    if (fieldTab && !related(fieldTab))
      return reject("headerOwner","The symbol field belongs to another tab.");
    if (adaptive) {
      info.header="adaptive";
      if (!explicit || !nested || !owned(adaptive) || adaptive.closest(ticket) ||
          all(adaptiveHeader).filter(el=>!el.closest(ticket) && el.querySelector(".multiasset-suggest__container")).length!==1)
        return reject("adaptiveOwner","A single adaptive toolbar and matching active ticker are required.");
    } else {
      let common=tabHeader;
      while (common && owned(common) && !common.contains(search)) common=common.parentElement?.closest(head);
      info.header=common===tabHeader?"direct":owned(common)?"shared":"unlinked";
      if (!owned(common) || (common!==tabHeader && (!explicit || info.selection!=="agrees")))
        return reject("headerOwner","The symbol field cannot be tied to the selected tab.");
      nodes.push(common);
    }
    for (const n of chain.querySelectorAll("div,span,label,h1,h2,h3,h4,[role=heading]")) {
      if (n.closest("table") || n.childElementCount>4 || n.textContent.length>64 ||
          !/option chain/i.test(n.textContent) || !rendered(n)) continue;
      if (!accepts(n.innerText)) return reject("inlineTitle","A title inside the chain conflicts with the active symbol.");
    }
    nodes.push(info.selection,info.titleHasSymbol,info.tabHasSymbol);
    return {root,tab,semantic,search,nodes,info};
  }
  function rootOf(container,proof=widgetEvidence(container)) {
    if (!container) return "";
    if (proof) return proof.root;
    const owner=container.closest(".widgetNew__container");
    for(let n=container;n;n=n.parentElement) {
      if (owner && !owner.contains(n)) break;
      if(n!==container && n.querySelectorAll(wrapper).length!==1) break;
      const candidates=new Set();
      for (const el of n.querySelectorAll("div,span,label,h1,h2,h3,h4,[role=heading]")) {
        if (el.childElementCount>4 || el.closest("table") || el.textContent.length>60 ||
            el.closest(".widgetNew__container")!==owner) continue;
        const m=/^option chain\s*[•·:|–-]\s*(SPXW?|SPY|QQQ)$/i.exec(short(el));
        if (m && visible(el)) candidates.add(m[1].toUpperCase());
      }
      if (candidates.size) return candidates.size===1 ? [...candidates][0] : "";
    }
    return "";
  }
  function index(views) {
    if (typeof vars.symbol!=="string" || !ticker(vars.symbol)) return fail("Unsupported exact option root.");
    const chains=views.flatMap(v=>[...v.querySelectorAll(wrapper)]).filter(el=>visible(el,true));
    if (chains.length!==1) return fail("Show one unambiguous option chain.");
    const el=chains[0];
    const proof=widgetEvidence(el);
    if (proof && !proof.root) return fail(proof.note+" Check the active Option Chain and Underlying.");
    const titles=rootOf(el,proof);
    if (!titles) return fail("Show one visible option chain title.");
    if (titles!==vars.symbol) return fail("Displayed chain symbol differs. Search manually.");
    const filters=[...el.querySelectorAll("input")].map(e=>describe(e,false,true))
      .filter(found=>found?.element.scope==="chain" && found.element.field==="symbol");
    if (filters.length>1 || filters.some(found=>found.value!==titles))
      return fail("Symbol search and chain title disagree.");
    return {ok:true,value:titles,verified:true};
  }
  // Locate the strike center, never a price cell. Scrolling is an explicit
  // navigation request. The full quote reader still has to validate the prices.
  function locate() {
    const {symbol,expiration,option_type:right}=vars;
    const targetStrike=["string","number"].includes(typeof vars.strike) ? strike(String(vars.strike)) : "";
    const bad=(code,error)=>({ok:false,code,error});
    const success=()=>expired()?expiryError():{ok:true,value:true,verified:true};
    if (typeof symbol!=="string" || !ticker(symbol) || !targetStrike ||
        typeof expiration!=="string" || canonicalDate(expiration)!==expiration ||
        !["CALL","PUT"].includes(right)) return bad("INVALID","Provide an exact option contract.");
    const check=(ok,code="AMBIGUOUS",error="Unverified option chain structure.")=>{
      if (!ok) throw bad(code,error);
    };
    const one=(base,sel)=>{
      const list=base.querySelectorAll(sel);
      check(list.length===1);
      return list[0];
    };
    const scan=()=>{
      try {
        check(active(),"CANCELLED","Tab or login changed.");
        const views=roots();
        check(views);
        const chains=views.flatMap(v=>[...v.querySelectorAll(wrapper)]).filter(e=>visible(e,true));
        if (!chains.length) return bad("NO_CHAIN","No split chain. Check the full contract code.");
        const chain=chains[0];
        check(chains.length===1 && visible(chain,true) && !chain.closest("form"));
        const proof=widgetEvidence(chain);
        check(!proof || proof.root,"AMBIGUOUS",proof?.note || "Check the active Option Chain, Add Symbol and Underlying.");
        const title=rootOf(chain,proof);
        check(title===symbol || (title==="SPX" && symbol==="SPXW"),
          "MISMATCH","Wrong underlying. Open the requested chain.");
        check(!chain.querySelector('[data-virtualized=true],[data-placeholder=true],[aria-busy=true]'),
          "AMBIGUOUS","Chain is updating or virtualized.");
        const filters=[...chain.querySelectorAll("input")].map(e=>describe(e,false,true))
          .filter(e=>e?.element.scope==="chain" && e.element.field==="symbol");
        check(filters.length<=1 && filters.every(e=>e.value===title),"MISMATCH","Symbol and chain title disagree.");
        const expanded=[...chain.querySelectorAll(group+".list--itemGroup-opened")].filter(g=>{
          const date=one(g,dateClass);
          return visible(date,true) && canonicalDate(short(date))===expiration;
        });
        check(expanded.length,"MISSING","Open the exact expiration.");
        check(expanded.length===1);
        const owner=expanded[0], body=one(owner,".optionChainNew__gridsContainer");
        const heads=one(chain,".optionChainNew__headers");
        check(body.querySelectorAll("table.table--main").length===3 && !body.closest("[data-virtualized=true]"));
        const nodes=[chain,owner,body,...(proof?.nodes||[])], keys=[], targets=[];
        let rootProof=title!=="SPX";
        const metadata=(el,side="",applies=!side || side===right || side==="STRIKE")=>{
          for (const k of ["data-root","data-option-root"]) if (el.hasAttribute(k)) {
            check(attr(el,k).toUpperCase()===symbol,"MISMATCH","Option roots differ.");
            // A sibling side can contradict a match but cannot prove the
            // requested index series. The underlying title alone is ambiguous.
            if (applies && (k==="data-option-root" || el!==chain)) rootProof=true;
          }
          for (const k of ["data-expiration","data-expiry","data-expiration-date"]) if (el.hasAttribute(k))
            check(canonicalDate(attr(el,k))===expiration,"MISMATCH","Expirations differ.");
          if (!side) return;
          for (const k of ["data-strike","data-strike-price"]) if (el.hasAttribute(k))
            check(strike(attr(el,k))===targetStrike,"MISMATCH","Strikes differ.");
          for (const k of ["data-side","data-right","data-option-type"]) if (el.hasAttribute(k))
            check([side,side[0],side+"S"].includes(attr(el,k).toUpperCase()),"MISMATCH","Option types differ.");
          for (const k of ["data-symbol","data-instrument","data-option-symbol","data-occ","data-contract"]) {
            if (!el.hasAttribute(k)) continue;
            const code=attr(el,k).toUpperCase().replace(/\s/g,"");
            const prefix=symbol+expiration.replace(/-/g,"").slice(2)+side[0];
            check(side!=="STRIKE" && (code===prefix+String(Math.round(+targetStrike*1000)).padStart(8,"0") ||
              (code.startsWith("."+prefix) && strike(code.slice(prefix.length+1))===targetStrike)),
              "MISMATCH","Explicit contract differs.");
            if (side===right) rootProof=true;
          }
        };
        for (const el of [chain,owner,body,one(owner,dateClass)]) metadata(el);
        let center, targetKey;
        for (const pane of ["strike","calls","puts"]) {
          const cls=".optionChainNew__grid_"+pane;
          const grid=one(body,(pane==="strike"?"":".scrollable--content")+cls);
          const head=one(heads,".optionChainNew__grid_head"+cls);
          const table=one(grid,"table.table--main");
          const side=pane==="strike"?"STRIKE":pane==="calls"?"CALL":"PUT";
          for(const part of [grid,head,table]) metadata(part,"",side===right || side==="STRIKE");
          check([grid,head].every(e=>["calls","strike","puts"].filter(p=>e.classList.contains("optionChainNew__grid_"+p)).length===1));
          if (pane!=="strike") {
            const band=one(heads,".optionChainNew__upperHeader > .optionChainNew__"+pane+"Col");
            check(short(band).toLowerCase()===pane && visible(band));
          }
          const rows=[...table.rows];
          check(rows.length>1 && rows.length<=500 &&
            (!table.hasAttribute("aria-rowcount") || +attr(table,"aria-rowcount")===rows.length));
          const map=new Map(),strikes=new Set();
          for (const row of rows) {
            const id=attr(row,"data-row-id");
            check(/^\d{1,24}$/.test(id) && !map.has(id) && !row.closest('[aria-hidden=true],[hidden]'));
            map.set(id,row);
            if (pane==="strike") {
              const cell=row.cells[0], n=strike(short(cell));
              check(n && row.cells.length===1 && !strikes.has(n));
              strikes.add(n);
              if (n===targetStrike) {center=cell;targetKey=id;}
            }
          }
          if (pane==="strike") {
            check(center,"MISSING","Exact strike is absent from the expanded series.");
            check(![...map.keys()].every(id=>+id<=rows.length),"AMBIGUOUS","Row numbers cannot identify strikes.");
            // A permutation of strike IDs can have zero positional matches.
            if ([...map.keys()].some(id=>strikes.has(strike(id)))) {
              check([...map].every(([id,row])=>strike(id)===strike(short(row.cells[0]))),
                    "AMBIGUOUS","Strike and row ID disagree.");
            }
            keys.push(...map.keys());
          }
          check(keys.length===map.size && keys.every(id=>map.has(id)));
          const row=map.get(targetKey), anchor=center.getBoundingClientRect();
          const cells=[...row.cells];
          check(row.closest(group)===owner && cells.every(e=>e.colSpan===1 && e.rowSpan===1));
          metadata(row,side);
          for(const cell of cells) metadata(cell,side);
          nodes.push(grid,row);
          for (const label of (pane==="strike"?["strike"]:["bid","ask"])) {
            const found=[...head.querySelectorAll("th")].filter(e=>short(e).toLowerCase()===label);
            check(found.length===1 && visible(found[0]));
            const h=found[0].getBoundingClientRect(), x=h.left+h.width/2;
            const peers=cells.filter(e=>{const r=e.getBoundingClientRect();return r.left<=x && x<r.right;});
            check(peers.length===1 && !targets.includes(peers[0]) && visible(peers[0],true));
            const b=peers[0].getBoundingClientRect();
            check(Math.abs(b.top-anchor.top)<=2 && Math.abs(b.height-anchor.height)<=2);
            targets.push(peers[0]);
          }
        }
        check(rootProof,"AMBIGUOUS","SPX chain title needs explicit SPX or SPXW root evidence.");
        const exposed=targets.every(e=>visible(e));
        if (!exposed) {
          // Never move a blocked row, a partially hidden quote pane or a trade
          // widget. Permit only a common vertical clip of all verified cells.
          const box=center.getBoundingClientRect(), y=box.top+box.height/2;
          let clipped=false;
          for (let p=up(center);p && p!==chain;p=up(p)) {
            if (!["auto","scroll"].includes(getComputedStyle(p).overflowY) ||
                p.scrollHeight<=p.clientHeight) continue;
            const rect=p.getBoundingClientRect();
            if (y<rect.top || y>=rect.bottom) clipped=true;
          }
          check(clipped && !center.closest("button,[role=button],a,form,[contenteditable]") &&
            ![...document.querySelectorAll('[aria-modal=true],dialog[open]')].some(e=>visible(e,true)) &&
            targets.every(el=>{
              const rect=el.getBoundingClientRect(),x=rect.left+rect.width/2;
              return x>=0 && x<innerWidth && !visible(el);
            }),"MANUAL","Chain obstructed. Reveal the row and both price panes manually.");
        }
        return {ok:true,center,nodes:nodes.concat(targets),targetKey,top:center.getBoundingClientRect().top,exposed};
      } catch(e) { return e?.ok===false ? e : bad("AMBIGUOUS","Unable to verify the chain layout."); }
    };
    const first=scan();
    if (!first.ok) return first;
    if (first.exposed) return success();
    if (req.scroll!==true && !(op==="navigate" && req.action==="scroll"))
      return bad("MANUAL","Show the verified strike and both prices.");
    return new Promise(done=>{
      let timer;
      const ac=new AbortController();
      const finish=result=>{
        clearTimeout(timer);
        ac.abort();
        if (state.session===session) state.session=null;
        done(result);
      };
      const session={kind:"locate",token,close:()=>finish(bad("CANCELLED","Navigation cancelled."))};
      state.session=session;
      const options={signal:ac.signal,capture:true,passive:true};
      for (const name of ["popstate","hashchange","pagehide"]) window.addEventListener(name,session.close,options);
      window.navigation?.addEventListener("currententrychange",session.close,options);
      document.addEventListener("visibilitychange",session.close,options);
      function verify(after) {
        if (expired()) return finish(expiryError());
        const current=scan();
        if (!current.ok) return finish(current);
        if (current.targetKey!==first.targetKey || current.nodes.length!==first.nodes.length || current.nodes.some((n,i)=>n!==first.nodes[i]) ||
            (!after && current.top!==first.top))
          return finish(bad("AMBIGUOUS","Chain moved or rows changed. Verify manually."));
        if (current.exposed) return finish(success());
        if (after) return finish(bad("MANUAL","Strike or quotes remain obscured after scrolling."));
        try {
          if (expired()) return finish(expiryError());
          current.center.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
        } catch {
          return finish(bad("MANUAL","Could not reveal the exact strike."));
        }
        timer=setTimeout(()=>verify(true),120);
      }
      timer=setTimeout(()=>verify(false),120);
    });
  }
  function find(views,allowOutside=false) {
    const saved=req.element;
    if (saved?.schema!==1 || !Array.isArray(saved.selectors) ||
        !saved.selectors.length || saved.selectors.length>9 ||
        saved.selectors.some(s=>typeof s!=="string" || s.length>180 || /[(){}*,:;@]/.test(s)))
      return fail("Invalid saved element.");
    if (op==="navigate" && (!ticker(vars.symbol) || typeof vars.symbol!=="string"))
      return fail("Verify the exact chain root before scrolling.");
    const matches=[], candidates=[];
    let budget=1800;
    for(const root of views) for(const el of root.querySelectorAll(target)) {
      if (--budget<0) return fail("Too many controls. Narrow the page.");
      if (el.localName!==saved.tag) continue;
      // Filter row numbers before computing expensive geometry for a visible grid.
      if (saved.tag==="td" && strike(short(el))!==strike(String(vars.strike??saved.text))) continue;
      const found=describe(el,allowOutside,true);
      if (!found) continue;
      const d=found.element;
      if (["field","tag","type","scope","pane","frame","shadow","role","behavior"].some(k=>d[k]!==saved[k])) continue;
      if (d.field==="expiration" && el.matches(dateClass)) {
        const wanted=vars.expiration || canonicalDate(saved.text);
        if (found.value!==wanted) continue;
      } else if (d.tag==="td" && d.field==="strike") {
        const anchor=el.closest(group);
        const dates=[...anchor.querySelectorAll(dateClass)].filter(e=>e.closest(group)===anchor);
        if (dates.length!==1 || !anchor.classList.contains("list--itemGroup-opened") ||
            !canonicalDate(short(dates[0])) || (vars.expiration && canonicalDate(short(dates[0]))!==vars.expiration)) continue;
        if (op==="navigate" && !vars.expiration) return fail("An exact expiration is required for scrolling.");
      } else if (d.name!==saved.name || d.text!==saved.text) continue;
      if (vars.symbol && d.field==="chain" && found.value==="selected") {
        const title=index(views);
        if (!title.ok) return title;
        found.value=title.value;
      }
      if (d.field==="symbol" && d.name==="Add Symbol..." && vars.symbol && found.value!==vars.symbol) continue;
      if (vars.symbol && d.scope==="chain" && (d.field!=="symbol" || op==="navigate")) {
        const owner=el.closest(wrapper);
        const specified=el.closest(group)?.getAttribute("data-option-root");
        const displayed=rootOf(owner);
        if (!ticker(vars.symbol) || displayed!==vars.symbol || (specified && specified!==displayed)) continue;
      }
      if (vars.option_type && d.field==="option_type" && d.scope==="chain" && found.value!==vars.option_type) continue;
      if (d.scope==="chain" && d.pane && d.field==="quote" && vars.option_type &&
          d.pane!==(vars.option_type==="CALL"?"calls":vars.option_type==="PUT"?"puts":"")) continue;
      candidates.push(found);
      if (d.id===saved.id && d.parent===saved.parent &&
          JSON.stringify(d.data)===JSON.stringify(saved.data) && JSON.stringify(d.classes)===JSON.stringify(saved.classes) &&
          JSON.stringify(d.selectors)===JSON.stringify(saved.selectors)) matches.push(found);
    }
    if (matches.length>1 || (!matches.length && candidates.length>1))
      return fail("Ambiguous element match. Inspect again.");
    if (!candidates.length) return fail("Missing element or exact contract mismatch. Inspect again.");
    const hit=matches[0] || candidates[0];
    if (!hit.element.enabled) return fail("Control is disabled.");
    if (matches.length===1) return {...hit,ok:true,recovered:false,confidence:1};
    // A navigation-only structural hint is sufficient only for read checks.
    // No fallback for changed ticket/price elements or any behavioral action.
    if (op==="navigate" || saved.scope==="ticket" || saved.behavior!=="scroll" ||
        !["chain","symbol","expiration"].includes(saved.field) || saved.parent!==hit.element.parent ||
        !saved.selectors.some(s=>s!==saved.tag && hit.element.selectors.includes(s)))
      return fail("Selector changed. Inspect and verify the replacement.");
    return {...hit,ok:true,recovered:true,confidence:0.92};
  }
  function evaluate(allowOutside=false) {
    if (!active()) return fail("Tab or sign-in state changed.");
    const views=roots();
    if (!views) return fail("Page exceeds the inspection budget.");
    if (op==="index") return index(views);
    return find(views,allowOutside);
  }
  function safe(hit) {
    if (!hit.ok) return hit;
    const {node,...response}=hit;
    return response;
  }
  function wait(before) {
    const views=roots();
    if (!views) return fail("Page exceeds the inspection budget.");
    return new Promise(done=>{
      let queued=false,tries=0,clock,frame;
      const ac=new AbortController();
      const mo=new MutationObserver(schedule);
      const finish=result=>{
        clearTimeout(clock);
        cancelAnimationFrame(frame);
        mo.disconnect();
        ac.abort();
        if (state.session===session) state.session=null;
        done(result);
      };
      const session={kind:"wait",token,close:()=>finish(fail("Wait cancelled."))};
      state.session=session;
      function check(){
        queued=false;
        if (expired()) return finish(expiryError());
        if (++tries>16) return finish(fail("Layout remained unstable."));
        const hit=evaluate();
        if (hit.ok) {
          if (before && before.node!==hit.node) return finish(fail("Element replaced during scrolling."));
          return finish(before ? {...safe(hit),verified:true,value:true} : safe(hit));
        }
        if (!active() || /ambiguous|disabled|changed/i.test(hit.error)) finish(hit);
      }
      function schedule(){
        if (!queued) {queued=true; frame=requestAnimationFrame(check);}
      }
      const ms=Number.isFinite(req.timeoutMs)?Math.max(100,Math.min(req.timeoutMs,2500)):1500;
      clock=setTimeout(()=>finish(fail("Timed out waiting for the verified control.")),ms);
      for(const view of views) mo.observe(view,{subtree:true,childList:true,attributes:true,characterData:true});
      const options={signal:ac.signal,capture:true,passive:true};
      window.addEventListener("scroll",schedule,options);
      for (const name of ["popstate","hashchange","pagehide"]) window.addEventListener(name,session.close,options);
      document.addEventListener("visibilitychange",session.close,options);
      window.navigation?.addEventListener("currententrychange",session.close,options);
      schedule();
    });
  }
  if (!["index","locate","test","resolve","highlight","wait","navigate"].includes(op))
    return fail("Unsupported inspection operation.");
  if (state.session) return fail("Stop the active observation first.");
  if (expired()) return expiryError();
  if (op==="locate") return locate();
  if (op==="navigate" && req.action!=="scroll")
    return fail("Site changes are unverified. Navigate manually, then verify.");
  const matched=evaluate(op==="navigate");
  if (op==="wait" && !matched.ok && matched.error.startsWith("Missing element")) return wait();
  if (!matched.ok || op==="index") return matched;
  if (op==="highlight") highlight(matched.node,1700);
  if (op==="navigate") {
    if (matched.element.tag==="td" && matched.element.field==="strike") {
      if (matched.recovered || matched.element.behavior!=="scroll") return fail("This control is observation-only.");
      return locate();
    }
    const confirmed=index(roots() || []);
    if (!confirmed.ok) return confirmed;
    if (matched.recovered || matched.element.behavior!=="scroll" ||
        matched.node.closest("form,[aria-busy=true]") || matched.element.scope==="ticket")
      return fail("This control is observation-only.");
    if (expired()) return expiryError();
    try {
      matched.node.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    } catch { return fail("Could not reveal the verified control."); }
    return wait(matched);
  }
  return safe(matched);
}
