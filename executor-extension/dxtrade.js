"use strict";
// Injected quote reader. No event dispatch, input, network, storage or broker API.
// Contract identity must be recoverable from the displayed chain or exact-symbol grid.
function readDxtradeContract(requested, expectedOrigin = "https://trade.vanquishtrader.com", salt = null, demoRead = false, inspectPlus = false) {
  // Runs in the tab and cannot inherit the side panel scope. Fail closed on navigation.
  const allowed = ["https://trade.vanquishtrader.com", "https://demo-xt.dx.trade"];
  const normalize = (s) => String(s ?? "").trim().toUpperCase().replace(/\s+/g, "");
  const result = (status, extra = {}) => ({ status, ...extra });
  if (!allowed.includes(expectedOrigin) || location.origin !== expectedOrigin) return result("wrong_origin");
  if (demoRead && (expectedOrigin!==allowed[0] || document.hidden || requested===null))
    return result("wrong_origin");
  const discover = requested === null;
  const occ = /^(SPXW?|SPY|QQQ)\d{6}[CP]\d{8}$/;
  const visible = (e) => {
    if (!e || !e.getClientRects().length || e.closest("[hidden],[aria-hidden=true]")) return false;
    const css = getComputedStyle(e);
    return css.visibility === "visible" && css.display !== "none" && Number(css.opacity) > 0;
  };
  const login = document.querySelector("#submitLogin, input[type=password]");
  if (login && (!login.getClientRects || visible(login) ||
      [...document.querySelectorAll("#submitLogin, input[type=password]")].some(visible)))
    return result("login_required");
  const text = (e) => (e.innerText || "").trim();
  const header = (s) => s.toLowerCase().replace(/\s+/g, " ").trim()
    .replace(/^(bid|ask) (price|px)$/, "$1");
  const symbols = ["symbol","contract","option symbol","occ symbol","instrument","option contract"];
  const splitCode = (root, expiry, side, strike) => {
    const date = /^(20\d{2})-(\d{2})-(\d{2})$/.exec(expiry);
    const value = /^(\d{1,5})(?:\.(\d{1,3}))?$/.exec(strike);
    const right = /^(call|c)$/i.test(side) ? "C" : /^(put|p)$/i.test(side) ? "P" : "";
    if (!date || !value || !right || Number(strike) <= 0 ||
        !/^(SPXW?|SPY|QQQ)$/i.test(root) || isNaN(Date.parse(expiry)) ||
        new Date(expiry).toISOString().slice(0,10) !== expiry) return "";
    return root.toUpperCase() + date[1].slice(2) + date[2] + date[3] + right +
      value[1].padStart(5,"0") + (value[2] || "").padEnd(3,"0");
  };
  // dxFeed OPRA format uses a dot prefix and a decimal strike. Keep roots exact.
  const contractId = (input) => {
    const s = normalize(input);
    const m = /^\.(SPXW?|SPY|QQQ)(\d{2})(\d{2})(\d{2})([CP])(\d{1,5}(?:\.\d{1,3})?)$/.exec(s);
    if (m) return splitCode(m[1], "20"+m[2]+"-"+m[3]+"-"+m[4], m[5], m[6]);
    if (!occ.test(s) || Number(s.slice(-8)) === 0) return "";
    const d = s.slice(-15, -9);
    const iso = "20"+d.slice(0,2)+"-"+d.slice(2,4)+"-"+d.slice(4);
    return !isNaN(Date.parse(iso)) && new Date(iso).toISOString().slice(0,10) === iso ? s : "";
  };
  const code = contractId(requested);
  if (!discover && !code) return result("invalid_contract");
  // An opt-in demo may describe a control next to the strike. Keep references
  // local to this single read and separate from contract / price validation.
  const firstControls=demoRead===true && inspectPlus===true ? new WeakMap() : null;
  const price = (s) => /^\$?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,4})?$/.test(s) ?
    Number(s.replace(/[$,]/g, "")) : NaN;
  const chainSelector=".optionChainNew__wrapper";
  const wrappers=expectedOrigin===allowed[0] && document.body?.querySelectorAll ?
    [...document.querySelectorAll(chainSelector)].filter(visible) : [];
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
  function chainRoots(wrapper,proof=widgetEvidence(wrapper)) {
    if (proof) return proof.root ? [proof.root] : [];
    const roots=[];
    const owner=wrapper.closest(".widgetNew__container");
    for (let p=wrapper;p;p=p.parentElement) {
      if (owner && !owner.contains(p)) break;
      if (p!==wrapper && p.querySelectorAll(chainSelector).length!==1) break;
      for (const el of p.querySelectorAll("div,span,label,h1,h2,h3,h4,[role=heading]")) {
        if (el.childElementCount>4 || el.closest("table") || !visible(el) || el.textContent.length>64 ||
            el.closest(".widgetNew__container")!==owner) continue;
        const m=/^option chain\s*[•·:|–-]\s*(SPXW?|SPY|QQQ)$/i.exec(text(el));
        if (m) roots.push(normalize(m[1]));
      }
      if (roots.length || p===document.body) break;
    }
    return [...new Set(roots)];
  }
  // A temporary salted comparison of rendered labels, never an account
  // mapping. No account text, panel salt or digest goes into the export.
  // Only expose an equality result, never ticket/account label values.
  let ticketLabel="unknown";
  function accountLabels() {
    ticketLabel="unknown";
    const labels=[];
    const readable=el=>{
      if (!visible(el) || el.closest("[aria-busy=true]")) return false;
      const b=el.getBoundingClientRect(), x=b.left+b.width/2,y=b.top+b.height/2;
      const front=document.elementFromPoint(x,y);
      return front && el.contains(front);
    };
    const add=value=>{
      const label=value.trim().replace(/\s+/g," ");
      if (!label || label.length>70 || /[*•…]|\.\.\.|^(select|choose|account|none|all)\b/i.test(label)) return false;
      labels.push(label);
      return true;
    };
    for (const el of document.querySelectorAll("select,button,[role=combobox],[role=button]")) {
      const name=el.getAttribute("aria-label") || el.labels?.[0]?.innerText || "";
      if (!/^(?:selected |trading |active )?account$/i.test(name.trim()) || !readable(el)) continue;
      if (el.getAttribute("aria-expanded")==="true" || el.multiple) return "";
      const label=el.matches("select") ? el.selectedOptions[0]?.textContent : text(el);
      if (!label || !add(label)) return "";
    }
    // The option-chain toolbar can show a short "Account <code>" caption.
    // Exclude account menus, unrelated tables and free-form page content.
    for (const el of document.querySelectorAll("span,div,label,button")) {
      if (el.childElementCount>2 || el.textContent.length>62 ||
          el.closest("table,aside,nav,form,[role=listbox],[role=menu]")) continue;
      const m=/^account\s*[:#]?\s+([A-Z0-9_-]{3,40})$/i.exec(el.textContent.trim());
      if (m && /\d/.test(m[1]) && readable(el)) add(m[1]);
    }
    const unique=new Set(labels);
    if (unique.size!==1) return "";
    // If a separate, populated ticket account is present, watch it too.
    // A second distinct destination makes the context ambiguous.
    let compared=0;
    for (const th of document.querySelectorAll("table th")) {
      if (header(text(th))!=="account" || !readable(th)) continue;
      const grid=th.closest("table");
      if (![...grid.querySelectorAll("th")].some(h=>header(text(h))==="order type")) continue;
      if (grid.rows.length!==2 || badAccountSpan(th)) return "";
      const td=grid.rows[1].cells[th.cellIndex];
      if (!td || badAccountSpan(td) || !readable(td)) return "";
      const value=text(td).trim();
      if (!value && !td.querySelector("input,select,[role=combobox]")) continue;
      if (td.querySelector("input,select,[role=combobox]") || ++compared!==1) return "";
      if (!unique.has(value)) {ticketLabel="different";return "";}
    }
    // A matching label appearing in a previously blank ticket should
    // corroborate the pinned toolbar, not change its fingerprint.
    if (compared===1) ticketLabel="same";
    function badAccountSpan(cell) {return cell.rowSpan!==1 || cell.colSpan!==1;}
    return JSON.stringify(labels.sort());
  }
  // Use the second observation consistently, including the diagnostic.
  const widgetProofs=new Map();
  let widgetBlock=null;
  const track=expectedOrigin===allowed[0] && typeof salt==="string" && /^[a-f0-9-]{36}$/.test(salt);
  const firstAccount=track?accountLabels():"";
  function complete() {
    const data=readTables();
    const stable=track && firstAccount && firstAccount===accountLabels();
    if (track && (data.status==="observed" || data.status==="checked" || data.survey)) {
      data.labelCheck=ticketLabel==="different"?"different":stable?ticketLabel:"unknown";
      if (data.survey) {
        data.survey.selectedLabelStable=!!stable;
        data.survey.ticketLabel=data.labelCheck;
      }
    }
    if (!stable || !globalThis.crypto?.subtle) return data;
    const bytes=new TextEncoder().encode(salt+"|"+firstAccount);
    return crypto.subtle.digest("SHA-256",bytes).then(hash=>{
      data.continuity=Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,"0")).join("");
      return data;
    }).catch(()=>data);
  }
  if (wrappers.length) {
    // Compare identities over two observations. Keep raw IDs local to this
    // injection. Changing bid/ask values are expected and read on pass two.
    function stamp(initial=false) {
      const state=[];
      widgetProofs.clear();
      for (const wrapper of document.querySelectorAll(chainSelector)) {
        if (!visible(wrapper)) continue;
        const proof=widgetEvidence(wrapper);
        widgetProofs.set(wrapper,proof);
        if (initial && firstControls) {
          for (const e of wrapper.querySelectorAll("tr[data-row-id] button.optionChainNew__spreadButton, tr[data-row-id] button.button-value"))
            firstControls.set(e,e.closest("td"));
        }
        state.push(wrapper,chainRoots(wrapper,proof).join(","),proof?.info.reason,...(proof?.nodes || []));
        for (const el of wrapper.querySelectorAll(
          ".optionChainNewHeadline__datesValue,.optionChainNew__headers th,.optionChainNew__gridsContainer tr[data-row-id]")) {
          if (!visible(el)) continue;
          const b=el.getBoundingClientRect();
          state.push(el,el.getAttribute("data-row-id"),b.top,b.left,b.height,b.width);
          if (!el.matches("tr") || el.closest(".optionChainNew__grid_strike")) state.push(text(el));
        }
      }
      return state;
    }
    const first=stamp(true);
    return new Promise(resolve=>setTimeout(resolve,120)).then(()=>{
      if (location.origin!==expectedOrigin) return result("wrong_origin");
      if ([...document.querySelectorAll("#submitLogin, input[type=password]")].some(visible)) return result("login_required");
      const last=stamp();
      if (first.length!==last.length || first.some((v,i)=>v!==last[i]))
        return result("ambiguous",{codes:[],count:0,notes:["row matching failed · chain moved or IDs changed during scan"]});
      const modern=[...widgetProofs.values()].filter(Boolean);
      if (modern.length && widgetProofs.size!==1) {
        widgetBlock={note:"Chain identity · More than one chain is rendered.",info:{
          reason:"multipleChains",chains:widgetProofs.size}};
      } else if (modern.length && !modern[0].root) widgetBlock=modern[0];
      return complete();
    });
  }
  return complete();

  function readTables() {
    const selector = "table,[role=grid],[role=table]";
    const tables = [...document.querySelectorAll(selector)].filter(visible);
    const quotes = new Map(), splitTables = new Set(), blocked = new Set();
    let strikeControl, priceControls;
    let supported = 0, ambiguous = 0, empty = false, orderPreview=null, oneClick;
    // A separate, opt-in layout report. No scraped strings or values go
    // into this object. A positive hint can never enable a site writer.
    const survey=track && discover ? {schema:"vanquish-ticket-1",observedAt:new Date().toISOString(),
      layout:"unknown",fields:{},confirm:"unknown",entryMode:"unknown",oneClickHint:"unknown",
      ticketState:"unknown",accountVerified:false,draftPathVerified:false} : null;
    const reasons = new Set(), samples = [];
    const valid = ({bid, ask}) => Number.isFinite(bid) && Number.isFinite(ask) &&
      bid > 0 && ask > 0 && bid <= ask;
    function add(id, bid, ask) {
      if (!quotes.has(id)) quotes.set(id, []);
      quotes.get(id).push({bid, ask});
    }

    function uncovered(el) {
      if (!visible(el) || el.closest('[aria-busy="true"]')) return false;
      for (let p=el.parentElement;p;p=p.parentElement) if (+getComputedStyle(p).opacity===0) return false;
      const b=el.getBoundingClientRect();
      const front=document.elementFromPoint(b.left+b.width/2,b.top+b.height/2);
      return !!front && el.contains(front);
    }

    // Only Vanquish. Discover a local triple by its semantic headings. Never infer
    // put/call from left/right position or join rows by array or ARIA row index.
    function splitChain() {
      const unique = values => [...new Set(values.filter(Boolean))];
      const attrs = (node, keys) => keys.map(k => node.getAttribute(k)?.trim()).filter(Boolean);
      function identifiers(row, c, g) {
        const nodes = [row,c[g.bid],c[g.ask],c[g.symbol]].filter(Boolean);
        const ids = nodes.flatMap(e => [
          ...attrs(e,["data-contract","data-option-symbol","data-symbol","data-instrument","data-occ"]),
          ...attrs(e,["aria-label","title"]).filter(v => contractId(v))
        ]);
        if (g.symbol >= 0 && c[g.symbol]) ids.push(text(c[g.symbol]));
        return ids;
      }
      const sideOf = s => /^(calls?|C)$/i.test(s) ? "C" : /^(puts?|P)$/i.test(s) ? "P" : "";
      const badSpan = e => e.colSpan > 1 || e.rowSpan > 1 ||
        +e.getAttribute("aria-colspan") > 1 || +e.getAttribute("aria-rowspan") > 1;
      const strikeValue = value => {
        if (!/^(?:\d{1,5}|\d{1,2},\d{3})(?:\.\d{1,3})?$/.test(value)) return "";
        const n = Number(value.replace(",", ""));
        return n > 0 ? String(n) : "";
      };
      function onScreen(el) {
        if (!visible(el)) return false;
        const r = el.getBoundingClientRect();
        const x = (r.left+r.right)/2, y = (r.top+r.bottom)/2;
        if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) return false;
        for (let a = el.parentElement; a; a = a.parentElement) {
          const css = getComputedStyle(a);
          if (+css.opacity === 0) return false;
          if (css.overflowX === "visible" && css.overflowY === "visible") continue;
          const b = a.getBoundingClientRect();
          if ((css.overflowX !== "visible" && (x < b.left || x >= b.right)) ||
              (css.overflowY !== "visible" && (y < b.top || y >= b.bottom))) return false;
        }
        return true;
      }
      // Only the visible single-leg row under the exact, unique headings
      // can provide field values. Never use a hidden input or default.
      function cellValue(cell) {
        const elements=cell.querySelectorAll("input,select,textarea,[contenteditable],[role=combobox],[role=spinbutton]");
        if (!elements.length) return text(cell);
        const e=elements[0];
        if (elements.length!==1 || !exposed(e) || e.matches(":disabled,[aria-disabled=true],[aria-expanded=true]") ||
            e.closest("[aria-busy=true]") || cell.querySelector("button,[role=button]")) return null;
        const peers=[...cell.childNodes].filter(n=>n!==e && !n.contains(e));
        if (peers.some(n=>n.textContent.trim())) return null;
        if (e.matches("select") && !e.multiple && e.selectedOptions.length===1 &&
            !e.selectedOptions[0].disabled && !e.selectedOptions[0].hidden)
          return e.selectedOptions[0].textContent.trim();
        if (e.matches("input") && ["number","text"].includes(e.type) && !text(cell) &&
            !e.validity.badInput && e.value===e.value.trim()) return e.value;
        return null;
      }
      const entryHeads=["spread","symbol","account","side","quantity","order type",
        "limit price","stop price","duration"];
      const legHeads=["spread","symbol","account","side","quantity","expiration","strike","type","order type","limit price"];
      function surveyRow(heads,cells,pattern,layout) {
        if (!survey || heads.length!==pattern.length || cells.length!==pattern.length ||
            heads.some((h,i)=>!h.matches("th,[role=columnheader]") || header(text(h))!==pattern[i]) ||
            [...heads,...cells].some(cell=>badSpan(cell) || !exposed(cell))) return;
        survey.layout=layout;
        cells.forEach((cell,i)=>{
          const controls=cell.querySelectorAll("input,select,textarea,[contenteditable],button,[role=combobox],[role=spinbutton],[role=button]");
          const kind=e=>!exposed(e)?"unexposed":e.matches(":disabled,[aria-disabled=true]")?"disabled":
            e.matches("input") && ["number","text"].includes(e.type)?(e.readOnly?"readonly":e.type):
            e.matches("select")?"select":e.matches("button,[role=button]")?"button":
            e.matches("[role=combobox]")?"combobox":e.matches("[role=spinbutton]")?"spinbutton":"other";
          survey.fields[pattern[i]]=controls.length?[...controls].slice(0,6).map(kind):[text(cell)?"display":"blank"];
        });
        return true;
      }
      // Check site only. Describe the visible form even when no Confirm button
      // exists. A PLANNED label describes analysis, never permission to edit.
      function surveyEntryMode() {
        const grids=tables.filter(g=>{
          if (!g.matches("table") || g.closest(chainSelector)) return false;
          const names=[...(g.rows[0]?.cells||[])].filter(h=>h.matches("th,[role=columnheader]"))
            .map(h=>header(text(h)));
          return names.includes("symbol") && names.includes("order type");
        });
        if (grids.length!==1) return grids.length?"ambiguous":"unknown";
        const grid=grids[0];
        if (grid.rows.length!==2 || grid.closest("[aria-busy=true]") ||
            grid.querySelector("table,[aria-busy=true]")) return "unknown";
        const scope='section,form,[role=region],.widgetNew__container,[aria-label="Order Entry" i]';
        const panel=grid.closest(scope);
        if (!panel || panel.closest(chainSelector)) return "unknown";
        const local=e=>e.closest(scope)===panel && !e.closest(chainSelector+",table");
        const labels=[...panel.querySelectorAll("span,div,strong,label,p,h1,h2,h3,h4,[role=heading]")]
          .filter(e=>!e.childElementCount && local(e) && !e.closest("button,[role=button]") &&
            /^(?:(?:hide )?order entry|planned)$/i.test(text(e)) && exposed(e)).map(e=>header(text(e)));
        const direct=[...panel.childNodes].some(n=>n.nodeType===3 && /^(?:hide )?order entry$/i.test(n.textContent.trim()));
        if (!direct && !labels.some(l=>/^(?:hide )?order entry$/.test(l)) &&
            !panel.matches('[aria-label="Order Entry" i]')) return "unknown";
        const heads=[...grid.rows[0].cells], cells=[...grid.rows[1].cells];
        if (!surveyRow(heads,cells,entryHeads,"entry") &&
            !surveyRow(heads,cells,legHeads,"single-leg")) return "unknown";
        const actions=[...panel.querySelectorAll("button,[role=button],input[type=submit],input[type=image]")]
          .filter(e=>local(e) && exposed(e));
        const competing=/\b(?:replace|submit|send|place order)\b/i;
        for (const action of actions) {
          const label=header(text(action)), aria=header(action.getAttribute("aria-label")||"");
          if (action.matches("input") || (competing.test(label) && label!=="confirm and send") ||
              (aria && aria!==label && (competing.test(aria) || ["analyze","confirm and send"].includes(label))))
            return "ambiguous";
        }
        const named=name=>actions.filter(e=>header(text(e))===name &&
          !e.matches("[aria-pressed],[aria-checked],[aria-labelledby],[role]:not([role=button])"));
        const confirm=named("confirm and send"), analyze=named("analyze");
        const planned=labels.filter(l=>l==="planned").length;
        if (planned>1 || confirm.length+analyze.length>1 || (planned && confirm.length)) return "ambiguous";
        if (confirm[0]?.matches("button")) return "standard";
        return planned && analyze[0]?.matches("button") ? "planned" : "unknown";
      }
      function entryRow(panel,marker) {
        const labels=entryHeads;
        const grids=[...panel.querySelectorAll("table")].filter(grid=>
          !grid.closest(chainSelector) && [...grid.querySelectorAll("th,[role=columnheader]")]
            .some(h=>header(text(h))==="symbol"));
        if (!grids.length) return null;
        const grid=grids[0];
        if (grids.length!==1 || grid.closest("[aria-busy=true]") ||
            grid.querySelector("table,[aria-busy=true]") || grid.rows.length!==2) return "unknown";
        const heads=[...grid.rows[0].cells], cells=[...grid.rows[1].cells];
        // A fully rendered single-leg row can corroborate the summary.
        // Never infer a value from input defaults, position or chart labels.
        const full=legHeads;
        surveyRow(heads,cells,labels,"entry");
        surveyRow(heads,cells,full,"single-leg");
        if (heads.length===full.length && cells.length===full.length &&
            heads.every((h,i)=>h.matches("th,[role=columnheader]") && header(text(h))===full[i])) {
          if ([...heads,...cells].some(cell=>badSpan(cell) || !exposed(cell)) ||
              cells[2].querySelector("input,select,textarea,[contenteditable],[role=combobox]") ||
              !/hide\s*order\s*entry/i.test(panel.innerText)) return "unknown";
          const values=cells.map((cell,i)=>i===2?"":cellValue(cell));
          if (values.includes(null)) return "unknown";
          const [spread,root,,action,qty,date,strike,right,type,limit]=values;
          const exp=expiryOf(date.replace(/^([a-z]{3}\s+\d{1,2},?\s+)(\d\d)$/i,(_,md,y)=>md+"20"+y));
          const id=splitCode(root,exp,right,strike), market=/^market$/i.test(type);
          if (!/^single$/i.test(spread) || !id || !/^(buy to open|sell to close)$/i.test(action) ||
              !/^[1-9]\d{0,2}$/.test(qty) || (market?!!limit:!/^limit$/i.test(type)||!(price(limit)>0)))
            return "unknown";
          const ticket={status:"summary",id,action:action.toUpperCase(),quantity:+qty,limit:market?null:price(limit)};
          if (market) ticket.type="MARKET";
          return ticket;
        }
        if (heads.length!==labels.length || cells.length!==labels.length ||
            heads.some((h,i)=>!h.matches("th,[role=columnheader]") || header(text(h))!==labels[i]) ||
            [...heads,...cells].some(cell=>badSpan(cell) || !exposed(cell))) return "unknown";
        const symbol=cells[labels.indexOf("symbol")];
        const inputs=symbol.querySelectorAll("input");
        const field=inputs[0];
        if (inputs.length!==1 || field.type!=="text" || field.disabled || field.readOnly ||
            !exposed(field) || symbol.querySelector("select,textarea,[contenteditable=true]")) return "unknown";
        if (field.value.trim()) return "occupied";
        if (field.value || field.matches('[aria-busy=true],[aria-expanded=true],[aria-disabled=true]'))
          return "unknown";
        const button=marker.closest("button");
        if (!button?.disabled || !panel.contains(button) || !onScreen(button) ||
            panel.closest("[aria-busy=true]") ||
            cells.some(cell=>cell.textContent.trim() ||
              (cell!==symbol && cell.querySelector("input,select,textarea,button,[contenteditable],[role]"))))
          return "unknown";
        return "empty";
      }
      function ticketSummary() {
        const tags="div,span,button,[role=button],label,p,strong";
        const controls=[...document.querySelectorAll(tags)].filter(el=>
          el.childElementCount<=3 && el.textContent.length<60 &&
          /^confirm and send$/i.test(el.textContent.trim()) && onScreen(el));
        if (!controls.length) {
          const entry=[...document.querySelectorAll(tags)].some(el=>el.childElementCount<2 &&
            /^hide order entry$/i.test(el.textContent.trim()) && onScreen(el));
          return entry?{status:"unverified"}:null;
        }
        const markers=controls.filter(el=>!controls.some(child=>child!==el && el.contains(child)));
        if (markers.length!==1) return {status:"unverified"};
        const confirm=markers[0].closest("button");
        if (survey && confirm && exposed(confirm))
          survey.confirm=confirm.disabled?"disabled":"not-natively-disabled";
        const pattern=/^(?:hide order entry\s*)?(buy to open|sell to close)\s*(\d{1,3})\s*(SPXW?|SPY|QQQ)\s*([a-z]{3})\s*(\d{1,2}),\s*(\d{2}|\d{4})\s*(\d{1,5}(?:\.\d{1,3})?)\s*(call|put)\s*(?:@\s*\$?(\d{1,5}(?:\.\d{1,4})?)\s*limit|@?\s*(market))$/i;
        for (let p=markers[0].parentElement;p && p!==document.body;p=p.parentElement) {
          const state=entryRow(p,markers[0]);
          if (!state && !/hide\s*order\s*entry/i.test(p.innerText)) continue;
          const found=new Map();
          if (state?.status==="summary") found.set(JSON.stringify(state),state);
          for (const node of p.querySelectorAll(tags)) {
            if (node.textContent.length>160 || !onScreen(node)) continue;
            const m=pattern.exec(text(node).replace(/\s+/g," "));
            if (!m) continue;
            const [,action,qty,root,month,day,year,strike,right,limit,market]=m;
            const exp=expiryOf(month+" "+day+", "+(year.length===2?"20":"")+year);
            const id=splitCode(root,exp,right,strike);
            if (!id || +qty<1 || (!market && +limit<=0)) return {status:"unverified"};
            const ticket={status:"summary",id,action:action.toUpperCase(),quantity:+qty,limit:market?null:+limit};
            if (market) ticket.type="MARKET";
            found.set(JSON.stringify(ticket),ticket);
          }
          if (found.size>1 || state==="unknown" || (found.size && state==="empty"))
            return {status:"unverified"};
          if (found.size===1) {
            const t=[...found.values()][0];
            if (state==="occupied") {
              // A summary can lag behind a manual symbol edit. Compare the
              // rendered entry field locally and discard all unparsed text.
              const inputs=p.querySelectorAll("table input[type=text]");
              const value=inputs.length===1?normalize(inputs[0].value):"";
              if (value!==t.id.slice(0,-15) && contractId(value)!==t.id) return {status:"unverified"};
            }
            return t;
          }
          if (state==="empty" && /buy to open|sell to close|\bplanned\b|\breplace\b/i.test(p.innerText))
            return {status:"unverified"};
          return {status:state||"unverified"};
        }
        return {status:"unverified"};
      }
      function exposed(el) {
        if (!onScreen(el)) return false;
        const b=el.getBoundingClientRect();
        const front=document.elementFromPoint((b.left+b.right)/2,(b.top+b.bottom)/2);
        return !!front && el.contains(front);
      }
      const describe = table => {
        const rows = [...table.querySelectorAll("tr,[role=row]")].filter(r => visible(r) && r.closest(selector) === table);
        const columns = rows.map(r => [...r.querySelectorAll("th,[role=columnheader],thead td")].filter(visible))
          .filter(cols => cols.some(c => ["bid","ask","strike","strike price","strikes"].includes(header(text(c)))));
        if (columns.length !== 1 || columns[0].some(badSpan)) return null;
        const names = columns[0].map(c => header(text(c)));
        const index = (...terms) => names.filter(n => terms.includes(n)).length === 1 ?
          names.findIndex(n => terms.includes(n)) : -1;
        const bid = index("bid"), ask = index("ask"), strike = index("strike","strike price","strikes");
        const labels = [...attrs(table,["data-side","data-option-type","aria-label"]),
          ...[...table.querySelectorAll("caption,th,[role=columnheader]")].filter(visible).map(text)];
        const wrapper = table.parentElement;
        if (wrapper && wrapper.querySelectorAll(selector).length === 1) {
          labels.push(...attrs(wrapper,["data-side","aria-label"]),
            ...[...wrapper.querySelectorAll("h2,h3,h4,[role=heading]")].filter(visible).map(text));
        }
        for (const el of [table,wrapper]) {
          if (!el || (el===wrapper && wrapper.querySelectorAll(selector).length!==1)) continue;
          for (const token of [...el.classList,...attrs(el,["data-testid"])]) {
            const m = /(?:^|[-_])(calls|puts)(?:$|[-_])/i.exec(token);
            if (m) labels.push(m[1]);
          }
          for (const id of attrs(el,["aria-labelledby"]).flatMap(v=>v.split(/\s+/))) {
            const node = document.getElementById(id);
            if (node && visible(node)) labels.push(text(node));
          }
        }
        const sides = unique(labels.map(s => sideOf(s.replace(/\s+options?$/i,""))));
        const center = strike >= 0 && bid < 0 && ask < 0;
        if (!center && (bid < 0 || ask < 0)) return null;
        const body = rows.filter(r => !r.closest("thead") && !r.querySelector("th,[role=columnheader]"));
        return {table,rows,body,names,bid,ask,strike,side:center ? "S" : sides.length===1 ? sides[0] : "",
          symbol:index(...symbols),right:index("option type","right","put/call","call/put")};
      };
      const genericTables=tables.filter(table=>{
        if (!table.closest(chainSelector+",.optionChainNew__headers,.optionChainNew__gridsContainer")) return true;
        splitTables.add(table);
        if (!table.closest(chainSelector)) reasons.add("missing headers · no matching chain wrapper");
        return false;
      });
      const grids = genericTables.map(describe).filter(g=>g?.body.length);
      const expiryOf = s => {
        if (/^20\d\d-\d\d-\d\d$/.test(s)) return s;
        const eu = /^(\d{1,2})\.(\d{1,2})\.(20\d{2})$/.exec(s);
        if (eu) return eu[3]+"-"+eu[2].padStart(2,"0")+"-"+eu[1].padStart(2,"0");
        const m = /^(\d{1,2})\/(\d{1,2})\/(20\d{2})$/.exec(s);
        if (m) return m[3]+"-"+m[1].padStart(2,"0")+"-"+m[2].padStart(2,"0");
        const d = /^([a-z]{3})\s+(\d{1,2}),?\s+(20\d{2})$/i.exec(s);
        if (!d) return "";
        const month = "jan feb mar apr may jun jul aug sep oct nov dec".split(" ").indexOf(d[1].toLowerCase())+1;
        return month ? d[3]+"-"+String(month).padStart(2,"0")+"-"+d[2].padStart(2,"0") : "";
      };
      orderPreview=ticketSummary();
      // Display-only hint. Read unambiguous visible switches by accessible
      // name, never by color or proximity. Return no labels or account data.
      const switches=[...document.querySelectorAll('[role=switch],[role=checkbox],input[type=checkbox],button[aria-pressed]')]
        .filter(e=>exposed(e) && [e.getAttribute("aria-label"),e.innerText,
          ...Array.from(e.labels||[],l=>l.innerText),
          document.getElementById(e.getAttribute("aria-labelledby")||"")?.innerText]
          .some(label=>/^one[- ]click trading$/i.test(label?.trim()||"")));
      if (switches.length===1) {
        const control=switches[0];
        const flags=[control.getAttribute("aria-checked"),control.getAttribute("aria-pressed"),
          control.matches("input[type=checkbox]")?String(control.checked):null].filter(v=>v!=null);
        if (!control.indeterminate && flags.length && flags.every(v=>v===flags[0]) &&
            ["true","false"].includes(flags[0])) oneClick=flags[0]==="true"?"on":"off";
      }
      if (survey) {
        survey.entryMode=surveyEntryMode();
        survey.oneClickHint=oneClick||"unknown";
        survey.namedSwitches=Math.min(switches.length,2);
        survey.ticketState=orderPreview?.status==="empty"?"empty":
          ["occupied","summary"].includes(orderPreview?.status)?"occupied":"unknown";
        survey.termsReadable=orderPreview?.status==="summary";
      }
      // A rejected modern widget cannot be rescued by another quote grid.
      // Keep the opt-in, non-sensitive ticket survey available for diagnostics.
      if (widgetBlock) {
        samples.push({layout:"optionChainNew",widget:widgetBlock.info,rejected:widgetBlock.note,panes:[]});
        reasons.clear();
        reasons.add(widgetBlock.note);
        return;
      }
      function scope(group, trio) {
        const roots = [], expiries = trio[0].expiry ? [trio[0].expiry] : [];
        const inspect = e => {
          roots.push(...attrs(e,["data-option-root","data-root"]).map(normalize));
          expiries.push(...attrs(e,["data-expiration","data-expiry","data-expiration-date"]).map(v => expiryOf(v)||"?"));
          if (trio[0].detached && !trio[0].group) {
            // Only labeled expiration controls in the local group. Ignore chart dates
            // and the trading clock even if they use the same date format.
            for (const el of e.children) {
              if (!el.matches("div,span,label,button") || el.childElementCount>3 || !onScreen(el)) continue;
              const label=text(el).replace(/\s+/g," ");
              const m=/^(?:expiration(?: date)?|expiry)\s*:?\s+(.+)$/i.exec(label);
              if (m && expiryOf(m[1])) expiries.push(expiryOf(m[1]));
            }
          }
          for (const label of [...attrs(e,["aria-label"]), ...[...e.querySelectorAll(
            ":scope > h2,:scope > h3,:scope > h4,:scope > [role=heading],:scope > legend"
          )].filter(visible).map(text)]) {
            const m = /^(?:(SPXW?|SPY|QQQ)\s*(?:[·|:]\s*)?)?(?:expir(?:ation|y)\s*:?\s*)?(.+)$/i.exec(label);
            const date = m && expiryOf(m[2]);
            if (date) {
              expiries.push(date);
              if (m[1]) roots.push(normalize(m[1]));
            }
          }
        };
        for (let e=group; e; e=e.parentElement) {
          if (!trio[0].group && grids.some(g => g.side==="S" && !trio.includes(g) && e.contains(g.table))) break;
          inspect(e);
          if (e===document.body || (trio[0].group && e.matches(chainSelector))) break;
        }
        if (trio[0].detached) {
          // SPX can be the underlying for more than one option root.
          for (const root of trio[0].roots) {
            if (root!=="SPX") roots.push(root);
          }
          const allRows=trio.flatMap(g=>g.body);
          const dates=allRows.map(row=>attrs(row,["data-expiration","data-expiry","data-expiration-date"]).map(expiryOf));
          if (dates.every(d=>d.length && d.every(Boolean))) expiries.push(...dates.flat());
          const parts=allRows.map(row=>/^(SPXW?|QQQ|SPY)[:|_](20\d\d-\d\d-\d\d)[:|_][\d.,]+$/.exec(row.getAttribute("data-row-id")));
          if (parts.every(Boolean)) {
            roots.push(...parts.map(m=>m[1]));
            expiries.push(...parts.map(m=>m[2]));
          }
        }
        // Do not project a lone instrument or pane label onto neighboring rows.
        const explicitOnly = !roots.length || !expiries.length;
        for (const g of trio) {
          for (let e=g.table; e && e!==group; e=e.parentElement) inspect(e);
        }
        for (const g of trio.filter(g => g.side !== "S")) {
          for (const row of g.body) {
            const ids = identifiers(row,cells(row),g);
            for (const id of ids.map(contractId).filter(Boolean)) {
              roots.push(id.slice(0,-15));
              const d = id.slice(-15,-9);
              expiries.push("20"+d.slice(0,2)+"-"+d.slice(2,4)+"-"+d.slice(4));
            }
          }
        }
        const r = unique(roots), d = unique(expiries);
        if (r.length>1 || d.length>1 || (trio[0].roots?.includes("SPX") && r.length && !/^SPXW?$/.test(r[0])))
          return {conflict:true};
        return splitCode(r[0],d[0],"C","1") ? {root:r[0],expiry:d[0],explicitOnly} : null;
      }
      function cells(row) {
        return [...row.querySelectorAll("td,[role=gridcell],[role=cell]")].filter(visible);
      }
      const keyOf = r => attrs(r,["data-row-key","data-strike-id","data-row-id"]);
      const yOf = e => {const b=e.getBoundingClientRect();return (b.top+b.bottom)/2;};
      // A detached header describes columns only. An x coordinate never identifies
      // a contract. Every row must independently agree with the keyed strike map.
      function detachedGrids() {
        const panes = [];
        for (const table of genericTables) {
          if (grids.some(g=>g.table===table)) continue;
          const rows = [...table.querySelectorAll("tr,[role=row]")].filter(r =>
            r.closest(selector)===table && visible(r) && cells(r).length);
          if (rows.some(r=>r.hasAttribute("data-row-id"))) panes.push({table,rows,body:rows});
        }
        if (!panes.length) return;
        const xOf = e => {const b=e.getBoundingClientRect();return (b.left+b.right)/2;};
        const inside = (e,x) => {
          const b=e.getBoundingClientRect();
          return b.left+1 < x && x < b.right-1;
        };
        const labels = [], titles = [];
        for (const el of document.querySelectorAll("th,td,div,span,label,h1,h2,h3,h4,[role=columnheader],[role=heading]")) {
          if (el.closest(chainSelector) || el.closest("[data-row-id]") || el.childElementCount>3) continue;
          const s = el.textContent.trim();
          if (s.length>50 || !s || [...el.children].some(c=>c.textContent.trim()===s)) continue;
          const name=header(s), title=/^option chain\s*[•·:|–-]\s*(SPXW?|SPY|QQQ)$/i.exec(s);
          if (!title && !/^(calls?|puts?|bid|ask|strikes?|strike price)$/.test(name)) continue;
          if (!onScreen(el)) continue;
          if (title) titles.push({el,root:normalize(title[1])});
          else labels.push({el,name:name.startsWith("strike")?"strike":name,x:xOf(el),y:yOf(el)});
        }
        const seen = new Set();
        for (const pane of panes) {
          if (seen.has(pane)) continue;
          let group=pane.table.parentElement, trio;
          while (group) {
            trio=panes.filter(g=>group.contains(g.table));
            if (trio.length>=3) break;
            group=group.parentElement;
          }
          if (!group || trio.length!==3 || trio.some(g=>seen.has(g))) continue;
          trio.forEach(g=>seen.add(g));
          const trace={panes:trio.map(g=>({
            rows:g.rows.length, columns:cells(g.rows[0]).length,
            bounds:cells(g.rows[0]).slice(0,40).map(c=>{
              const b=c.getBoundingClientRect();
              return [Math.round(b.left),Math.round(b.right)];
            })
          }))};
          samples.push(trace);
          const top=Math.max(0,Math.min(...trio.map(g=>g.table.getBoundingClientRect().top)));
          const owner = x => {
            const owners=trio.filter(g=>inside(g.table,x));
            return owners.length===1 ? owners[0] : null;
          };
          // A separate chain panel cannot supply this panel's detached header.
          let local=group;
          while (local && local!==document.body && !titles.some(t=>local.contains(t.el))) local=local.parentElement;
          const above=labels.filter(h=>h.y<top && owner(h.x) && local?.contains(h.el));
          const strike=above.filter(h=>h.name==="strike").sort((a,b)=>b.y-a.y)[0];
          const band=strike ? above.filter(h=>Math.abs(h.y-strike.y)<=3 && !sideOf(h.name)) : [];
          const sides=strike ? above.filter(h=>sideOf(h.name) && h.y<strike.y && strike.y-h.y<100) : [];
          trace.headings=[...sides,...band].map(h=>({name:h.name,x:Math.round(h.x),y:Math.round(h.y)}));
          const reject=reason=>{reasons.add(reason);trace.rejected=reason;};
          if (band.length!==5 || sides.length!==2 || Math.abs(sides[0].y-sides[1].y)>3 ||
              unique(sides.map(h=>sideOf(h.name))).length!==2) {
            reject("incomplete detached headings");continue;
          }
          let widget=group;
          while (widget && ![...band,...sides].every(h=>widget.contains(h.el))) widget=widget.parentElement;
          if (!widget || widget===document.body && group!==widget &&
              [...widget.children].some(child=>child.contains(group) && !band.some(h=>child.contains(h.el)))) {
            reject("unverified chain container");continue;
          }
          // A title can be outside the expiration group, but must belong to this widget.
          let container=widget;
          while (container && !titles.some(t=>container.contains(t.el)) && container!==document.body)
            container=container.parentElement;
          const roots=titles.filter(t=>container?.contains(t.el)).map(t=>t.root);
          if (roots.length>1) {reject("multiple chain titles");ambiguous++;continue;}
          trace.titleRoot=roots[0] || null;
          const aliases=new Map();
          let problem="";
          for (const [i,g] of trio.entries()) {
            const headings=band.filter(h=>owner(h.x)===g);
            const side=sides.filter(h=>owner(h.x)===g);
            const center=owner(strike.x)===g;
            if (center ? side.length || headings.length!==1 :
                side.length!==1 || headings.length!==2 || !["bid","ask"].every(k=>headings.some(h=>h.name===k))) {
              problem="unverified detached column roles";break;
            }
            g.side=center?"S":sideOf(side[0].name);
            const meta=trace.panes[i];
            meta.role=g.side;
            meta.keys=[];
            meta.rowY=[];
            meta.idKinds=[];
            meta.expiryRows=0;
            meta.contractRows=0;
            meta.columnsByName={};
            const declared=attrs(g.table,["data-side","data-option-type","aria-label"]).map(sideOf).filter(Boolean);
            if (declared.some(s=>s!==g.side)) {problem="conflicting side headings";break;}
            Object.assign(g,{detached:true,roots,names:Array(meta.columns),bid:-1,ask:-1,strike:-1,
              symbol:-1,right:-1,byKey:new Map(),trace});
            for (const row of g.body) {
              const c=cells(row), key=row.getAttribute("data-row-id")?.trim();
              if (!key || g.byKey.has(key) || c.length!==meta.columns || c.some(badSpan)) {
                problem="missing or duplicate row ID or irregular columns";break;
              }
              g.byKey.set(key,row);
              if (!aliases.has(key)) aliases.set(key,aliases.size+1);
              if (meta.keys.length<80) {
                meta.keys.push(aliases.get(key));
                meta.rowY.push(Math.round(yOf(row)));
                const kind=/^[\d.,]+$/.test(key) ? "number" :
                  /20\d\d-\d\d-\d\d/.test(key) ? "dated" :
                  /^strike[-_:]/i.test(key) ? "strike" :
                  /\d/.test(key) ? "alphanumeric" : "opaque";
                if (!meta.idKinds.includes(kind)) meta.idKinds.push(kind);
                if (row.matches("[data-expiration],[data-expiry],[data-expiration-date]")) meta.expiryRows++;
                if (row.matches("[data-symbol],[data-contract],[data-option-symbol],[data-instrument],[data-occ]")) meta.contractRows++;
              }
              for (const h of headings) {
                const indices=c.map((cell,j)=>inside(cell,h.x)?j:-1).filter(j=>j>=0);
                if (indices.length!==1 || (g[h.name]>=0 && g[h.name]!==indices[0])) {
                  problem="detached heading misses its column";break;
                }
                g[h.name]=meta.columnsByName[h.name]=indices[0];
              }
              if (problem) break;
            }
            if (problem) break;
            if (!center && g.bid===g.ask) {problem="overlapping quote headings";break;}
            if (center) g.aliases=aliases;
          }
          if (problem) {reject(problem);ambiguous++;continue;}
          const center=trio.find(g=>g.side==="S");
          if (trio.some(g=>g.byKey.size!==center.byKey.size || [...g.byKey.keys()].some(k=>!center.byKey.has(k)))) {
            reject("row IDs differ across panes");ambiguous++;continue;
          }
          grids.push(...trio);
        }
        if (!samples.length) {
          samples.push({unmappedBodies:panes.map(g=>g.rows.length).slice(0,20)});
          reasons.add("no unique group of three quote bodies");
        }
      }
      // Authenticated Vanquish structure. Side identity comes exclusively from
      // the wrapper's matching header/body classes, never from a global X range.
      function classGrids(wrapper) {
        const within = (parent,sel) => [...parent.querySelectorAll(sel)].filter(e=>
          visible(e) && e.closest(chainSelector)===wrapper);
        const one = list => list.length===1 ? list[0] : null;
        const groupSel="li.list--itemGroup.list--itemGroup-level0";
        const roles=[["calls","C"],["strike","S"],["puts","P"]];
        const roleSelector=roles.map(([name])=>".optionChainNew__grid_"+name).join(",");
        const heads=one(within(wrapper,".optionChainNew__headers"));
        const groups=within(wrapper,groupSel+".list--itemGroup-opened");
        const headerError="missing headers or duplicate labels · show Calls, Strike, Puts and both Bid/Ask pairs";
        const columnError="column mapping failed · check pane classes and horizontal alignment";
        const rowError="row matching failed · missing, duplicate or inconsistent IDs";
        const x = e => {const b=e.getBoundingClientRect();return (b.left+b.right)/2;};
        // Vanquish hides the decorative span from accessibility APIs while
        // painting its text. Validate the th normally. The only exception is
        // the span's own aria-hidden, never its parent, pane or quote cells.
        function renderedTitle(cell,head) {
          const titles=[...cell.querySelectorAll(".table--columnTitle")].filter(el=>{
            if (el.closest("th")!==cell || el.closest(roleSelector)!==head ||
                el.closest(chainSelector)!==wrapper || el.closest("[hidden]")) return false;
            if (!visible(el) && !el.matches('span.table--columnTitle[aria-hidden="true"]')) return false;
            for (let p=el;p!==cell;p=p.parentElement) {
              if (p!==el && p.matches('[aria-hidden="true"]')) return false;
              const css=getComputedStyle(p);
              if (css.display==="none" || css.visibility!=="visible" || +css.opacity===0 ||
                  css.contentVisibility==="hidden") return false;
            }
            const b=cell.getBoundingClientRect();
            return [...el.getClientRects()].some(r=>r.width>0 && r.height>0 &&
              r.right>b.left && r.left<b.right && r.bottom>b.top && r.top<b.bottom);
          });
          return one(titles);
        }
        function collect(group,trace) {
          if (!heads) return headerError;
          for (const [name,role] of [["calls","C"],["puts","P"]]) {
            const band=one(within(wrapper,".optionChainNew__upperHeader > .optionChainNew__"+name+"Col"));
            if (!band || sideOf(text(band))!==role) return headerError;
          }
          const local = sel => within(group,sel).filter(e=>e.closest(groupSel)===group);
          const box=one(local(".optionChainNew__gridsContainer"));
          const date=one(local(".optionChainNewHeadline__datesValue"));
          // Rendered group label can scroll above the viewport. Never use the
          // clock, a neighboring group's label, or the date in a typed contract.
          const expiry=date && expiryOf(text(date).replace(/^([a-z]{3}\s+\d{1,2},\s*)(\d\d)$/i,
            (_,monthDay,year)=>monthDay+"20"+year));
          if (!expiry || isNaN(Date.parse(expiry)) || new Date(expiry).toISOString().slice(0,10)!==expiry) return "missing or invalid expanded expiration";
          trace.expiration=expiry;
          if (!box || within(box,"table.table--main").length!==3) return columnError;
          const proof=widgetProofs.get(wrapper);
          if (proof) trace.widget=proof.info;
          const roots=chainRoots(wrapper,proof);
          const trio=[],aliases=new Map();
          for (const [name,side] of roles) {
            const cls=".optionChainNew__grid_"+name;
            const head=one(within(heads,".optionChainNew__grid_head"+cls));
            if (!head) return headerError;
            const body=one(within(box,side==="S"?cls:".scrollable--content"+cls));
            if (!body || [head,body].some(el=>roles.filter(([r])=>el.matches(".optionChainNew__grid_"+r)).length!==1))
              return columnError;
            const table=one(within(body,"table.table--main"));
            if (!table || table.closest(roleSelector)!==body || table.closest(groupSel)!==group) return columnError;
            const cellsInPane=within(head,"th").filter(cell=>cell.closest(roleSelector)===head);
            const headings=[];
            const check={role:side,cells:cellsInPane.length,renderedTitles:0,ariaHiddenSpans:0};
            (trace.headerChecks ??= []).push(check);
            for (const cell of cellsInPane) {
              if (!cell.querySelector(".table--columnTitle")) continue;
              const title=renderedTitle(cell,head);
              if (!title || !text(title)) return headerError;
              check.renderedTitles++;
              if (title.matches('span[aria-hidden="true"]')) check.ariaHiddenSpans++;
              headings.push({cell,name:header(text(title)),owner:cell.closest(roleSelector)});
            }
            const fields=side==="S"?["strike"]:["bid","ask"];
            const required=fields.map(field=>one(headings.filter(h=>h.name===field)));
            const declared=attrs(body,["data-side","data-option-type","aria-label"])
              .concat(attrs(table,["data-side","data-option-type","aria-label"])).map(sideOf).filter(Boolean);
            if (declared.some(v=>v!==side)) return columnError;
            if (!required.every(Boolean)) return headerError;
            if (headings.some(h=>h.owner!==head || badSpan(h.cell)) ||
                new Set(headings.map(h=>h.cell)).size!==headings.length) return columnError;
            const rows=within(table,"tr").filter(r=>r.closest("table")===table && !r.closest("thead") && cells(r).length);
            if (!rows.length) return rowError;
            const byKey=new Map(), indices={}, meta={role:side,rows:rows.length,columnsByName:indices,
              headerX:headings.map(h=>Math.round(x(h.cell))),bodyX:cells(rows[0]).map(c=>Math.round(x(c)))};
            trace.panes.push(meta);
            for (const row of rows) {
              const key=row.getAttribute("data-row-id")?.trim();
              if (!key || byKey.has(key)) return rowError;
              byKey.set(key,row);
              if (!aliases.has(key)) aliases.set(key,aliases.size+1);
              const c=cells(row);
              if (c.length!==headings.length || c.some(badSpan)) return columnError;
              // Compare only within the class-selected pane. The live centers
              // differed by up to 4 CSS pixels. Reject shifts and duplicate hits.
              const used=new Set();
              for (const h of headings) {
                const hit=one(c.filter(cell=>Math.abs(x(cell)-x(h.cell))<=6));
                if (!hit || used.has(hit)) return columnError;
                used.add(hit);
                if (!fields.includes(h.name)) continue;
                const index=c.indexOf(hit);
                if (indices[h.name]!==undefined && indices[h.name]!==index) return columnError;
                indices[h.name]=index;
              }
            }
            meta.headersExposed=required.every(h=>exposed(h.cell));
            trio.push({table,rows,body:rows,side,byKey,aliases,trace,roots,expiry,group,box,detached:true,
              headersExposed:meta.headersExposed,
              names:Array(headings.length),symbol:-1,right:-1,bid:-1,ask:-1,strike:-1,...indices});
          }
          const center=trio.find(g=>g.side==="S");
          if (trio.some(g=>g.byKey.size!==center.byKey.size || [...g.byKey.keys()].some(k=>!center.byKey.has(k))))
            return rowError;
          trace.matchedKeys=center.byKey.size;
          grids.push(...trio);
          return "";
        }
        if (!groups.length && within(wrapper,".optionChainNew__gridsContainer").length)
          reasons.add("missing expanded expiration");
        for (const group of groups) {
          const trace={layout:"optionChainNew",panes:[]};
          samples.push(trace);
          const problem=collect(group,trace);
          if (problem) {
            trace.rejected=problem;
            reasons.add(problem);
            if (problem===rowError || problem===columnError) ambiguous++;
          }
        }
      }
      for (const wrapper of wrappers) classGrids(wrapper);
      detachedGrids();
      function verifiedKeys(center,trio,info) {
        const trace=center.trace;
        trace.root=info.root;
        trace.expiration=info.expiry;
        trace.strikes=[];
        // Reject recycled numeric slots, even if their current visual order agrees.
        // Opaque keys need a unique three-way mapping and aligned strike evidence.
        const suffixes=[...center.byKey.keys()].map(k=>/^(.+?[^0-9])(\d+)$/.exec(k));
        if (suffixes.every(m=>m && m[1]===suffixes[0][1]) && !/^strike[-_:]$/i.test(suffixes[0][1]) &&
            !/20\d\d-\d\d-\d\d/.test(suffixes[0][1])) {
          const numbers=suffixes.map(m=>+m[2]);
          if (Math.max(...numbers)-Math.min(...numbers)===numbers.length-1) return false;
        }
        // These numeric IDs are local to a single expanded expiration. A zero-
        // or one-based slot sequence is not independent evidence of identity.
        const keys=[...center.byKey.keys()];
        const normalizedIds=new Set(keys.map(strikeValue).filter(Boolean));
        const numericKeys=center.group && keys.length>1 && keys.every(k=>/^\d+$/.test(k)) &&
          !keys.every(k=>+k>=0 && +k<=keys.length) &&
          !keys.some(k=>normalizedIds.has(strikeValue(text(cells(center.byKey.get(k))[center.strike]))));
        const heights=new Set();
        for (const [key,row] of center.byKey) {
          const cell=cells(row)[center.strike], strike=strikeValue(text(cell));
          const height=Math.round(yOf(cell));
          if (heights.has(height)) return false;
          heights.add(height);
          const numeric=/^(?:strike[-_:])?([\d.,]+)$/i.exec(key);
          const structured=/^(SPXW?|QQQ|SPY)[:|_](20\d\d-\d\d-\d\d)[:|_]([\d.,]+)$/i.exec(key);
          if (!strike || (numeric && !numericKeys && strikeValue(numeric[1])!==strike) ||
              (structured && (structured[1]!==info.root || structured[2]!==info.expiry || strikeValue(structured[3])!==strike)) ||
              (!structured && !numeric && (/^(?:row|slot|index|item|strike|r)[-_: ]*\d/i.test(key) ||
                  /20\d\d-\d\d-\d\d|^(?:SPY|QQQ|SPXW?)[-_:|]/i.test(key) || center.byKey.size<2))) return false;
          if (onScreen(cell) && trace.strikes.length<80) trace.strikes.push({key:center.aliases.get(key),strike});
          for (const g of trio) {
            const linked=g.byKey.get(key), c=cells(linked);
            const cols=g===center ? [cell] : [c[g.bid],c[g.ask]];
            for (const e of [linked,...cols]) {
              if (attrs(e,["data-expiration","data-expiry","data-expiration-date"]).some(v=>expiryOf(v)!==info.expiry) ||
                  attrs(e,["data-root","data-option-root"]).some(v=>normalize(v)!==info.root) ||
                  attrs(e,["data-strike","data-strike-price"]).some(v=>strikeValue(v)!==strike) ||
                  attrs(e,["data-side","data-option-type","data-right"]).some(v=>sideOf(v)!==g.side))
                return false;
            }
            if (cols.some(e=>Math.abs(yOf(e)-yOf(cell))>2)) return false;
            if (center.group) {
              const a=row.getBoundingClientRect(),b=linked.getBoundingClientRect();
              if (a.height<=0 || Math.abs(a.top-b.top)>2 || Math.abs(a.height-b.height)>2) return false;
            }
            if (g!==center && identifiers(linked,c,g).some(v=>contractId(v)!==splitCode(info.root,info.expiry,g.side,strike)))
              return false;
          }
        }
        return true;
      }
      // Report the hit target under each visible price, without a pointer event.
      // Never expose nodes, coordinates, page text or a callable action.
      function priceControl(cell,row,g,anchor,id,info) {
        if (!g.group || !g.detached) return "unknown";
        const matches=cell.querySelectorAll("button.button-value");
        if (!matches.length) return "unknown";
        if (matches.length!==1) return "ambiguous";
        const btn=matches[0];
        if (firstControls.get(btn)!==cell || btn.closest("tr")!==row ||
            !btn.closest(".optionChainNew__buttons") || btn.matches(".optionChainNew__spreadButton") ||
            btn.closest("form,[form],[aria-busy=true],[inert]") || btn.form ||
            btn.matches('[type]:not([type="button"])') || !exposed(btn)) return "unknown";
        if (btn.closest(":disabled,[aria-disabled=true]")) return "disabled";
        if (attrs(btn,["data-option-root","data-root"]).some(v=>normalize(v)!==info.root) ||
            attrs(btn,["data-option-type","data-right","data-side"]).some(v=>sideOf(v)!==g.side) ||
            attrs(btn,["data-expiration","data-expiry","data-expiration-date"]).some(v=>expiryOf(v)!==info.expiry) ||
            attrs(btn,["data-strike","data-strike-price"]).some(v=>strikeValue(v)!==anchor.strike) ||
            attrs(btn,["data-contract","data-option-symbol","data-symbol","data-instrument","data-occ"])
              .some(v=>contractId(v)!==id) || price(text(btn))!==price(text(cell))) return "ambiguous";
        const b=btn.getBoundingClientRect(), c=cell.getBoundingClientRect();
        if (b.left<c.left-1 || b.right>c.right+1 || b.top<c.top-1 || b.bottom>c.bottom+1) return "ambiguous";
        return "button";
      }
      // The shared strike alone cannot identify a contract. Inspect only
      // within a proven, keyed side row. Column association is observational.
      function inspectStrikeControl(g,row,b,a,anchor,id,info) {
        const unknown={status:"unknown"}, conflict={status:"conflict"};
        if (!g.group || !g.detached || !["C","P"].includes(g.side)) return unknown;
        const call=g.side==="C", near=call?a:b, far=call?b:a;
        const selector=".optionChainNew__spreadButton";
        const inside=near.querySelectorAll(selector), outside=far.querySelectorAll(selector);
        if (inside.length>1 || outside.length>1 ||
            row.querySelectorAll(selector).length!==inside.length+outside.length)
          return {status:"ambiguous"};
        const button=inside[0], priceButtons=near.querySelectorAll("button.button-value");
        if (!button || priceButtons.length!==1 || firstControls.get(button)!==near ||
            button.closest("tr")!==row || button.parentElement!==priceButtons[0].parentElement ||
            !button.parentElement.matches(".optionChainNew__buttons") ||
            button.matches(".button-value") || !onScreen(button) || !exposed(priceButtons[0])) return unknown;
        if (button.closest(":disabled,[aria-disabled=true],[inert]")) return {status:"disabled"};
        if (near.querySelectorAll("button,[role=button]").length!==2 || button.form ||
            button.matches('[type]:not([type="button"]),[form]') || button.closest("form,[aria-busy=true]")) return unknown;
        if (attrs(button,["data-option-root","data-root"]).some(v=>normalize(v)!==info.root) ||
            attrs(button,["data-option-type","data-right","data-side"]).some(v=>sideOf(v)!==g.side) ||
            attrs(button,["data-expiration","data-expiry","data-expiration-date"]).some(v=>expiryOf(v)!==info.expiry) ||
            attrs(button,["data-strike","data-strike-price"]).some(v=>strikeValue(v)!==anchor.strike) ||
            attrs(button,["data-contract","data-option-symbol","data-symbol","data-instrument","data-occ"])
              .some(v=>contractId(v)!==id)) return conflict;
        const box=button.getBoundingClientRect(), value=priceButtons[0].getBoundingClientRect();
        const strike=anchor.cell.getBoundingClientRect(), peer=far.getBoundingClientRect(), host=near.getBoundingClientRect();
        if (box.top<host.top-1 || box.bottom>host.bottom+1 || box.left<host.left-1 || box.right>host.right+1 ||
            (call ? peer.right>value.left || value.right>box.left || box.right>strike.left :
              peer.left<value.right || value.left<box.right || box.left<strike.right)) return conflict;
        if (!exposed(button)) return unknown;
        return {status:"observed",column:call?"ask":"bid",bothColumns:outside.length===1 && exposed(outside[0]),
          explicitButton:button.matches('[type="button"]')};
      }
      for (const center of grids.filter(g => g.side === "S")) {
        let group = center.box || center.table.parentElement, trio;
        while (group) {
          trio = grids.filter(g => group.contains(g.table));
          if (trio.length >= 3) break;
          group = group.parentElement;
        }
        if (!group || trio.length !== 3 || trio.some(g => !g.side) ||
            unique(trio.map(g => g.side)).length !== 3) {
          reasons.add("unverified call / strike / put headings"); continue;
        }
        trio.forEach(g => splitTables.add(g.table));
        const info = scope(group,trio);
        if (!info) {
          reasons.add(center.group ? "missing exact option root · show the chain title or exact option symbols" :
            "missing option root or expiration");
          continue;
        }
        const unstable = trio.some(g => g.table.closest('[aria-busy=true],[data-virtualized=true]') ||
          g.table.querySelector('[aria-busy=true],[data-placeholder=true],[data-virtualized=true]') ||
          (g.table.hasAttribute("aria-rowcount") && ![g.rows.length,g.body.length].includes(+g.table.getAttribute("aria-rowcount"))));
        if (info.conflict || unstable) {
          reasons.add(unstable ? "row matching failed · virtual or updating rows" : "conflicting roots or expirations");
          ambiguous++;continue;
        }
        if (center.detached && !verifiedKeys(center,trio,info)) {
          reasons.add("row matching failed · check IDs, strike, side, expiration and alignment");ambiguous++;continue;
        }
        const make = (side,strike) => splitCode(info.root, info.expiry, side, strike);
        const anchors = new Map(), keys = new Map(), byLabel = new Map();
        let conflict = false;
        for (const row of center.body) {
          const c = cells(row), cell = c[center.strike];
          if (!cell || c.length !== center.names.length || c.some(badSpan)) {conflict=true;break;}
          const strike = strikeValue(text(cell));
          if (!strike || anchors.has(strike) ||
              attrs(row,["data-strike"]).some(v => strikeValue(v)!==strike)) {conflict=true;break;}
          const seen=center.group ? center.headersExposed && exposed(cell) : onScreen(cell);
          const a = {strike,cell,seen,y:yOf(cell)};
          anchors.set(strike,a);
          for (const key of keyOf(row)) {
            if (keys.has(key) && keys.get(key)!==a) conflict=true;
            keys.set(key,a);
          }
          for (const id of [cell.id,row.id].filter(Boolean)) {
            if (byLabel.has(id)) conflict=true;
            byLabel.set(id,a);
          }
        }
        if (conflict) {reasons.add("row matching failed · duplicate or invalid strike identity");ambiguous++;continue;}
        if (!anchors.size) {continue;}
        supported++;
        for (const g of trio.filter(g => g !== center)) {
          // Verify the whole visible side before publishing any of its rows.
          const verified = new Map();
          let unsafe = false, unknown = false;
          for (const row of g.body) {
            const c = cells(row);
            if (c.length !== g.names.length || c.some(badSpan)) {unsafe=true;break;}
            const b = c[g.bid], a = c[g.ask];
            if (g.group) {
              const linked=keys.get(row.getAttribute("data-row-id").trim());
              if (!g.headersExposed || !linked?.seen || !exposed(b) || !exposed(a)) continue;
            } else if (!onScreen(b) || !onScreen(a)) continue;
            const ids = identifiers(row,c,g);
            const explicit = ids.map(contractId);
            if (info.explicitOnly && !explicit.length) {reasons.add("missing group identity");continue;}
            const sides = attrs(row,["data-side","data-option-type","data-right"]);
            if (g.right >= 0) sides.push(text(c[g.right]));
            const strikes = attrs(row,["data-strike","data-strike-price"]);
            if (g.strike >= 0) strikes.push(text(c[g.strike]));
            const refs = attrs(row,["aria-labelledby","aria-describedby"]).flatMap(v=>v.split(/\s+/))
              .map(id=>byLabel.get(id)).filter(Boolean);
            const rowKeys = keyOf(row);
            const linked = rowKeys.map(k=>keys.get(k)).filter(Boolean);
            if (ids.some((_,i)=>!explicit[i]) || sides.some(v=>sideOf(v)!==g.side) ||
                attrs(row,["data-option-root","data-root"]).some(v=>normalize(v)!==info.root) ||
                attrs(row,["data-expiration","data-expiry"]).some(v=>expiryOf(v)!==info.expiry) ||
                (keys.size && linked.length!==rowKeys.length)) {unsafe=true;break;}
            const evidence = [...explicit.map(id=>String(Number(id.slice(-8))/1000)),
              ...strikes.map(strikeValue), ...refs.map(v=>v.strike), ...linked.map(v=>v.strike)];
            // A recycled grid slot is not a strike identity. A bare join key
            // needs strike semantics or an independent link to the strike cell.
            if (!g.detached && !explicit.length && !strikes.length && !refs.length &&
                !rowKeys.some(k=>keys.has(k) && /^strike[-_:]/i.test(k) &&
                  strikeValue(k.slice(7))===keys.get(k).strike)) {
              unknown=true;break;
            }
            const anchor = anchors.get(evidence[0]);
            if (!anchor || !anchor.seen || evidence.some(s=>s!==anchor.strike) ||
                Math.abs(yOf(b)-anchor.y)>2 || Math.abs(yOf(a)-anchor.y)>2) {unsafe=true;break;}
            const id = make(g.side,anchor.strike);
            if (!id || explicit.some(v=>v!==id) || verified.has(id)) {unsafe=true;break;}
            if (demoRead && id===code && ![b,a,anchor.cell].every(uncovered)) blocked.add(id);
            if (firstControls && id===code && !blocked.has(id)) {
              strikeControl=inspectStrikeControl(g,row,b,a,anchor,id,info);
              priceControls={bid:priceControl(b,row,g,anchor,id,info),ask:priceControl(a,row,g,anchor,id,info)};
            }
            verified.set(id,[price(text(b)),price(text(a))]);
          }
          if (unsafe || unknown) {
            for (const strike of anchors.keys()) blocked.add(make(g.side,strike));
            reasons.add(unsafe ? "row matching failed · conflicting row evidence or alignment" : "missing row identity");
            if (unsafe) ambiguous++;
            continue;
          }
          for (const [id,pair] of verified) add(id,...pair);
        }
      }
      empty = !quotes.size && [...document.querySelectorAll('[role=status],.empty-state,[data-empty],td,p,span,div')]
        .some(e => !e.childElementCount && /^no (?:options|option contracts|expirations) available[.!]?$/i.test(e.textContent.trim()) && onScreen(e));
    }
    if (expectedOrigin === allowed[0] && typeof document.body?.querySelectorAll === "function") splitChain();
    const grids = tables.length;
    for (const table of tables) {
      if (widgetBlock || splitTables.has(table)) continue;
      const rows = [...table.querySelectorAll("tr,[role=row]")].filter(
        (r) => visible(r) && r.closest("table,[role=grid],[role=table]") === table
      );
      // Exact header labels only; no positional guessing, combined CALL/PUT chains or account rows.
      const headers = rows.map((r) => [...r.querySelectorAll("th,[role=columnheader]")].filter(visible));
      const candidates = headers.filter((h) => {
        const names = h.map((e) => header(text(e)));
        return names.filter((n) => symbols.includes(n) || n === "option root").length === 1 &&
          names.filter((n) => n === "bid").length === 1 && names.filter((n) => n === "ask").length === 1;
      });
      if (candidates.length !== 1) continue;
      const h = candidates[0], names = h.map((e) => header(text(e)));
      if (h.some((e) => e.colSpan > 1 || e.rowSpan > 1 || Number(e.getAttribute("aria-colspan")) > 1)) continue;
      const symbol = names.findIndex((n) => symbols.includes(n) || n === "option root");
      const bid = names.indexOf("bid"), ask = names.indexOf("ask");
      const column = (...labels) => names.filter(n => labels.includes(n)).length === 1
        ? names.findIndex(n => labels.includes(n)) : -1;
      const expiry = column("expiry","expiration","expiration date");
      const right = column("right","call/put","option type","put/call");
      const strike = column("strike","strike price");
      supported++;
      for (const row of rows) {
        const c = [...row.querySelectorAll("td,[role=cell],[role=gridcell]")].filter(visible);
        if (c.length !== h.length || c.some((e) => e.colSpan > 1 || e.rowSpan > 1 || Number(e.getAttribute("aria-colspan")) > 1)) continue;
        // Match the entire OCC identifier (SPX and SPXW are not interchangeable).
        let id = contractId(text(c[symbol]));
        if (!occ.test(id) && names[symbol] === "option root" && Math.min(expiry,right,strike) >= 0)
          id = splitCode(text(c[symbol]),text(c[expiry]),text(c[right]),text(c[strike]));
        if (!occ.test(id)) continue;
        if (demoRead && id===code) {
          const cols=[symbol,bid,ask];
          if (names[symbol]==="option root") cols.push(expiry,right,strike);
          if (cols.some(i=>!uncovered(h[i]) || !uncovered(c[i]))) blocked.add(id);
        }
        add(id, price(text(c[bid])), price(text(c[ask])));
      }
    }
    const duplicates = [...quotes.values()].filter(q => q.length !== 1).length;
    const codes = [...quotes.keys()].filter(id => !blocked.has(id) &&
      quotes.get(id).length === 1 && valid(quotes.get(id)[0])).sort();
    const summary = {grids,supported,duplicates,codes:codes.slice(0,100),count:codes.length};
    if (survey) summary.survey=survey;
    if (wrappers.length && !codes.length && !reasons.size && !quotes.size && samples.length)
      reasons.add("no complete visible quotes · widen the chain or scroll the rows into view");
    if (oneClick) summary.oneClick=oneClick;
    if (orderPreview) {
      summary.ticket=orderPreview;
      if (orderPreview.status==="summary") summary.ticket.inList=codes.includes(orderPreview.id);
    }
    if (reasons.size) summary.notes = [...reasons];
    if (samples.length) {
      // Only fixed safety labels, canonical option fields, geometry and remapped keys.
      // Never include DOM strings, original IDs, account information or page URLs.
      summary.fixture={schema:"vanquish-chain-1",observedAt:new Date().toISOString(),
        draftControls:{oneClickHint:oneClick||"unknown",orderEntryMarker:!!orderPreview,
          ticketState:orderPreview?.status==="empty"?"empty":
            ["occupied","summary"].includes(orderPreview?.status)?"occupied":"unknown",
          accountVerified:false,draftPathVerified:false},
        groups:samples,notes:[...reasons],quotes:summary.codes.map(id=>({id,...quotes.get(id)[0]}))};
    }
    if (widgetBlock) return result("unsupported_layout",summary);
    if (discover) {
      if (codes.length) return result("checked",summary);
      if (ambiguous || duplicates) return result("ambiguous",summary);
      if (quotes.size) return result("invalid_quote",summary);
      if (empty) return result("no_options",summary);
      return result("unsupported_layout",summary);
    }
    const matches = quotes.get(code) || [];
    if (matches.length > 1 || ((!matches.length || blocked.has(code)) && ambiguous)) return result("ambiguous",summary);
    if (!matches.length && wrappers.length && reasons.size) return result("unsupported_layout",summary);
    if (blocked.has(code)) return result("unsupported_layout");
    if (!matches.length) return result(empty && !quotes.size ? "no_options" : "not_found");
    const {bid, ask} = matches[0];
    if (!valid(matches[0])) return result("invalid_quote");
    // Captured time is NOT exchange quote time. Do not mark as fresh or executable.
    const snapshot={code,bid,ask,capturedAt:Date.now(),quoteTimeVerified:false};
    if (firstControls && strikeControl) snapshot.strikeControl=strikeControl;
    if (firstControls && priceControls) snapshot.priceControls=priceControls;
    if (oneClick) snapshot.oneClick=oneClick;
    if (orderPreview) snapshot.ticket=orderPreview;
    if (summary.fixture) {
      const opposite=code.slice(0,-9)+(code.at(-9)==="C"?"P":"C")+code.slice(-8);
      if (codes.includes(opposite)) snapshot.pair={code:opposite,...quotes.get(opposite)[0]};
      snapshot.fixture={...summary.fixture,selection:code,quotes:[{id:code,bid,ask}]};
      if (snapshot.pair) snapshot.fixture.quotes.push({id:opposite,...quotes.get(opposite)[0]});
    }
    return result("observed",snapshot);
  }
}
const DXTRADE_TARGETS = Object.freeze({vanquish: "https://trade.vanquishtrader.com", demo: "https://demo-xt.dx.trade"});
function isDxtradeUrl(url) {
  try { return Object.values(DXTRADE_TARGETS).includes(new URL(url).origin); } catch { return false; }
}
function ticketDiagnostic(t) {
  if (t?.status==="empty") return "Order Entry appears empty.";
  if (t?.status==="occupied" || t?.status==="summary") return "Order Entry is occupied.";
  return "Ticket state unknown.";
}
function ticketNote(t,code,signal) {
  if (!t) return signal?" · Ticket not verified":"";
  if (t.status!=="summary") return " · "+ticketDiagnostic(t);
  const label=t.action+" × "+t.quantity+" "+t.id+(t.type==="MARKET"?" Market":" @ "+t.limit.toFixed(2));
  if ((code && t.id!==code) || (signal && (t.quantity!==signal.quantity ||
      t.action!==(signal.action==="SELL_TO_CLOSE"?"SELL TO CLOSE":"BUY TO OPEN") ||
      signal.order_type!==(t.type??"LIMIT") || (signal.order_type==="LIMIT" && t.limit!==signal.limit))))
    return " · TICKET MISMATCH · "+label;
  if (!code && !t.inList) return " · Ticket outside discovered list · "+label;
  return " · Separate ticket summary · "+label+" · account unverified";
}
function formatDxtradeSnapshot(r) {
  const details = r?.notes?.length ? " Check · " + r.notes.join(" · ") : "";
  if (r?.status==="unsupported_layout" && r.notes?.[0]?.startsWith("Chain identity · "))
    return "Cannot verify the active chain. "+r.notes[0]+" No contract selected. Use Save sanitized sample for details.";
  if (r?.status === "checked") {
    const summary = "Site reached · " + r.grids + " visible grids · " + r.supported +
      " supported · " + r.duplicates + " duplicates excluded. ";
    return summary + r.count + " unique contracts" + (r.count > 100 ? " (first 100 shown)" : "") +
      ". Choose a contract to read its current display." + ticketNote(r.ticket) + details;
  }
  const messages = {
    wrong_origin: "Wrong website. Open the DXtrade site selected in this panel.",
    invalid_contract: "Choose a visible contract or enter an exact OCC or dxFeed SPX/SPXW/SPY/QQQ option symbol.",
    login_required: "Login required. Sign in yourself on the DXtrade XT website.",
    ambiguous: "Ambiguous match. Check for duplicate strikes, misaligned rows or a changing chain. Stop scrolling and check again.",
    no_options: "No options available. The site shows an empty chain.",
    unsupported_layout: "Unsupported layout. Show the expiration, calls, strikes and puts together, or open a watchlist with exact option symbols, bid and ask.",
    denied: "Site access not granted. Allow access to the selected website in Chrome.",
    not_found: "No matching visible contract. Check the root, expiration, side and strike, then run Check site again.",
    invalid_quote: "The visible quote is missing, crossed or invalid."
  };
  if (r?.status !== "observed") return (messages[r?.status] || "No verified result. Nothing submitted.") + details;
  const fmt = n => n.toFixed(4).replace(/(\.\d{2}\d?)0$/, "$1").replace(/(\.\d{2})0$/, "$1");
  const line = q => q.code + " | Bid " + fmt(q.bid) + " | Ask " + fmt(q.ask) +
    " | Spread " + fmt(q.ask-q.bid);
  return line(r) + (r.pair ? "\nSame strike · " + line(r.pair) : "") + " | Observed " +
    new Date(r.capturedAt).toLocaleTimeString("en-US",{timeZone:"America/New_York"}) +
    " ET · quote freshness unverified. Observation only; not eligible for execution." + ticketNote(r.ticket,r.code);
}
let dxReference = null;
function setDxtradeReference(signal) {
  const code = document.getElementById("dx-code");
  code.oninput?.();
  code.value = signal.instrument_id;
  dxReference = { code: String(signal.instrument_id).replace(/\s+/g,"").toUpperCase(),
    ask: signal.reference_ask, ceiling: signal.maximum_entry_price };
  document.getElementById("dx-reference").textContent =
    "Quant Desk reference ask " + signal.reference_ask + " / entry ceiling " +
    signal.maximum_entry_price + ". Reference may be expired.";
  document.getElementById("dx-result").textContent = "Scan the visible website quote separately. Real orders locked.";
}
// Read-only signal checks are downstream of the paper mirror. They have no
// command channel and never acknowledge, route or change a gateway order.
let updateDxtradeSignals = () => {};
function paperReview(s, now) {
  const m=/^(SPY|QQQ|SPXW?)(\d{6})([CP])(\d{8})$/.exec(s?.instrument_id);
  if (!m || s.schema_version!=="1.0" || s.source!=="Paper snapshot" ||
      s.environment!=="MOCK" || s.execution_mode!=="MOCK" ||
      !s.signal_id?.startsWith("paper-") || !Number.isInteger(s.quantity) || s.quantity<1 ||
      s.quantity>2 || s.permissions?.length!==1 || s.permissions[0]!=="MOCK_LONG")
    return "Unsupported paper signal";
  const [,root,d,right,strike]=m, c=s.contract;
  const expiry="20"+d.slice(0,2)+"-"+d.slice(2,4)+"-"+d.slice(4);
  const type=right==="C"?"CALL":"PUT", exit=s.action==="SELL_TO_CLOSE";
  if (!c || c.root!==root || c.expiration!==expiry || c.strike!==Number(strike)/1000 ||
      !c.strike || c.multiplier!==100 || c.option_type!==type ||
      s.underlying!==(root==="SPXW"?"SPX":root) ||
      c.settlement!==({SPX:"AM",SPXW:"PM"}[root]||"PHYSICAL") ||
      (!exit && s.action!=="ENTER_"+type)) return "Contract or action mismatch";
  if (!Number.isFinite(s.created) || !Number.isFinite(s.market_time) ||
      !Number.isFinite(s.signal_validity_seconds) || s.signal_validity_seconds<=0 ||
      s.market_time>s.created || now<s.created || now-s.created>Math.min(5000,s.signal_validity_seconds*1000) ||
      now-s.market_time>2500) return "Expired signal or stale paper quote";
  if (!(Number.isFinite(s.reference_bid) && Number.isFinite(s.reference_ask) &&
        s.reference_bid>0 && s.reference_ask>=s.reference_bid) ||
      (!exit && (!Number.isFinite(s.maximum_entry_price) || s.maximum_entry_price<=0)))
    return "Invalid paper prices";
  return "";
}

