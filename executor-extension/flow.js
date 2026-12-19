"use strict";

// Shared signal and workflow domain. Only the panel supplies a capability to
// observe a site. The domain has no Chrome, storage, transport or broker API.
(() => {
  const issued = new WeakSet();
  const simulations = new WeakMap();
  const sites = new Set(["vanquish", "local", "tradovate"]);
  const roots = new Set(["SPX", "SPXW", "SPY", "QQQ"]);
  const equities = new Set(["AAPL","AMD","AMZN","GOOG","GOOGL","META","MSFT","NVDA","TSLA","IWM","DIA"]);
  const zone = new Intl.DateTimeFormat("sv-SE", {timeZone:"America/New_York"});
  const entry = "BUY TO OPEN", exit = "SELL TO CLOSE";
  const fields = Object.freeze(["symbol","expiration","strike","option_type","order_side","quantity",
    "order_type","limit_price","time_in_force","chain","quote"]);
  const actions = Object.freeze(["locate","verify","navigate","enter","clear","select","scroll",
    "read","wait","state","compare","branch","stop","manual"]);
  const write = new Set(["navigate","enter","select","clear","scroll"]);
  const integer = Number.isSafeInteger;
  const record = x => x !== null && typeof x === "object" && !Array.isArray(x);
  const positive = x => Number.isFinite(x) && x > 0 && x <= 1e7;
  const units = (x,scale) => positive(x) && Math.round(x*scale)/scale === x;
  const has = (obj, keys) => keys.some(k=>Object.hasOwn(obj,k));
  const fail = (error, code="INVALID") => ({ok:false,error,code});
  const date = x => typeof x==="string" && /^20\d\d-\d\d-\d\d$/.test(x) &&
    Number.isFinite(Date.parse(x)) && new Date(x).toISOString().slice(0,10)===x;
  const clock = now => typeof now==="function" ? now : now===undefined ? Date.now : ()=>now;
  const ticketFields = s => fields.slice(0,9).filter(f=>s[f]!=null);

  function validate(raw, options={}) {
    if (!record(raw) || !record(options)) return fail("Missing signal or context.");
    const {demo,platform,state} = options;
    const now = clock(options.now)();
    if (!integer(now) || now<=0 || now>8640000000000000 || typeof demo!=="boolean" || !sites.has(platform))
      return fail("Unverified clock, source or platform.");
    if (has(raw,["destination","url","broker","adapter","legs","route","submit","script","account",
      "account_id","credentials","token","password","workflow"]) || raw.trigger!=null)
      return fail("Routing and conditional instructions are unsupported.");
    const created=raw.created;
    if (!integer(created) || created<1 || created>now) return fail("Missing or future signal timestamp.");
    const id = demo ? raw.id : raw.signal_id;
    if (typeof id!=="string" || !(demo ? /^demo-[A-Za-z0-9_.:-]{1,90}$/ :
        /^paper-[A-Za-z0-9_+.:-]{1,160}-\d{1,8}$/).test(id))
      return fail("Missing or malformed signal ID.");
    if (options.seen?.has?.(id) || (!demo && Array.isArray(state?.seen) &&
        state.seen.filter(item=>item?.signal_id===id).length>1))
      return fail("Duplicate signal ID.","DUPLICATE");
    const strategy = raw.strategy ?? (demo ? "Demo" : "Paper snapshot");
    if (typeof strategy!=="string" || !strategy.trim() || strategy.length>100 || /[<>\u0000-\u001f\u007f]/.test(strategy))
      return fail("Invalid strategy.");
    if (!integer(raw.quantity) || raw.quantity<1 || raw.quantity>2) return fail("Quantity must be 1 or 2.");
    const {quantity, order_type} = raw;
    let expires, kind, symbol, expiration, strike, option_type, order_side, limit_price;
    if (demo) {
      if (raw.demo!==true || has(raw,["environment","execution_mode","permissions","accounts","signal_id",
        "instrument_id","underlying","contract","action","limit","market_time"]))
        return fail("Expected an isolated demo signal.");
      ({expires,kind,symbol,expiration,strike,option_type,order_side,limit_price}=raw);
      if (!integer(expires) || expires-created>300000 || expires<=now)
        return fail("Expired or invalid demo time window.","EXPIRED");
      if (order_type!=="LIMIT") return fail("Demos require a limit.");
    } else {
      if ((raw.demo!==undefined && raw.demo!==false) || has(raw,["id","kind","code","symbol","order_side","strike","option_type",
        "limit_price","expiration"]) || raw.schema_version!=="1.0" || raw.source!=="Paper snapshot" ||
          raw.environment!=="MOCK" || raw.execution_mode!=="MOCK" ||
          !integer(raw.seq) || raw.seq<1 || !Array.isArray(raw.accounts) || raw.accounts.length!==1 ||
          typeof raw.accounts[0]!=="string" || !/^MOCK-\d{1,12}$/.test(raw.accounts[0]) ||
          !Array.isArray(raw.permissions) || raw.permissions.length!==1 || raw.permissions[0]!=="MOCK_LONG")
        return fail("Expected a single-target Paper Mirror signal.");
      if (!integer(raw.market_time) || raw.market_time>created || !positive(raw.signal_validity_seconds))
        return fail("Invalid paper reference time.");
      const ttl=state?.policy?.ttl??5000, age=state?.policy?.age??2500;
      if (!positive(ttl) || !positive(age)) return fail("Invalid paper timing policy.");
      expires=Math.floor(Math.min(created+Math.min(5000,ttl,raw.signal_validity_seconds*1000),
        raw.market_time+Math.min(2500,age)));
      if (raw.expires!==undefined) {
        if (!integer(raw.expires)) return fail("Invalid explicit deadline.");
        expires=Math.min(expires,raw.expires);
      }
      if (now>=expires) return fail("Expired signal or stale paper quote.","EXPIRED");
      const c=raw.contract;
      if (!record(c) || !roots.has(c.root) || c.multiplier!==100 ||
          c.settlement!==(c.root==="SPX"?"AM":c.root==="SPXW"?"PM":"PHYSICAL") ||
          raw.underlying!==(c.root==="SPXW"?"SPX":c.root)) return fail("Contract terms disagree.");
      kind="option";
      ({root:symbol,expiration,strike,option_type}=c);
      order_side=raw.action==="SELL_TO_CLOSE" ? exit : entry;
      if (order_side===entry && raw.action!=="ENTER_"+option_type) return fail("Option right and intent differ.");
      if (!positive(raw.reference_bid) || !positive(raw.reference_ask) || raw.reference_bid>raw.reference_ask)
        return fail("Missing or crossed paper quote.");
      if (order_type==="MARKET" && order_side===exit) {
        // The mirror carries the reference ask in a market exit's legacy limit field.
        if (raw.limit!=null && raw.limit!==raw.reference_ask) return fail("Conflicting market exit price.");
        limit_price=null;
      } else {
        if (order_type!=="LIMIT" || (order_side===entry &&
            (!positive(raw.maximum_entry_price) || raw.limit>raw.maximum_entry_price)))
          return fail("Order type or limit outside signal ceiling.");
        limit_price=raw.limit;
      }
      if (state!==undefined) {
        const q=state?.book?.[raw.instrument_id];
        if (!state || state.connected!==true || state.source_ok!==true || state.halt || state.paper!==true ||
            state.mode!=="Observer" || (state.targets &&
              (state.targets.length!==1 || state.targets[0]!==raw.accounts[0])) ||
            (state.accounts && state.accounts[raw.accounts[0]]?.status!=="ACTIVE"))
          return fail("Paper Mirror unavailable or target changed.");
        if (q?.eligible!==true || q.instrument_id!==raw.instrument_id || q.underlying!==raw.underlying ||
          !["root","expiration","strike","option_type","settlement","multiplier"].every(k=>q.contract?.[k]===c[k]))
          return fail("Paper book unavailable or contract mismatch.","MISMATCH");
      }
    }
    if (!date(expiration)) return fail("Invalid delivery date.");
    const today=zone.format(now);
    const historical=expiration<today || (symbol==="SPX" && expiration===today);
    if (historical && !demo) return fail("Expired contract.","EXPIRED");
    const time_in_force=raw.time_in_force??"DAY";
    if (time_in_force!=="DAY") return fail("Only DAY is supported.");
    const ymd=expiration.replaceAll("-","");
    let code;
    if (kind==="option") {
      if (platform==="tradovate" || !(roots.has(symbol) || (platform==="local" && equities.has(symbol))))
        return fail("Unsupported option root or platform.");
      if (!units(strike,1000) || strike>=100000 || !["CALL","PUT"].includes(option_type) ||
          ![entry,exit].includes(order_side)) return fail("Invalid strike, right or side.");
      if (order_type==="LIMIT" && !units(limit_price,100)) return fail("Invalid option limit.");
      code=symbol+ymd.slice(2)+option_type[0]+String(Math.round(strike*1000)).padStart(8,"0");
    } else if (kind==="future") {
      if (!demo || platform!=="local" || !["MES","MNQ"].includes(symbol) ||
          !["LONG","SHORT"].includes(order_side) || strike!=null || option_type!=null || !units(limit_price,4))
        return fail("Expected a local MES or MNQ contract with a quarter-point limit.");
      code=symbol+ymd;
      strike=option_type=null;
    } else return fail("Unsupported instrument.");
    if ((!demo && raw.instrument_id!==code) || (demo && raw.code!==undefined && raw.code!==code))
      return fail("Contract identifier mismatch.","MISMATCH");
    const intent=order_side===exit?"EXIT":"ENTRY";
    const direction=kind==="future" ? order_side : option_type==="CALL"?"LONG":"SHORT";
    if ((raw.intent!==undefined && raw.intent!==intent) || (raw.direction!==undefined && raw.direction!==direction))
      return fail("Conflicting direction or intent.");
    const stop=raw.stop??raw.structural_invalidation??null;
    if ((stop!==null && !positive(stop)) ||
        (raw.structural_invalidation!=null && raw.structural_invalidation!==stop)) return fail("Invalid structural level.");
    const signal=Object.freeze({id,strategy,created,expires,demo,platform,kind,code,symbol,expiration,
      strike,option_type,order_side,quantity,order_type,limit_price,time_in_force,intent,direction,stop,historical});
    issued.add(signal);
    return {ok:true,signal};
  }

  function verdict(code) {
    const descriptions={
      INVALID:"Invalid workflow or signal.", UNSUPPORTED:"Action unsupported by this adapter.",
      MISMATCH:"Exact readback differs.", QUOTE:"Quote missing, crossed or stale.",
      MISSING:"Required control missing.", AMBIGUOUS:"Multiple controls match.",
      DENIED:"Access unavailable.", CANCELLED:"Workflow cancelled.", EXPIRED:"Signal expired.",
      TIMEOUT:"Step timed out.", MANUAL:"Manual verification required.", STOP:"Workflow stopped.",
      CONTEXT:"Platform or tab changed.", UNSAFE:"Action could affect a ticket or account.",
      ADAPTER:"Adapter could not verify this step."
    };
    if (!Object.hasOwn(descriptions,code)) code="ADAPTER";
    return fail(descriptions[code],code);
  }

  // Only the declared signal field may supply data. Saved workflows carry
  // variable names and conditions, never executable expressions or order text.
  function compile(steps,s) {
    if (!Array.isArray(steps) || steps.length<1 || steps.length>64) return null;
    const program=[];
    for (const step of steps) {
      if (!record(step) || !actions.includes(step.action)) return null;
      const {action,element}=step;
      const field=step.field ?? (["stop","manual"].includes(action)?"chain":null);
      if (!fields.includes(field) || (s[field]==null && !["chain","quote"].includes(field))) return null;
      if ((field==="quote" && (write.has(action) || action==="branch")) ||
          (field==="chain" && ["enter","clear","select"].includes(action)))
        return null;
      // No site ticket writer is registered in this build. Enforce this at
      // compile time as well as at the injected adapter's trust boundary.
      if (write.has(action) && s.platform!=="local" && (element?.scope==="ticket" ||
          !["symbol","chain","expiration","strike","option_type"].includes(field))) return null;
      if (element!=null && (!record(element) || element.field!==field ||
          JSON.stringify(element).length>4096)) return null;
      const timeout=step.timeout??2000, retries=step.retries??0;
      if (!integer(timeout) || timeout<1 || timeout>10000 || !integer(retries) ||
          retries<0 || retries>2 || (write.has(action) && retries)) return null;
      if (action==="branch" && ![step.ifTrue,step.ifFalse].every(x=>
          integer(x) && x>program.length && x<steps.length)) return null;
      const expected=action==="clear"?"":field==="quote"?s.code:field==="chain"?s.symbol:s[field];
      if (step.expected!==undefined && ![expected,"$"+field,"{{"+field+"}}"].includes(step.expected)) return null;
      const safe=Object.freeze({action,field,timeout,retries,
        ...(element!=null?{element:structuredClone(element)}:{}),
        ...(action==="branch"?{ifTrue:step.ifTrue,ifFalse:step.ifFalse}:{})});
      program.push({safe,expected});
    }
    return program;
  }

  function quote(value,s,now) {
    if (!record(value) || value.code!==s.code) return verdict("MISMATCH");
    const {bid,ask,capturedAt}=value;
    if (!positive(bid) || !positive(ask) || ask<bid || (capturedAt!==undefined &&
        (!integer(capturedAt) || capturedAt>now || now-capturedAt>2500))) return verdict("QUOTE");
    const buy=[entry,"LONG"].includes(s.order_side);
    return {ok:true,value:{code:s.code,bid,ask,capturedAt:capturedAt??null,
      quoteTimeVerified:false, outsideLimit:s.limit_price===null?null:
        buy?ask>s.limit_price:bid<s.limit_price}};
  }
  function verify(step,expected,r,s,now) {
    if (!record(r) || r.ok!==true) return verdict(typeof r?.code==="string"?r.code:"ADAPTER");
    const recovered=r.recovered===true;
    if (recovered && (step.element?.scope==="ticket" || !["symbol","chain","expiration"].includes(step.field) ||
        !Number.isFinite(r.confidence) || r.confidence<0.9 || r.confidence>1))
      return verdict("MANUAL");
    if (["locate","wait","scroll"].includes(step.action) && r.value===true) return {ok:true,value:true,recovered};
    if (step.field==="quote") return quote(r.value,s,now);
    // Only compare a number with its exact plain decimal display. Reject
    // parseFloat-style prefixes, implicit empty conversion and exponent syntax.
    const equal=expected===r.value || (typeof expected==="number" && typeof r.value==="string" &&
      /^\d{1,8}(?:\.\d{1,4})?$/.test(r.value) && Number(r.value)===expected);
    if (step.action==="branch") {
      if (!["string","number","boolean"].includes(typeof r.value)) return verdict("MISSING");
      return {ok:true,value:equal,branch:equal,recovered};
    }
    return equal ? {ok:true,value:expected,recovered} : verdict("MISMATCH");
  }

  async function attempt(step,expected,s,options,now,deadline) {
    const parent=options.signal, child=new AbortController();
    let timer, abort;
    const cancelled=new Promise(resolve=>{
      abort=()=>{resolve(verdict("CANCELLED"));child.abort();};
      parent?.addEventListener("abort",abort,{once:true});
      timer=setTimeout(()=>{
        resolve(verdict(now()>=s.expires?"EXPIRED":"TIMEOUT"));
        child.abort();
      },Math.max(0,Math.min(deadline-performance.now(),s.expires-now())));
    });
    try {
      if (parent?.aborted) return verdict("CANCELLED");
      const outcome=await Promise.race([cancelled,
        Promise.resolve(options.perform(step,expected,child.signal)).then(r=>verify(step,expected,r,s,now()))]);
      if (parent?.aborted) return verdict("CANCELLED");
      const at=now();
      if (!integer(at) || at<s.created || at>=s.expires) return verdict("EXPIRED");
      if (performance.now()>=deadline) return verdict("TIMEOUT");
      return outcome;
    } catch {return verdict(parent?.aborted?"CANCELLED":"ADAPTER");}
    finally {clearTimeout(timer);parent?.removeEventListener("abort",abort);}
  }

  async function run(steps,s,options={}) {
    const results=[];
    if (!issued.has(s) || !record(options) || typeof options.perform!=="function")
      return {...verdict("INVALID"),results};
    const simulation=simulations.get(options.perform);
    if (simulation && simulation.signal!==s) return {...verdict("MISMATCH"),results};
    if (simulation) simulation.completed=null;
    let program;
    try {program=compile(steps,s);} catch {program=null;}
    if (!program) return {...verdict("INVALID"),results};
    const now=clock(options.now), end=performance.now()+30000;
    for (let index=0;index<program.length;) {
      const {safe:step,expected}=program[index];
      const startedAt=now(), start=performance.now(), deadline=Math.min(end,start+step.timeout);
      let outcome, attempts=0;
      do {
        const at=now();
        if (options.signal?.aborted) outcome=verdict("CANCELLED");
        else if (!integer(at) || at<s.created || at>=s.expires) outcome=verdict("EXPIRED");
        else if (performance.now()>=deadline) outcome=verdict("TIMEOUT");
        else if (step.action==="manual" || step.action==="stop") outcome=verdict(step.action.toUpperCase());
        else {
          attempts++;
          outcome=await attempt(step,expected,s,options,now,deadline);
          if (outcome.code==="MISSING" && attempts<=step.retries) continue;
        }
        break;
      } while (attempts<=step.retries);
      const result=Object.freeze({index,action:step.action,field:step.field,attempts,startedAt,
        endedAt:now(),durationMs:Math.round((performance.now()-start)*100)/100,...outcome});
      results.push(result);
      try {options.onStep?.(result);} catch {return {...verdict("CANCELLED"),results};}
      if (!result.ok) return {ok:false,error:result.error,code:result.code,results};
      index=step.action==="branch" ? (result.branch?step.ifTrue:step.ifFalse) : index+1;
    }
    if (options.signal?.aborted) return {...verdict("CANCELLED"),results};
    if (simulation) simulation.completed={abort:options.signal};
    return {ok:true,results};
  }

  function plan(s) {
    if (!issued.has(s)) return [];
    const steps=[{action:"enter",field:"symbol"},{action:"navigate",field:"chain"},
      {action:"select",field:"expiration"}];
    if (s.kind==="option") steps.push({action:"select",field:"strike"},{action:"select",field:"option_type"});
    steps.push({action:"read",field:"quote"});
    for (const field of ticketFields(s)) {
      if (["symbol","expiration","strike","option_type"].includes(field)) continue;
      steps.push({action:["quantity","limit_price"].includes(field)?"enter":"select",field});
    }
    for (const field of ticketFields(s)) steps.push({action:"verify",field});
    return steps;
  }

  // Disposable, in-memory rehearsal. No order-capable adapter is reachable.
  function local(s, options={}) {
    if (!issued.has(s) || !s.demo || s.platform!=="local") throw Error("Local demo signal required.");
    const now=clock(options.now);
    const tick=s.kind==="option"?0.01:0.25, buy=[entry,"LONG"].includes(s.order_side);
    const limit=s.limit_price, round=p=>Math.round(p*100)/100;
    const ticket={code:s.code}, checks=new Set(), events=[];
    const runState={signal:s,completed:null};
    const book={code:s.code,bid:buy?Math.max(tick,round(limit-tick)):limit,
      ask:buy?limit:round(limit+tick)};
    let chain=null,observed=false,finished=false,position=s.order_side===exit?s.quantity:0;
    const valid=()=>!finished && now()>=s.created && now()<s.expires;
    const verified=()=>!!runState.completed && !runState.completed.abort?.aborted && observed &&
      ticketFields(s).every(k=>checks.has(k) && ticket[k]===s[k]);
    const snapshot=()=>({position,quote:{...book},ticket:{...ticket},verified:verified(),events:events.slice()});
    function perform(step,expected,signal) {
      if (!valid() || signal?.aborted) return verdict("CANCELLED");
      const {action,field}=step;
      const isChain=field==="chain", isQuote=field==="quote";
      if (write.has(action) && action!=="scroll") {
        if (isQuote || (isChain && action!=="navigate") ||
          expected!==(action==="clear"?"":isChain?s.symbol:s[field])) return verdict("UNSAFE");
        if (isChain && ticket.symbol!==s.symbol) return verdict("MISSING");
        if (field==="expiration" && chain!==s.symbol) return verdict("MISSING");
        if (["option_type","strike"].includes(field) && ticket.expiration!==s.expiration) return verdict("MISSING");
        const contractField=isChain || ["symbol","expiration","option_type","strike"].includes(field);
        if (!contractField && !observed) return verdict("MISSING");
        if (contractField) observed=false;
        checks.clear();
        if (isChain) chain=expected;
        else ticket[field]=expected;
      }
      if (["scroll","wait","locate"].includes(action)) return {ok:true,value:true};
      if (isQuote) {
        if (chain!==s.symbol || ticket.expiration!==s.expiration ||
            (s.kind==="option" && (ticket.strike!==s.strike || ticket.option_type!==s.option_type)))
          return verdict("MISMATCH");
        observed=true;
        return {ok:true,value:{...book,capturedAt:now()}};
      }
      const value=isChain?chain:ticket[field];
      if (action==="verify" && value===s[field]) checks.add(field);
      return {ok:true,value};
    }
    function complete() {
      if (!valid() || !verified()) return verdict("UNSAFE");
      finished=true;
      position+=buy?s.quantity:-s.quantity;
      events.push("DEMO ACCEPTED","DEMO FILLED");
      return {ok:true,...snapshot()};
    }
    simulations.set(perform,runState);
    return Object.freeze({perform,snapshot,complete});
  }

  const api=Object.freeze({validate,run,plan,local,fields,actions});
  globalThis.QDFlow=api;
  if (typeof module!=="undefined" && module.exports) module.exports=api;
})();