// A paper account is not a verified website destination. This code only
// writes into the extension panel and never builds a command for the gateway.
function previewProblem(s, state, now) {
  if (!s || typeof s.signal_id!=="string" || !/^paper-\S+-\d+$/.test(s.signal_id) ||
      typeof s.instrument_id!=="string" || !Array.isArray(s.accounts) ||
      s.accounts.length!==1 || typeof s.accounts[0]!=="string" || !/^MOCK-\d+$/.test(s.accounts[0]) ||
      !Array.isArray(s.permissions)) return "Missing or ambiguous paper account or signal ID";
  const issue=paperReview(s,now);
  if (issue) return issue;
  const exit=s.action==="SELL_TO_CLOSE";
  if (s.order_type!=="LIMIT" && !(exit && s.order_type==="MARKET")) return "Unsupported order type";
  if (s.order_type==="LIMIT" && (!Number.isFinite(s.limit) || s.limit<=0 ||
      !Number.isSafeInteger(Math.round(s.limit*100)) || Math.abs(s.limit*100-Math.round(s.limit*100))>1e-7 ||
      (!exit && s.limit>s.maximum_entry_price))) return "Invalid limit or limit above ceiling";
  // The mirror copies the reference ask into limit even for market exits.
  // Reject any other populated limit instead of hiding conflicting terms.
  if (s.order_type==="MARKET" && s.limit!=null && s.limit!==s.reference_ask)
    return "Ambiguous market exit limit";
  if (s.trigger!=null || ["destination","url","adapter","broker","legs"].some(k=>Object.hasOwn(s,k)))
    return "Unsupported routing or conditional order";
  const q=state.book?.[s.instrument_id];
  if (q?.eligible!==true || q.instrument_id!==s.instrument_id || q.underlying!==s.underlying ||
      !["root","expiration","strike","option_type","settlement","multiplier"].every(k=>q.contract?.[k]===s.contract[k]))
    return "Ineligible or mismatched paper contract";
  const date=s.contract.expiration;
  const today=new Intl.DateTimeFormat("sv-SE",{timeZone:"America/New_York"}).format(new Date(now));
  if (!Number.isFinite(Date.parse(date)) || new Date(date).toISOString().slice(0,10)!==date ||
      date<today || (date===today && s.contract.root==="SPX")) return "Invalid or expired series";
  if (!Number.isFinite(previewDeadline(s,state)) || now>=previewDeadline(s,state)) return "Expired signal or stale paper quote";
  return "";
}

function previewDeadline(s,state) {
  return Math.min(s.created+Math.min(5000,state.policy?.ttl??5000,s.signal_validity_seconds*1000),
    s.market_time+Math.min(2500,state.policy?.age??2500));
}

function previewTerms(s) {
  const limit=s.order_type==="LIMIT"?s.limit:null;
  const side=s.action==="SELL_TO_CLOSE"?"SELL TO CLOSE":"BUY TO OPEN";
  const total=Math.round((limit??s.reference_bid)*100*s.quantity*100)/100;
  return {id:s.instrument_id,side,quantity:s.quantity,type:s.order_type,limit,total,
    account:s.accounts[0]};
}

function reviewTicket(t,terms) {
  if (!t) return "Ticket state unknown. Vanquish account and one-click setting unverified.";
  if (t.status!=="summary") return (t.status==="empty"?"":"STOP · ")+ticketDiagnostic(t)+
    " Account and contract unverified.";
  const conflicts=[];
  for (const [name,actual,wanted] of [
    ["account",t.account,terms.account],["contract",t.id,terms.id],["side",t.action,terms.side],
    ["quantity",t.quantity,terms.quantity],["order type",t.type??"LIMIT",terms.type],["limit",t.limit,terms.limit]
  ]) {
    if (name==="account" && actual==null) continue;
    if (actual!==wanted) conflicts.push(name);
  }
  const detail=conflicts.length?"Mismatch in "+conflicts.join(", ")+".":"Visible terms agree.";
  return "STOP · Existing ticket left untouched. "+detail+" Vanquish account unverified.";
}

// Isolated site reader. A user-entered order ID must match one visible order
// row. A quote, ticket, position or mock ledger entry cannot supply a status.
function readDisplayedOrder(query,origin) {
  const unavailable={status:"unavailable"};
  if (origin!=="https://trade.vanquishtrader.com" || location.origin!==origin ||
      !/^[A-Za-z0-9_-]{1,80}$/.test(query?.orderId||"")) return unavailable;
  function exposed(el) {
    if (!el || el.closest("[hidden],[aria-hidden=true]")) return false;
    const r=el.getBoundingClientRect();
    if (!r.width || !r.height) return false;
    for(let p=el;p;p=p.parentElement) {
      const s=getComputedStyle(p);
      if (s.visibility!=="visible" || +s.opacity===0) return false;
    }
    const top=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
    return top && el.contains(top);
  }
  const value=el=>el.innerText.trim().replace(/\s+/g," ");
  const grid="table,[role=grid],[role=table]", hits=[];
  for (const table of document.querySelectorAll(grid)) {
    const rows=[...table.querySelectorAll("tr,[role=row]")].filter(r=>r.closest(grid)===table);
    const headers=rows.map(r=>[...r.querySelectorAll("th,[role=columnheader]")])
      .filter(list=>list.some(h=>/^order (id|number)$/i.test(value(h))));
    if (headers.length!==1) continue;
    const labels=headers[0].map(h=>value(h).toLowerCase());
    const index=values=>labels.filter(l=>values.includes(l)).length===1 ?
      labels.findIndex(l=>values.includes(l)):-1;
    const columns=[["order id","order number"],["symbol","contract","instrument","option symbol"],
      ["side","action"],["qty","quantity","order qty"],["order type","type"],["status","order status"]];
    if (query.type==="LIMIT") columns.push(["limit","limit price"]);
    const indices=columns.map(index);
    if (indices[0]<0) continue;
    for (const row of rows) {
      const cells=[...row.querySelectorAll("td,[role=cell],[role=gridcell]")];
      const key=cells[indices[0]];
      if (!exposed(key) || value(key)!==query.orderId) continue;
      if (row.closest('[aria-busy=true]') || cells.length!==labels.length ||
          [...headers[0],...cells].some(c=>c.colSpan>1 || c.rowSpan>1 ||
            +c.getAttribute("aria-colspan")>1 || +c.getAttribute("aria-rowspan")>1) ||
          indices.some(i=>i<0 || !exposed(headers[0][i]) || !exposed(cells[i]))) return unavailable;
      const [,id,side,qty,type,status,limit]=indices.map(i=>value(cells[i]));
      if (id.toUpperCase().replace(/\s/g,"")!==query.id || side.toUpperCase()!==query.side ||
          !/^\d+$/.test(qty) || +qty!==query.quantity || type.toUpperCase()!==query.type ||
          (query.type==="LIMIT" && (!/^\$?\d+(\.\d+)?$/.test(limit) || Number(limit.replace("$",""))!==query.limit)))
        return {status:"mismatch"};
      if (!/^(?:new|open|active|received|submitted|accepted|pending(?: new| cancel| replace)?|working|partial(?:ly filled)?|filled|cancelled|canceled|expired|rejected|replaced|suspended)$/i.test(status))
        return unavailable;
      hits.push(status);
    }
  }
  return hits.length===1 ? {status:"displayed",label:hits[0],at:Date.now()} : unavailable;
}

// The broker reader is observational. An OFF label is never authority to write.
// No website, gateway message, DOM marker or extension setting supplies a driver.
function nativeBlockers(observed,includeTicket=true) {
  const click=observed?.oneClick==="on" ? "One-click trading appears on." :
    observed?.oneClick==="off" ? "One-click appears off, but is unverified." :
    "One-click state unknown.";
  return (includeTicket?ticketDiagnostic(observed?.ticket)+" ":"")+click+
    " Paper Mirror has no verified Vanquish account. Draft layout and non-submitting behavior unverified.";
}

// Only the loopback terminal test fixture supplies an isolated draft surface.
// The production extension has no site writer. Recheck synchronously on the
// explicit button action and compare a separate read of every populated field.
function bindTicketPrefill(terminal,context) {
  const button=document.getElementById("pv-prefill"), reason=document.getElementById("pv-why");
  if (!button || !reason) return {block(){},offer(){},refresh(){}};
  const local=location.protocol==="http:" && location.origin==="http://127.0.0.1:8770" ? terminal : null;
  let candidate=null;
  const attempted=new Set();
  function block(message) {
    candidate=null;
    button.disabled=true;
    reason.textContent="Prefill blocked · "+message;
  }
  function unsafe(snapshot,terms,after=false) {
    if (!snapshot || snapshot.layoutVerified!==true) return "Draft layout unverified.";
    if (snapshot.draftOnly!==true) return "Non-submitting controls unverified.";
    if (snapshot.oneClick!==false) return snapshot.oneClick===true ?
      "One-click trading is on." : "One-click state unknown.";
    if (snapshot.account!==terms.account) return "Selected account changed or unverified.";
    if (snapshot.contract!==terms.id) return "Exact contract changed or unverified.";
    if (!after && (snapshot.empty!==true || snapshot.draft!=null))
      return "Existing ticket or empty state unverified.";
    if (!after) {
      const {bid,ask}=snapshot;
      if (!Number.isFinite(bid) || !Number.isFinite(ask) || bid<=0 || bid>ask)
        return "No valid two-sided quote.";
      if (terms.limit!==null && (terms.side==="BUY TO OPEN"?ask>terms.limit:bid<terms.limit))
        return "Quote outside the signal limit. Limit unchanged.";
    }
    return "";
  }
  function inspect(item) {
    if (!local || !item) return "No verified draft path.";
    const issue=context(item);
    if (issue) return issue;
    if (attempted.has(item.s.signal_id)) return "Duplicate signal ID.";
    return unsafe(local.inspect(),item.terms);
  }
  function refresh() {
    if (!candidate) return;
    try {
      const problem=inspect(candidate);
      if (problem) return block(problem);
      button.disabled=false;
      reason.textContent="Local mock only · Empty ticket verified. No submission.";
    } catch {block("Unable to verify the ticket.");}
  }
  function offer(item,observed,priceConflict) {
    if (!local) return block(nativeBlockers(observed));
    if (observed.ticket) return block(ticketDiagnostic(observed.ticket));
    if (observed.oneClick==="on") return block("One-click trading is on.");
    if (priceConflict) return block("Quote outside the signal limit.");
    candidate=item;
    refresh();
    // Follow mode can exercise the full draft operation in the isolated
    // loopback fixture. No terminal object exists in a Chrome side panel.
    if (item.follow && !button.disabled) writeLocal();
  }
  button.onclick=event=>{
    if (!local || !candidate) {button.disabled=true;return;}
    if (!event?.isTrusted || button.disabled) return;
    writeLocal();
  };
  function writeLocal() {
    if (!local || !candidate || button.disabled) return;
    const item=candidate;
    candidate=null;
    button.disabled=true;
    try {
      const problem=inspect(item);
      if (problem) return block(problem);
      const {account,id,side,quantity,type,limit}=item.terms;
      attempted.add(item.s.signal_id);
      // Account is checked independently and is never a writable field.
      local.writeDraft({id,side,quantity,type,limit});
      const check=local.inspect();
      const issue=unsafe(check,item.terms,true) || context(item);
      if (issue) return block("STOP · "+issue+" Inspect the mock draft. No retry.");
      const expected={account,id,side,quantity,type,limit};
      const names={id:"contract",type:"order type"};
      const changes=Object.keys(expected).filter(k=>check.draft?.[k]!==expected[k]).map(k=>names[k]||k);
      if (changes.length || check.empty!==false)
        return block("STOP · Draft mismatch in "+(changes.join(", ")||"ticket state")+". No retry.");
      reason.textContent="Mock draft verified · Account, contract and all terms match. Nothing submitted.";
    } catch {block("STOP · Draft or readback unavailable. No retry.");}
  }
  block("Preview a fresh signal first.");
  return {block,offer,refresh};
}

// Manual entry lives only in the panel. The expected terms come exclusively
// from the validated signal, never the observed chain or ticket.
function manualValues(s,terms) {
  const c=s.contract;
  return Object.freeze({root:c.root,expiry:c.expiration,strike:String(c.strike),
    right:c.option_type,side:terms.side,qty:String(terms.quantity),type:terms.type,
    limit:terms.limit===null ? null : terms.limit.toFixed(2)});
}
function ticketFields(t) {
  if (t?.status!=="summary") return {};
  const m=/^(SPY|QQQ|SPXW?)(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/.exec(t.id);
  if (!m) return {};
  const [,root,y,month,day,side,k]=m;
  return {root,expiry:"20"+y+"-"+month+"-"+day,strike:String(Number(k)/1000),
    right:side==="C"?"CALL":"PUT",side:t.action,qty:String(t.quantity),
    type:t.type??"LIMIT",limit:t.limit===null?null:t.limit};
}
// Track only the picker selection made by this panel. Never select a
// website row, replace a manual choice, or put a signal on the clipboard
// without a fresh user action.
function panelSelection() {
  const picker=document.getElementById("dx-picker"), code=document.getElementById("dx-code");
  let owned="";
  function release() {
    if (!owned) return;
    if (picker.value===owned) picker.value="";
    if (code.value===owned) code.value="";
    delete picker.dataset.signal;
    owned="";
  }
  function select(id) {
    if (!picker || !code || picker.disabled || picker.hidden) return "Run Check site again.";
    if (code.value || picker.value) return "Clear the manual selection with Check site.";
    if ([...picker.options].filter(o=>!o.disabled && o.value===id && o.text===id).length!==1)
      return "Exact contract absent from the checked list. Run Check site again.";
    owned=picker.dataset.signal=id;
    picker.value=code.value=id;
    return validate(id);
  }
  function validate(id) {
    if (!owned) return "";
    return owned!==id || picker.hidden || picker.disabled || picker.value!==id ||
      picker.selectedOptions[0]?.text!==id || code.value!==id ?
      "Executor contract selection changed." : "";
  }
  return {select,release,validate};
}
function bindManualCard({read,origin,context,active,pin,siteOK,picker,onBlocked}) {
  const el=id=>document.getElementById(id);
  const card=el("pv-card"),status=el("pv-copy-state"),time=el("pv-time"),compare=el("pv-compare");
  const buttons=[...card.querySelectorAll("button[data-field]"),el("pv-occ")];
  const stage=el("pv-stage"),summary=el("pv-readback");
  function badge(state,message) {
    stage.dataset.state=state;
    stage.textContent=message;
  }
  let item=null, interval, enabled=false, busy=false, scan=null, nextRead=0;
  const selection=()=>window.getSelection();
  function off(reason,caption="Locked") {
    picker.release();
    if (item && caption!=="Checking") {
      badge(caption==="Expired"?"expired":"conflict",
        caption==="Expired"?"Expired · Historical signal only":"Stopped · "+reason);
      if (caption!=="Expired") onBlocked();
    }
    enabled=false;
    clearInterval(interval);
    card.dataset.copy="off";
    time.textContent=caption;
    status.textContent=reason;
    for (const b of buttons) b.disabled=true;
    const range=selection();
    if (range?.rangeCount && range.getRangeAt(0).intersectsNode(card)) range.removeAllRanges();
  }
  function reset() {
    off("Checking the exact contract…","Checking");
    item=null;
    busy=false;
    scan=null;
    compare.disabled=true;
    summary.textContent="";
    badge("waiting","Paper signal · Checking site");
    el("pv-ticket").textContent="Ticket unknown";
  }
  function render(t,labelCheck) {
    const actual=ticketFields(t);
    let mismatch=false;
    for (const k of Object.keys(item.values)) {
      const target=el("match-"+k);
      const expected=k==="limit"?item.terms.limit:item.values[k];
      const label=actual[k]===undefined?"Unknown":actual[k]===expected?"Match":"Differs";
      target.textContent=target.dataset.state=label;
      target.title=label==="Differs"?"Ticket shows "+(actual[k]??"no limit"):"";
      if (label==="Differs") mismatch=true;
    }
    el("pv-ticket").textContent=t?.status==="empty"?"Ticket empty":
      ["summary","occupied"].includes(t?.status)?"Ticket occupied":"Ticket unknown";
    const fields=Object.keys(item.values);
    const differences=fields.filter(k=>el("match-"+k).dataset.state==="Differs")
      .map(k=>el("pv-"+k).previousElementSibling.textContent+" "+(actual[k]??"none"));
    const complete=fields.every(k=>el("match-"+k).dataset.state==="Match");
    summary.dataset.state=mismatch||labelCheck==="different"?"conflict":"unchecked";
    summary.textContent=labelCheck==="different"?"STOP · Account labels differ.":
      mismatch?"STOP · Ticket shows "+differences.join(", ")+".":
      complete?"8 of 8 terms match · Verify the account yourself.":
      t?.status==="empty"?"No native draft to compare.":"Native fields unverified.";
    el("pv-account").textContent=item.terms.account+" · Paper only · "+
      (labelCheck==="same"?"Site labels agree · account unverified":
       labelCheck==="different"?"Site account differs":"Vanquish account unknown");
    if (labelCheck==="different") return "Account display mismatch. Copy locked.";
    if (mismatch || (t?.status==="summary" && !actual.root))
      return "Ticket mismatch. Copy locked.";
    if (t?.status==="occupied" || t?.status==="unverified")
      return "Ticket terms unclear. Copy locked.";
    return "";
  }
  function start(next) {
    reset();
    item=next;
    item.values=manualValues(next.s,next.terms);
    for (const [key,value] of Object.entries(item.values)) {
      const field=el("pv-"+key);
      field.textContent=key==="limit"?(value===null?"None · market":"$"+value):value;
    }
    render(null);
  }
  function problem() {
    if (!item || item!==active()) return "Signal changed.";
    if (document.hidden) return "Panel hidden.";
    if (Date.now()>=item.expires || performance.now()>=item.until) return "Expired signal.";
    const issue=context(item)||picker.validate(item.terms.id);
    if (issue) return issue;
    // Verify the displayed draft independently before every copy and
    // listen cycle. Values come from the locked paper signal only.
    if (el("pv-code").textContent!==item.terms.id ||
        Object.entries(item.values).some(([k,v])=>el("pv-"+k).textContent!==
          (k==="limit"?(v===null?"None · market":"$"+v):v)))
      return "Executor draft readback mismatch.";
    return "";
  }
  function check() {
    if (!enabled) return false;
    const reason=problem();
    if (reason) {off(reason+" Copy locked.",/expired/i.test(reason)?"Expired":"Locked");return false;}
    const ms=Math.min(item.expires-Date.now(),item.until-performance.now());
    time.textContent=Math.max(0,ms/1000).toFixed(1)+"s left";
    return true;
  }
  function verify(r,documentId) {
    const p=pin();
    if (!p || (p.documentId && p.documentId!==documentId)) return "Tab document changed.";
    if (!r || r.status!=="observed" || r.code!==item.terms.id || !Number.isFinite(r.bid) ||
        !Number.isFinite(r.ask) || r.bid<=0 || r.ask<r.bid || !Number.isFinite(r.capturedAt) ||
        Math.abs(Date.now()-r.capturedAt)>2500) return "No unique visible contract match.";
    const issue=render(r.ticket,r.labelCheck);
    if (r.labelCheck==="different") return issue;
    if (!p.continuity) return "Copy locked. Show one selected account label, then run Check site again.";
    if (p.continuity!==r.continuity) {
      render(null);
      return "Account display changed or unavailable. Copy locked.";
    }
    return issue;
  }
  function offer(r,documentId) {
    compare.disabled=false;
    item.lastTicket=JSON.stringify(r.ticket);
    let reason=verify(r,documentId)||problem();
    if (!reason && item.follow) reason=picker.select(item.terms.id)||problem();
    if (reason) {off(reason);return;}
    badge("selected",item.follow?"Draft checked in Executor · Vanquish unchanged":"Exact quote matched · Vanquish unchanged");
    enabled=true;
    card.dataset.copy="on";
    status.textContent="Copy one field at a time. Verify the account yourself.";
    for (const b of buttons) b.disabled=b.id!=="pv-occ" && item.values[b.dataset.field]===null;
    nextRead=performance.now()+300;
    check();
    interval=setInterval(()=>{
      if (!check() || busy || scan || performance.now()<nextRead) return;
      void observe(false);
    },100);
  }
  // Re-read through the existing isolated script. A click must always start a
  // new scan, including if a background read was already in flight.
  async function observe(explicit) {
    const original=item,p=pin(),token={};
    scan=token;
    try {
      const before=await chrome.tabs.get(p.id);
      if (scan!==token || item!==original) return false;
      if (!siteOK(before)) throw Error();
      const replies=await read(p.id,original.terms.id,origin);
      const after=await chrome.tabs.get(p.id);
      if (scan!==token || item!==original) return false;
      if (!siteOK(after) || replies?.length!==1) throw Error();
      const r=replies[0].result;
      const issue=verify(r,replies[0].documentId);
      if (issue) {
        if (r?.status!=="observed" || r.code!==original.terms.id ||
            (p.documentId && p.documentId!==replies[0].documentId)) render(null);
        off(issue);
      }
      if (explicit || issue || original.lastTicket!==JSON.stringify(r?.ticket)) {
        original.lastTicket=JSON.stringify(r?.ticket);
        const at=new Date().toLocaleTimeString("en-US",{timeZone:"America/New_York"});
        const shown=r?.status==="observed" && r.code===original.terms.id &&
          (!p.continuity || p.continuity===r.continuity) && (!p.documentId || replies[0].documentId===p.documentId);
        el("pv-comparison").textContent="Ticket check "+at+" ET · "+
          (shown?reviewTicket(r.ticket,original.terms):"Ticket details unknown.")+
          " Account unverified. Signal price unchanged."+
          (shown?"\nBid $"+r.bid.toFixed(2)+" · Ask $"+r.ask.toFixed(2)+" · quote freshness unverified.":"");
      }
      return !issue && check();
    } catch {
      if (item===original && scan===token) {
        render(null);
        off("Tab changed or read unavailable. Copy locked.");
        el("pv-comparison").textContent="No current ticket comparison available.";
      }
      return false;
    } finally {
      if (scan===token) {scan=null;nextRead=performance.now()+300;}
    }
  }
  function selectValue(k) {
    const field=el("pv-"+k),range=document.createRange(),sel=selection();
    range.selectNodeContents(field);
    if (k==="limit") range.setStart(field.firstChild,1);
    sel.removeAllRanges();
    sel.addRange(range);
    status.textContent="Clipboard unavailable. Selected "+(k==="code"?"contract":field.previousElementSibling.textContent)+
      " · press Ctrl+C while fresh.";
  }
  for (const b of buttons) b.onclick=async event=>{
    if (!event.isTrusted || busy || b.disabled || !check()) return;
    const original=item,k=b.id==="pv-occ"?"code":b.dataset.field,value=k==="code"?item.terms.id:item.values[k];
    if (typeof value!=="string") return;
    busy=true;
    try {
      if (!await observe(false) || item!==original || !check()) return;
      if (typeof navigator.clipboard?.writeText!=="function") {selectValue(k);return;}
      try {
        await navigator.clipboard.writeText(value);
        if (item===original && check()) status.textContent=(k==="code"?"OCC code":el("pv-"+k).previousElementSibling.textContent)+" copied.";
      } catch {
        if (item===original && check()) selectValue(k);
      }
    } finally {if (original===item) busy=false;}
  };
  compare.onclick=async event=>{
    if (!event.isTrusted || !item || busy || compare.disabled) return;
    const original=item;
    busy=compare.disabled=true;
    try {await observe(true);}
    finally {if (original===item) busy=compare.disabled=false;}
  };
  const guard=event=>{if(!check()) event.preventDefault();};
  card.oncopy=card.oncut=card.ondragstart=guard;
  document.addEventListener("copy",event=>{
    const sel=selection();
    if (sel?.rangeCount && sel.getRangeAt(0).intersectsNode(card)) guard(event);
  },true);
  document.addEventListener("visibilitychange",()=>{
    if (document.hidden && item) off("Panel hidden. Copy locked.");
  });
  return {reset,start,offer,off,check};
}

function bindOrderPreview(read,origin,terminal=null) {
  const el=id=>document.getElementById(id), arm=el("dx-once");
  if (!arm) return {update(){},clear(){}};
  const note=el("pv-note"),card=el("pv-card"),history=el("pv-history"),lookup=el("pv-lookup");
  const seen=new Set();
  const follow=el("pv-follow"), picker=panelSelection();
  let session=null;
  let armed=false, cursor=0, version=0, state, tab, current, timer, pending=false, available=false;
  // The gateway appends _receipt when the encrypted link acknowledges delivery.
  // It can arrive during the two DOM reads without changing the signal.
  const fingerprint=({_receipt,...signal})=>JSON.stringify(signal);
  const sourceStamp=f=>JSON.stringify([f.client,f.connections,f.since,f.targets,
    f.targets?.map?.(id=>[f.accounts?.[id]?.id,f.accounts?.[id]?.status])]);
  function controls() {
    arm.disabled=!available || pending || !!session;
    if (!follow) return;
    follow.disabled=!session && (!available || pending || armed);
    follow.setAttribute("aria-pressed",String(!!session));
    follow.textContent=session?"Stop following":"Follow signals";
  }
  function stopFollowing() {
    session=null;
    controls();
  }
  const context=item=>{
    const now=Date.now();
    if (!available || pending || current!==item || !state?.connected || !state.paper ||
        !state.source_ok || state.halt || state.mode!=="Observer" ||
        !Number.isFinite(state.wall) || Math.abs(now-state.wall)>3500)
      return "Paper Mirror unavailable or stale.";
    const matches=state.seen.filter(s=>s?.signal_id===item.s.signal_id);
    if (matches.length!==1 || fingerprint(matches[0])!==item.identity || state.seq!==item.s.seq)
      return "Signal changed, duplicated or superseded.";
    const selected=el("dx-code")?.value.trim().toUpperCase().replace(/\s+/g,"");
    const c=item.s.contract;
    const dot="."+c.root+c.expiration.slice(2).replace(/-/g,"")+
      (c.option_type==="CALL"?"C":"P")+c.strike;
    if (selected && selected!==item.terms.id && selected!==dot) return "Selected contract differs.";
    if (el("account")?.value && el("account").value!==item.terms.account)
      return "Selected paper account differs.";
    if (item.source!==sourceStamp(state)) return "Connection or paper account changed.";
    if (state.targets && (state.targets.length!==1 || state.targets[0]!==item.terms.account ||
        (state.accounts && state.accounts[item.terms.account]?.status!=="ACTIVE")))
      return "Paper account changed or unavailable.";
    return previewProblem(item.s,state,now);
  };
  const prefill=bindTicketPrefill(terminal,context);
  const manual=bindManualCard({read,origin,context,active:()=>current,pin:()=>tab,siteOK,picker,
    onBlocked:stopFollowing});
  const money=n=>n.toLocaleString("en-US",{style:"currency",currency:"USD"});
  function clear(message="Run Check site and connect the paper mirror in Observer mode.",keepSession=false) {
    ++version;
    if (!keepSession) session=null;
    clearTimeout(timer);
    manual.reset();
    current=null;
    armed=pending=false;
    arm.textContent="Preview next signal";
    controls();
    card.hidden=history.hidden=true;
    el("pv-order").value="";
    el("pv-result").textContent="";
    note.textContent=message;
    prefill.block(message);
  }
  function siteOK(t) {
    return t?.active && tab && t.id===tab.id && t.url===tab.url &&
      t.windowId===tab.windowId && new URL(t.url).origin===origin;
  }
  function show(s) {
    const terms=previewTerms(s);
    const expires=previewDeadline(s,state);
    current={s:structuredClone(s),terms:Object.freeze(terms),identity:fingerprint(s),source:sourceStamp(state),follow:!!session,
      expires,until:performance.now()+Math.max(0,expires-Date.now())};
    prefill.block("Checking the exact contract.");
    el("pv-code").textContent=terms.id;
    manual.start(current);
    el("pv-total").textContent=money(terms.total)+(terms.side==="BUY TO OPEN"?" debit":" credit");
    el("pv-basis").textContent=(terms.limit===null?"Paper reference bid":"Signal limit")+
      " × 100 × "+terms.quantity+" · before fees";
    el("pv-account").textContent=terms.account+" · Paper only · Vanquish account unknown";
    card.hidden=false;
    if (window.location.protocol==="chrome-extension:") el("dx-preview").scrollIntoView({block:"start"});
    note.textContent="Read-only preview · Checking the exact visible contract…";
    el("pv-comparison").textContent="No site changes. Account and one-click state unverified.";
    const original=current;
    timer=setTimeout(()=>{
      if (current===original) {
        manual.off("Historical signal. Copy locked.","Expired");
        note.textContent=session?"Expired · Listening for the next signal.":"Expired · historical preview only. No order sent.";
        prefill.refresh();
      }
    },Math.max(0,expires-Date.now()));
  }
  async function preview(s) {
    const issue=previewProblem(s,state,Date.now());
    if (issue) {clear("Rejected · "+issue);return;}
    const token=++version;
    show(s);
    pending=true;
    controls();
    const finish=msg=>{
      if (version!==token) return;
      pending=false;
      controls();
      const rejected=previewProblem(s,state,Date.now());
      if (rejected) {clear("Rejected · "+rejected);return;}
      note.textContent="Unsubmitted · Read-only preview";
      el("pv-comparison").textContent=msg;
    };
    const signalOnly=message=>{
      finish("Signal only · "+message);
      if (current && version===token) {
        stopFollowing();
        note.textContent="Site match rejected · Paper signal only";
        manual.off("Copy locked. No confirmed site match.");
        prefill.block(message);
      }
    };
    try {
      const before=await chrome.tabs.get(tab.id);
      if (version!==token) return;
      if (!siteOK(before)) return signalOnly("STOP · Vanquish tab changed or inactive.");
      const workflow=globalThis.QDStudio;
      const run=workflow && await workflow.follow(s,state,()=>version===token && current?.s.signal_id===s.signal_id &&
        state?.seq===s.seq && state?.connected && state?.source_ok && !state.halt && state?.mode==="Observer");
      if (version!==token) return;
      if (run && !run.ok) return signalOnly(run.error);
      const response=run?run.frames:await read(tab.id,s.instrument_id,origin);
      const after=await chrome.tabs.get(tab.id);
      if (version!==token) return;
      if (!siteOK(after)) return signalOnly("STOP · Vanquish tab changed or inactive.");
      const r=response?.length===1?response[0].result:null;
      if (r?.status!=="observed" || r.code!==s.instrument_id || !Number.isFinite(r.bid) ||
          !Number.isFinite(r.ask) || r.bid<=0 || r.ask<r.bid || !Number.isFinite(r.capturedAt) ||
          Math.abs(Date.now()-r.capturedAt)>2500) {
        signalOnly("No unique exact quote ("+(r?.status||"unavailable")+"). Nothing changed.");
        return;
      }
      const over=current.terms.side==="BUY TO OPEN" && r.ask>current.terms.limit;
      const under=current.terms.side==="SELL TO CLOSE" && current.terms.limit!==null && r.bid<current.terms.limit;
      const when=new Date(r.capturedAt).toLocaleTimeString("en-US",{timeZone:"America/New_York"});
      const detail="Bid "+money(r.bid)+" · Ask "+money(r.ask)+" · observed "+when+" ET · quote freshness unverified.\n"+
        (under?"STOP · Bid below signal limit. Limit unchanged.\n":"")+
        (over?"STOP · Ask above signal limit. Limit unchanged.\n":"")+reviewTicket(r.ticket,current.terms);
      finish(detail);
      if (current && version===token) {
        history.hidden=false;
        manual.offer(r,response[0].documentId);
        if (!current.follow || session) prefill.offer(current,r,under||over);
        else prefill.block(nativeBlockers(r));
        if (session) note.textContent="Unsubmitted · New signal matched in Executor.";
      }
    } catch {if (version===token) signalOnly("STOP · Website read unavailable. No retry.");}
  }
  el("account")?.addEventListener("change",()=>{
    if (current || armed || session) clear("Paper account changed. Preview stopped.");
  });
  arm.onclick=()=>{
    if (arm.disabled) return;
    if (armed) {clear("Preview cancelled.");arm.disabled=false;return;}
    clear("Waiting for one new paper signal…");
    cursor=state.seq;
    arm.textContent="Cancel preview";
    armed=true;
    controls();
  };
  if (follow) follow.onclick=event=>{
    if (!event.isTrusted || follow.disabled) return;
    if (session) {clear("Stopped following. No site changes.");return;}
    if (!available || !state || !tab || pending || armed) return;
    clear("Waiting for a new signal. Keep Vanquish visible.");
    if (tab.labelCheck==="different") {
      note.textContent="Follow blocked. Account labels differ. Check the ticket and run Check site again.";
      return;
    }
    if (!tab.continuity || !tab.documentId) {
      note.textContent="Follow blocked. Show one selected account label and run Check site again.";
      return;
    }
    if (el("dx-code").value || el("dx-picker").value) {
      note.textContent="Manual selection preserved. Run Check site before following.";
      return;
    }
    if (!Array.isArray(state.targets) || state.targets.length!==1 ||
        (el("account")?.value && el("account").value!==state.targets[0])) {
      note.textContent="Follow blocked. Select the single Paper Mirror account in Executor.";
      return;
    }
    if (document.hidden || Math.abs(Date.now()-state.wall)>3500) {
      note.textContent="Follow blocked. Panel hidden or paper stream stale.";
      return;
    }
    cursor=state.seq;
    session={source:sourceStamp(state),tab};
    controls();
  };
  document.addEventListener("visibilitychange",()=>{
    if (document.hidden && (session || armed || pending || current?.follow))
      clear("Panel hidden. Following stopped.");
  });
  lookup.onclick=async()=>{
    const id=el("pv-order").value.trim(), output=el("pv-result");
    if (!current || history.hidden || !/^[A-Za-z0-9_-]{1,80}$/.test(id)) {
      output.textContent="Enter the exact Vanquish order ID.";return;
    }
    const token=version, {id:code,side,type,quantity,limit}=current.terms;
    lookup.disabled=true;
    output.textContent="Reading the visible Orders table…";
    el("pv-order").value="";
    try {
      const before=await chrome.tabs.get(tab.id);
      if (token!==version || !siteOK(before)) throw Error();
      const response=await read(tab.id,{orderId:id,id:code,side,type,quantity,limit},origin,true);
      const after=await chrome.tabs.get(tab.id);
      if (token!==version || !siteOK(after)) throw Error();
      const r=response?.length===1?response[0].result:null;
      output.textContent=r?.status==="displayed" ?
        "Vanquish showed “"+r.label+"” at "+new Date(r.at).toLocaleTimeString("en-US",{timeZone:"America/New_York"})+
          " ET for the ID entered. Account unverified. No link to a paper fill is assumed." :
        r?.status==="mismatch"?"STOP · Order details differ. Status unverified.":"No unique, fully visible order row. Status unverified.";
    } catch {if (token===version) output.textContent="Order status unavailable.";}
    finally {lookup.disabled=false;}
  };
  function update(next,pinned,issue) {
    state=next;
    tab=pinned;
    const list=state?.seen;
    const wasAvailable=available;
    available=!issue && Array.isArray(list) && state.mode==="Observer" && Number.isSafeInteger(state.seq);
    if (!available) {
      clear(issue||"Use Observer mode for one preview without mock execution.");
      return;
    }
    if (!wasAvailable) {
      note.textContent="Ready · Preview one new paper signal.";
      prefill.block("Preview a fresh signal first. Vanquish account and draft controls unverified.");
    }
    controls();
    const fresh=list.filter(s=>Number.isInteger(s?.seq) && s.seq>cursor && s.seq<=state.seq);
    const repeat=fresh.some(s=>seen.has(s.signal_id));
    for (const s of list) if (typeof s?.signal_id==="string") seen.add(s.signal_id);
    if (session) {
      if (session.tab!==pinned || session.source!==sourceStamp(state) || state.seq<cursor || document.hidden) {
        clear("Tab, connection or paper account changed. Following stopped.");
        return;
      }
      if (state.seq>cursor) {
        const next=fresh[0];
        if (pending || fresh.length!==1 || next?.seq!==cursor+1 || state.seq!==cursor+1 ||
            repeat || list.filter(s=>s?.signal_id===next?.signal_id).length!==1) {
          clear(repeat?"Duplicate signal ID. Following stopped.":"Overlapping or missing signals. Following stopped.");
          return;
        }
        // Invalidate the prior panel draft before checking the next one.
        // Identical snapshots (including encrypted receipts) never re-arm it.
        clear("Checking next signal…",true);
        cursor=state.seq;
        void preview(next);
        return;
      }
    }
    if (current) {
      if (state.seq!==current.s.seq || current.source!==sourceStamp(state)) {
        clear(state.seq!==current.s.seq?"Expired · Signal superseded. Preview stopped.":
          "Paper account or connection changed. Preview stopped.");
        return;
      }
      const same=list.filter(s=>s?.signal_id===current.s.signal_id);
      if (same.length!==1 || same.some(s=>fingerprint(s)!==current.identity) ||
          list.some(s=>s?.seq===current.s.seq && s.signal_id!==current.s.signal_id)) {
        clear("Duplicate or changed signal · Preview stopped.");return;
      }
    }
    manual.check();
    prefill.refresh();
    if (!armed || state.seq===cursor) return;
    armed=false;
    arm.textContent="Preview next signal";
    controls();
    if (fresh.length!==1 || state.seq!==cursor+1 || repeat ||
        list.filter(s=>s?.signal_id===fresh[0]?.signal_id).length!==1) {
      clear(repeat?"Duplicate signal ID · Skipped.":"Ambiguous or missing signals · No preview.");return;
    }
    preview(fresh[0]);
  }
  return {update,editing(){return !!session || pending || armed || !!current;},clear(){available=false;clear();}};
}

function bindPaperReview(read, selectedOrigin) {
  const button=document.getElementById("dx-auto"), status=document.getElementById("dx-feed"),
    results=document.getElementById("dx-checks");
  if (!button || !status || !results) return {pin(){},clear(){}};
  const origin=DXTRADE_TARGETS.vanquish;
  const preview=bindOrderPreview(read,origin);
  let pin=null, latest=null, running=false, revision=0, cursor=0, queue=Promise.resolve();
  function reason() {
    if (!pin || selectedOrigin()!==origin) return "Run Check site on Vanquish first.";
    if (!latest?.connected || !latest.paper) return "Connect the Quant Desk paper mirror.";
    if (!latest.source_ok || latest.halt || !["Observer","Mock Manual","Mock Automatic"].includes(latest.mode) ||
        !Number.isInteger(latest.seq) || !Number.isFinite(latest.wall) ||
        Math.abs(Date.now()-latest.wall)>3500) return "Paper stream paused, stale or halted.";
    return "";
  }
  function show() {
    const issue=reason();
    button.disabled=!!issue;
    button.textContent=running?"Stop automatic checks":"Check new paper signals";
    status.textContent=issue || (running?"Listening for new paper signals. Only visible contracts can match.":"Ready for automatic checks.");
  }
  function stop() {
    revision++;
    running=false;
    results.replaceChildren();
    show();
  }
  function report(message) {
    const line=document.createElement("li");
    line.textContent=message;
    results.prepend(line);
    if (results.children.length>8) results.lastElementChild.remove();
  }
  async function compare(s,version) {
    if (version!==revision || !running || globalThis.QDStudio?.isLocked()) return;
    const id=s.instrument_id;
    const issue=reason() || paperReview(s,Date.now());
    if (issue) {report("Skipped · "+issue);return;}
    const ticket=s.action+" × "+s.quantity+" · "+id;
    const tab=pin;
    try {
      const current=await chrome.tabs.get(tab.id);
      if (version!==revision) return;
      if (current.url!==tab.url || !current.active || new URL(current.url).origin!==origin) {
        report(ticket+" · Vanquish tab inactive or changed");return;
      }
      const run=globalThis.QDStudio && await globalThis.QDStudio.follow(s,latest,()=>version===revision && running && !reason(),true);
      if (run && !run.ok) {if(version===revision)report(run.error);return;}
      const observed=run?run.frames:await read(tab.id,id,origin);
      const after=await chrome.tabs.get(tab.id);
      if (version!==revision || !running) return;
      const blocked=reason() || paperReview(s,Date.now());
      if (blocked || after.url!==tab.url || !after.active) {
        report(ticket+" · "+(blocked || "Tab changed"));return;
      }
      const r=observed[0]?.result;
      if (r?.status!=="observed" || r.code!==id || !Number.isFinite(r.bid) || !Number.isFinite(r.ask) ||
          r.bid<=0 || r.bid>r.ask || !Number.isFinite(r.capturedAt) || Math.abs(Date.now()-r.capturedAt)>2500) {
        report(ticket+" · No verified match · "+(r?.status==="observed"?"invalid result":r?.status||"unavailable"));return;
      }
      const exit=s.action==="SELL_TO_CLOSE";
      const quote=exit?"Bid "+r.bid+" · paper reference "+s.reference_bid :
        "Ask "+r.ask+" · ceiling "+s.maximum_entry_price+(r.ask>s.maximum_entry_price?" · ABOVE LIMIT":" · at/below limit");
      const at=new Date(r.capturedAt).toLocaleTimeString("en-US",{timeZone:"America/New_York"});
      report(at+" ET · "+ticket+" · "+quote+ticketNote(r.ticket,id,s)+" · quote freshness unverified");
    } catch {
      if (version===revision) report(ticket+" · Site unavailable. Run Check site again.");
    }
  }
  button.onclick=()=>{
    if (running || reason()) {stop();preview.update(latest,pin,reason());return;}
    preview.update(latest,pin,"Stop automatic checks to preview just one signal.");
    running=true;
    cursor=latest.seq; // No replay of previously delivered paper fills.
    show();
  };
  updateDxtradeSignals=state=>{
    latest=state;
    preview.update(state,pin,reason() || (running?"Stop automatic checks to preview just one signal.":""));
    if (reason() || (running && state.seq<cursor)) {stop();return;}
    show();
    if (!running) return;
    const fresh=state.seen.filter(s=>Number.isInteger(s.seq) && s.seq>cursor && s.seq<=state.seq)
      .sort((a,b)=>a.seq-b.seq);
    const version=revision;
    for (const s of fresh) {
      if (s.seq<=cursor) continue;
      if (s.seq>cursor+1) report("Signal sequence gap. Earlier checks unavailable.");
      cursor=s.seq;
      queue=queue.then(()=>compare(s,version));
    }
  };
  return {
    pin(tab,continuity,documentId,labelCheck){pin={id:tab.id,url:tab.url,windowId:tab.windowId,continuity,documentId,labelCheck};stop();preview.update(latest,pin,reason());},
    editing(){return preview.editing?.();},
    clear(){pin=null;stop();preview.clear();}
  };
}

// One isolated quote exercise per panel. No gateway commands, account binding,
// clipboard, storage, website writer or synthetic fallback. Each alert has to
// resolve its own exact quote in the original document, including the exit.
function bindVanquishDemo(read, selectedOrigin, review) {
  const el=id=>document.getElementById(id);
  const origin=DXTRADE_TARGETS.vanquish, box=el("dx-demo"), picker=el("dx-picker");
  const buttons=["call","put","sell","cycle"].map(id=>el("demo-"+id));
  const save=el("demo-save"), clear=el("demo-clear"), note=el("demo-note");
  const prices=new Intl.NumberFormat("en-US",{style:"currency",currency:"USD",maximumFractionDigits:4});
  const time=new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",hour12:false,
    hour:"2-digit",minute:"2-digit",second:"2-digit",fractionalSecondDigits:3});
  const day=new Intl.DateTimeFormat("sv-SE",{timeZone:"America/New_York"});
  let checked=null, selection=null, legs=[], generation=0, busy=false, file=null;
  const show=(message,tone="")=>{note.textContent=message;note.dataset.tone=tone;};
  function matches(tab) {
    return checked && tab?.active===true && tab.id===checked.id && tab.windowId===checked.windowId &&
      tab.url===checked.url && selectedOrigin()===origin && !document.hidden;
  }
  function sameDocument(frame) {
    return checked && frame?.documentId===checked.documentId && (frame.frameId??0)===0 &&
      frame.result?.labelCheck!=="different" && frame.result?.continuity===checked.continuity;
  }
  function manual(code) {
    return code && !picker.hidden && !picker.dataset.signal && picker.value===code &&
      el("dx-code").value===code && picker.selectedOptions[0]?.text===code &&
      checked?.codes.has(code) && !review.editing?.();
  }
  function controls() {
    const ok=!busy && !!selection && manual(selection.code);
    const open=legs.length===1;
    const allowed=[!open && selection?.right==="C",!open && selection?.right==="P",open,!open];
    buttons.forEach((button,i)=>{button.disabled=!ok || !allowed[i];});
    clear.hidden=!busy && !legs.length;
    clear.textContent=busy?"Stop demo":"Clear demo";
    box.setAttribute("aria-busy",String(busy));
  }
  function dropFile() {
    if (file) URL.revokeObjectURL(file);
    file=null;
    save.removeAttribute("href");
    save.hidden=true;
  }
  function erase() {
    ++generation;
    busy=false;
    legs=[];
    dropFile();
    el("demo-events").replaceChildren();
    el("demo-total").hidden=true;
    el("demo-total").textContent="";
    controls();
  }
  function deselect() {
    selection=null;
    erase();
    el("demo-contract").hidden=true;
    el("demo-name").textContent=el("demo-id").textContent=el("demo-expiry").textContent="";
    show(checked?"Choose a call or put in the visible contract list above.":
      "Run Check site on the active Vanquish tab and choose a visible contract.");
  }
  function reset() {
    checked=null;
    box.hidden=selectedOrigin()!==origin;
    deselect();
  }
  function pin(tab,frame) {
    reset();
    if (!tab.active || !Number.isInteger(tab.windowId) || !frame.documentId ||
        frame.result.labelCheck==="different") {
      show("Keep the original tab active. Check site again with consistent account labels.","error");
      return;
    }
    checked={id:tab.id,windowId:tab.windowId,url:tab.url,documentId:frame.documentId,
      continuity:frame.result.continuity,codes:new Set(frame.result.codes)};
    // Keep the canonical option text/value unchanged for Paper Mirror validation.
    for (const option of picker.options) {
      const c=contract(option.value);
      if (c) option.label=c.title;
    }
    deselect();
  }
  function contract(code) {
    const m=/^(SPXW?|SPY|QQQ)(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/.exec(code);
    if (!m || +m[6]===0) return null;
    const expiry="20"+m[2]+"-"+m[3]+"-"+m[4];
    if (!Number.isFinite(Date.parse(expiry)) || new Date(expiry).toISOString().slice(0,10)!==expiry) return null;
    return {code,expiry,right:m[5],title:m[1]+" · "+expiry+" · "+(+m[6]/1000)+" "+(m[5]==="C"?"Call":"Put")};
  }
  function select(tab,frame,code) {
    const c=contract(code);
    if (!c || !manual(code) || !matches(tab) || !sameDocument(frame) ||
        frame.result.status!=="observed" || frame.result.code!==code) {
      deselect();
      show("Selection unverified. Keep the exact row visible and run Check site again.","error");
      return;
    }
    if (selection?.code===code) return;
    selection=c;
    el("demo-contract").hidden=false;
    el("demo-name").textContent=c.title;
    el("demo-id").textContent=code;
    el("demo-expiry").textContent=c.expiry<day.format(Date.now())?"Past expiration · display replay only":"";
    show("Ready. Full Cycle reads the ask now and the bid after 2 seconds.");
    controls();
  }
  function assertCurrent(token,c) {
    if (token!==generation || selection!==c || !manual(c.code) || document.hidden ||
        picker.disabled || el("dx-check").disabled || selectedOrigin()!==origin)
      throw issue("Selection or panel changed. Run Check site again.");
  }
  const issue=message=>Object.assign(new Error(message),{name:"DemoIssue"});
  async function within(promise,deadline) {
    let timer;
    try {
      return await Promise.race([promise,new Promise((_,reject)=>{
        timer=setTimeout(()=>reject(issue("Site read timed out. No price assumed.")),
          Math.max(0,deadline-performance.now()));
      })]);
    } finally { clearTimeout(timer); }
  }
  function record(leg) {
    legs.push(leg);
    const row=document.createElement("div"), heading=document.createElement("strong");
    const stamp=document.createElement("small"), ticket=document.createElement("small");
    heading.textContent=leg.side+" · 1 × "+prices.format(leg.price)+" · Demo";
    stamp.textContent=time.format(new Date(leg.observedAt))+" ET · "+leg.readMs+" ms to read";
    ticket.textContent=leg.ticket;
    row.append(heading,"Bid "+prices.format(leg.bid)+"  /  Ask "+prices.format(leg.ask),stamp,ticket);
    el("demo-events").append(row);
    if (legs.length===2) {
      const cents=Math.round(legs[1].price*10000)-Math.round(legs[0].price*10000);
      el("demo-total").textContent="Demo change "+prices.format(cents/100)+" · ×100, before fees";
      el("demo-total").hidden=false;
    }
    dropFile();
    // Only allowlisted fields leave the panel, by explicit local download.
    const report={schema:"vanquish-demo-1",executor:"2.3.3",source:"Vanquish display",
      quoteTimeVerified:false,submitted:false,contract:selection.code,quantity:1,legs};
    const blob=new Blob([JSON.stringify(report,null,2)],{type:"application/json"});
    file=save.href=URL.createObjectURL(blob);
    save.hidden=false;
  }
  async function sample(token,c,closing) {
    assertCurrent(token,c);
    const started=Date.now(), start=performance.now();
    const side=closing?"Sell to close":"Buy to open";
    show(side+" · Reading the selected Vanquish row…");
    const deadline=start+2500;
    const tab=await within(chrome.tabs.get(checked.id),deadline);
    assertCurrent(token,c);
    if (!matches(tab)) throw issue("Active tab changed. Run Check site again.");
    const frames=await within(read(tab.id,c.code,origin,false,true),deadline);
    assertCurrent(token,c);
    const after=await within(chrome.tabs.get(tab.id),deadline);
    assertCurrent(token,c);
    if (!matches(after) || frames?.length!==1 || frames[0].documentId!==checked.documentId)
      throw issue("Page changed. Run Check site again.");
    const q=frames[0].result;
    if (q?.status!=="observed") throw issue(formatDxtradeSnapshot(q));
    if (!sameDocument(frames[0])) throw issue("Account display changed. Run Check site again.");
    if (q.code!==c.code || !Number.isFinite(q.bid) || !Number.isFinite(q.ask) ||
        q.bid<=0 || q.ask<q.bid) throw issue("No exact two-sided match. Check the row and expiration.");
    const elapsed=performance.now()-start, now=Date.now();
    if (!Number.isFinite(q.capturedAt) || q.capturedAt<started || q.capturedAt>now ||
        now-started>2500 || elapsed>2500 || (closing && q.capturedAt<=Date.parse(legs[0].observedAt)))
      throw issue("Read took too long or repeated an old sample. No price assumed.");
    const price=closing?q.bid:q.ask;
    const t=q.ticket;
    const ticket=t?.status==="summary"?
      (t.id===c.code?"Ticket contract matches.":"Ticket contract differs.")+" Left untouched.":
      ticketDiagnostic(t);
    record({side,price,bid:q.bid,ask:q.ask,alertAt:new Date(started).toISOString(),
      observedAt:new Date(q.capturedAt).toISOString(),matchedAt:new Date(now).toISOString(),
      readMs:Math.round(elapsed),ticket});
  }
  async function run(kind) {
    const c=selection;
    if (!c || busy || !manual(c.code) || (kind==="sell")!==(legs.length===1) ||
        (kind==="call" && c.right!=="C") || (kind==="put" && c.right!=="P")) return;
    if (kind!=="sell") erase();
    const token=++generation;
    busy=true;
    controls();
    try {
      await sample(token,c,kind==="sell");
      if (token!==generation) return;
      if (kind==="cycle") {
        show("Demo buy recorded. Reading the same contract again in 2 seconds…");
        await new Promise(resolve=>setTimeout(resolve,2000));
        if (token!==generation) return;
        await sample(token,c,true);
      }
      if (token===generation) show(legs.length===1?
        "Demo buy recorded. Test Sell to Close reads the same contract’s bid.":
        "Demo complete · Two separate reads. No order sent.","ok");
    } catch (error) {
      if (token!==generation) return;
      const safe=error instanceof Error && error.name==="DemoIssue" ? error.message :
        "Site read unavailable. Check site again.";
      show((legs.length?"Demo buy only. No exit recorded. ":"No demo price recorded. ")+safe,"error");
    } finally {
      if (token===generation) { busy=false; controls(); }
    }
  }
  buttons.forEach((button,i)=>button.addEventListener("click",event=>{
    if (event.isTrusted && !button.disabled) run(["call","put","sell","cycle"][i]);
  }));
  clear.onclick=()=>{
    erase();
    show("Local demo cleared. No Vanquish changes.");
  };
  for (const id of ["dx-once","pv-follow","dx-auto"])
    el(id)?.addEventListener("click",deselect,true);
  document.querySelector('header [data-op="stop"]')?.addEventListener("click",reset,true);
  document.addEventListener("visibilitychange",()=>{if (document.hidden) reset();});
  reset();
  return {reset,pin,deselect,select};
}

function bindDxtradePanel() {
  const el = (id) => document.getElementById(id);
  const out = el("dx-result");
  if (!out) return;
  const extension = location.protocol === "chrome-extension:";
  el("dx-open").disabled = !extension;
  el("dx-scan").disabled = !extension;
  const target = el("dx-target");
  const selectedOrigin = () => Object.hasOwn(DXTRADE_TARGETS, target.value) ? DXTRADE_TARGETS[target.value] : null;
  target.disabled = !extension;
  const check = el("dx-check"), picker = el("dx-picker");
  if (check) check.disabled = !extension;
  const save = el("dx-save");
  const survey=el("dx-survey"), reportLink=el("dx-survey-save");
  let surveyURL=null;
  function ticketReport(info) {
    if (!survey || !reportLink) return;
    if (surveyURL) URL.revokeObjectURL(surveyURL);
    surveyURL=null;
    survey.hidden=true;
    reportLink.removeAttribute("href");
    if (info?.schema!=="vanquish-ticket-1") return;
    const file=new Blob([JSON.stringify(info,null,2)],{type:"application/json"});
    reportLink.href=surveyURL=URL.createObjectURL(file);
    const label=info.ticketLabel==="same"?"displayed labels agree":info.ticketLabel==="different"?
      "displayed labels differ":"ticket account unknown";
    const mode=info.entryMode==="standard"?"Confirm and Send visible":
      info.entryMode==="planned"?"PLANNED and Analyze visible":
      info.entryMode==="ambiguous"?"Conflicting order controls":"Mode unknown";
    el("dx-survey-result").textContent="At site check · "+info.ticketState+" ticket · "+info.layout+
      " layout\nOrder Entry · "+mode+"\nOne-click hint · "+info.oneClickHint+"\nAccount · "+label+
      "\nDraft-only behavior unverified. No site edits.";
    survey.hidden=false;
  }
  let sampleURL = null;
  function sample(data) {
    if (!save) return;
    if (sampleURL) URL.revokeObjectURL(sampleURL);
    sampleURL = null;
    save.hidden = true;
    save.removeAttribute("href");
    if (!data) return;
    const file = new Blob([JSON.stringify(data,null,2)],{type:"application/json"});
    sampleURL = URL.createObjectURL(file);
    save.href = sampleURL;
    save.hidden = false;
  }
  let salt=null;
  const read = (tabId,requested,origin,lookup=false,demoRead=false,inspectPlus=false) => {
    const args=[requested,origin];
    if (!lookup && origin===DXTRADE_TARGETS.vanquish && el("pv-copy-state")) {
      if (requested===null) salt=globalThis.crypto?.randomUUID?.()||null;
      if (salt) args.push(salt);
    }
    if (demoRead) { args[2]=salt; args[3]=true; }
    if (demoRead && !lookup && inspectPlus===true) args[4]=true;
    return chrome.scripting.executeScript({
      target:{tabId},func:lookup?readDisplayedOrder:readDxtradeContract,args
    });
  };
  const review=bindPaperReview(read,selectedOrigin);
  const demo=extension && el("dx-demo") ? bindVanquishDemo(read,selectedOrigin,review) : null;
  let targetRevision = 0, observedTab = null, observedWindow = null;
  globalThis.QDStopReview=()=>{review.clear();demo?.reset();};
  function reset() {
    globalThis.QDStudio?.reset();
    demo?.reset();
    review.clear();
    sample();
    ticketReport();
    targetRevision++;
    observedTab = observedWindow = salt = null;
    if (picker) { picker.replaceChildren(); picker.hidden = true; }
    out.textContent = "Website changed. No current observation. Real trading disabled.";
  }
  target.onchange = reset;
  if (extension) {
    chrome.permissions?.onRemoved?.addListener(removal=>{
      if(removal.origins?.some(x=>x===selectedOrigin()+"/*" || x==="<all_urls>")) reset();
    });
    chrome.tabs.onActivated?.addListener(info=>{
      if (observedTab!==null && (observedWindow==null || observedWindow===info.windowId) &&
          info.tabId!==observedTab) reset();
    });
    chrome.windows?.onFocusChanged?.addListener(id=>{
      if (observedWindow!=null && id!==observedWindow) reset();
    });
    chrome.tabs.onDetached?.addListener(id=>{if(id===observedTab) reset();});
    chrome.tabs.onReplaced?.addListener((id,old)=>{if(old===observedTab) reset();});
    chrome.tabs.onUpdated?.addListener((id, changes) => {
      if (id === observedTab && (changes.status === "loading" || changes.url)) reset();
    });
    chrome.tabs.onRemoved?.addListener(id => { if (id === observedTab) reset(); });
  }
  if (picker) picker.onchange = () => {
    el("dx-code").value = picker.value;
    el("dx-code").oninput();
    if (picker.value) return requestScan();
  };
  el("dx-open").onclick = () => {
    const origin = selectedOrigin();
    if (origin) chrome.tabs.create({url: origin + "/"});
  };
  el("dx-code").oninput = () => {
    demo?.deselect();
    if (review.editing?.()) review.clear();
    sample();
    targetRevision++;
    if (picker && picker.value !== el("dx-code").value) picker.value = "";
    dxReference = null;
    el("dx-reference").textContent = "";
    out.textContent = "No current observation. Real trading disabled.";
  };
  if (check) check.onclick = () => inspect(true);
  let pending;
  function requestScan() {
    if (pending) return pending;
    pending = inspect(false).finally(() => {pending = null;});
    return pending;
  }
  el("dx-scan").onclick = requestScan;
  async function inspect(discover) {
    if (discover) {
      reset();
      el("dx-code").value="";
    } else sample();
    const requested = discover ? null : el("dx-code").value.trim().toUpperCase().replace(/\s+/g,"");
    const origin = selectedOrigin();
    const rev = targetRevision;
    if (!origin) {
      out.textContent = formatDxtradeSnapshot({status:"wrong_origin"});
      return;
    }
    const onSelectedSite = (url) => isDxtradeUrl(url) && new URL(url).origin === origin;
    const button = el("dx-scan");
    out.textContent = discover ? "Checking website…" : "Checking visible contract only…";
    if (!discover && !/^(?:(?:SPXW?|SPY|QQQ)\d{6}[CP]\d{8}|\.(?:SPXW?|SPY|QQQ)\d{6}[CP]\d{1,5}(?:\.\d{1,3})?)$/.test(requested)) {
      out.textContent = formatDxtradeSnapshot({status:"invalid_contract"});
      return;
    }
    button.disabled = true;
    if (check) check.disabled = true;
    if (picker) picker.disabled = true;
    try {
      // A check or selection only requests the already declared, selected host.
      const granted = await chrome.permissions.request({origins:[origin+"/*"]}).catch(()=>false);
      if (!granted) {
        out.textContent = formatDxtradeSnapshot({status:"denied"});
        return;
      }
      if (targetRevision !== rev) return;
      let tabs = (await chrome.tabs.query({currentWindow:true,url:origin+"/*"}))
        .filter((t) => onSelectedSite(t.url));
      if (targetRevision !== rev) return;
      if (tabs.length > 1) tabs = tabs.filter(t => t.active);
      if (tabs.length !== 1) {
        out.textContent = "Open exactly one tab for the selected DXtrade website in this window.";
        return;
      }
      if (picker?.value && observedTab !== null && observedTab !== tabs[0].id) {
        reset();
        out.textContent = "Active tab changed. Run Check site again.";
        return;
      }
      observedTab = tabs[0].id;
      observedWindow=tabs[0].windowId;
      const observed = await read(tabs[0].id,requested,origin);
      const current = await chrome.tabs.get(tabs[0].id);
      if (targetRevision !== rev || !onSelectedSite(current.url) || current.url !== tabs[0].url ||
          (tabs[0].active && current.active === false) ||
          (!discover && el("dx-code").value.trim().toUpperCase().replace(/\s+/g,"") !== requested)) {
        out.textContent = "Context changed. Scan again.";
        return;
      }
      const r = observed[0]?.result;
      if (discover && origin===DXTRADE_TARGETS.vanquish && observed.length===1) {
        ticketReport(r?.survey);
        if (r && !["wrong_origin","login_required","denied"].includes(r.status))
          globalThis.QDStudio?.checked(current,observed[0],read,r.status==="checked");
      }
      out.textContent = formatDxtradeSnapshot(r);
      if (origin===DXTRADE_TARGETS.vanquish && r?.status==="checked")
        out.textContent+=" · Prefill blocked · "+nativeBlockers(r,!r.ticket);
      sample(r?.fixture);
      if (discover && r?.status === "checked" && r.codes.length) {
        if (origin===DXTRADE_TARGETS.vanquish) review.pin(current,r.continuity,observed[0].documentId,r.labelCheck);
        picker.replaceChildren(new Option("Choose a visible contract", ""),
          ...r.codes.map(id => new Option(id, id)));
        picker.hidden = false;
        if (origin===DXTRADE_TARGETS.vanquish && observed.length===1)
          demo?.pin(current,observed[0]);
      }
      if (!discover && origin===DXTRADE_TARGETS.vanquish && picker?.value===requested)
        demo?.select(current,observed.length===1?observed[0]:null,requested);
      if (r?.status === "observed" && typeof setTimeout === "function") {
        const snapshot = ++targetRevision;
        setTimeout(() => {
          if (snapshot === targetRevision) out.textContent = "Observation expired. Scan the quote again.";
        }, 30000);
      }
      if (r?.status === "observed" && dxReference?.code === requested &&
          Number.isFinite(dxReference.ask) && Number.isFinite(dxReference.ceiling)) {
        out.textContent += " Displayed ask minus Quant Desk reference: " + (r.ask-dxReference.ask).toFixed(2) +
          "; displayed ask " + (r.ask>dxReference.ceiling ? "above" : "at/below") +
          " reference ceiling. Diagnostic only, no execution authorization.";
      }
    } catch (err) {
      out.textContent = /permission|cannot access/i.test(String(err)) ?
        formatDxtradeSnapshot({status:"denied"}) : "Website inspection unavailable. Nothing submitted.";
    } finally { button.disabled = false; if (check) check.disabled = false; if (picker) picker.disabled = false; }
  };
  if (!extension) out.textContent = "Available in the Chrome Executor extension only.";
}
if (typeof document !== "undefined") bindDxtradePanel();
if (typeof module !== "undefined") module.exports = {readDxtradeContract,isDxtradeUrl,formatDxtradeSnapshot};
