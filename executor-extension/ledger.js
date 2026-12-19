"use strict";

// Worker-owned boundaries. Never persist the signal, its unhashed ID, the quote,
// a page URL, an account, a client identifier or a pairing secret in this log.
const QDLedger = (() => {
  const LOG = "qd-journal-v1", LOCK = "qd-lock-v1";
  const maxRows = 200, maxKeys = 2048;
  const times = ["origin","created","sent","arrival","start","search","match","quote",
    "prepared","verified","confirmed"];
  const outcomes = ["match","mismatch","expired","invalid","duplicate","error","blocked","cancelled"];
  const reasons = ["selector","price","expired","contract","layout","disconnect","account","duplicate","other"];
  const flags = ["failed","recovered"];
  const dataKeys = [...times,...flags,"kind","platform","intent","reason","outcome"];
  const modes = ["Observer","OFF","Mock Manual","Mock Automatic"];
  const symbols = ["SPY","SPX","QQQ"];
  const types = ["LIMIT","MARKET","STOP","STOP_LIMIT"];
  const plans = ["Basic Options","Advanced Options","Rapid Express","Rapid Elite","Paper","Custom static"];
  const sizes = [10000,25000,50000,75000,100000,150000];
  const limits = ["score","contracts","debit","daily","spread","slip","pct","age","ttl","wait",
    "liquidity","adverse","rr","delay","extra","fee"];
  const statuses = ["PREPARED","SUBMITTED","ACKNOWLEDGED","PARTIAL","WORKING","REJECTED",
    "CANCELLED","UNKNOWN","FILLED"];
  const dict = x => x !== null && typeof x === "object" && !Array.isArray(x);
  const keys = (x,allowed) => dict(x) && Object.keys(x).every(k=>allowed.includes(k));
  const arr = (x,n) => Array.isArray(x) && x.length<=n;
  const string = (x,n) => typeof x==="string" && x.length>0 && x.length<=n && !/[\x00-\x1f]/.test(x);
  const ident = id => string(id,220) && /^[\x21-\x7e]+$/.test(id);
  const account = x => typeof x==="string" && /^MOCK-\d{3}$/.test(x);
  const targets = a => arr(a,10) && a.length>0 && a.every(account) && new Set(a).size===a.length;
  const num = n => Number.isFinite(n) && n>=0 && n<=1e12;
  const positive = n => num(n) && n>0;
  const stamp = n => Number.isSafeInteger(n) && n>0 && n<=8640000000000000;
  const natural = n => Number.isSafeInteger(n) && n>=0;
  const settings = p => keys(p,limits) && Object.entries(p).every(([k,v])=>
    (v===null && ["debit","daily"].includes(k)) || (num(v) && v<=300000));
  const occ = /^(SPY|QQQ|SPXW?)(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/;
  const validCode = code => typeof code==="string" && occ.test(code);
  const isHash = x => typeof x==="string" && /^[a-f\d]{64}$/.test(x);
  function contract(item) {
    const m=validCode(item.instrument_id) && occ.exec(item.instrument_id), c=item.contract;
    if (!m || !dict(c)) return false;
    const date="20"+m[2]+"-"+m[3]+"-"+m[4];
    return m[1]===c.root && c.expiration===date && Number.isFinite(Date.parse(date)) &&
      new Date(date).toISOString().slice(0,10)===date && positive(c.strike) && c.strike===+m[6]/1000 &&
      item.underlying===(c.root==="SPXW"?"SPX":c.root) && c.multiplier===100 &&
      c.option_type===(m[5]==="C"?"CALL":"PUT") &&
      c.settlement===(c.root==="SPX"?"AM":c.root==="SPXW"?"PM":"PHYSICAL");
  }
  function signalOK(s,paper) {
    return dict(s) && s.environment==="MOCK" && s.execution_mode==="MOCK" && s.schema_version==="1.0" &&
      !["destination","url","adapter","legs","broker","route"].some(k=>Object.hasOwn(s,k)) &&
      ident(s.signal_id) && (!paper || (s.source==="Paper snapshot" && /^paper-\S+-\d+$/.test(s.signal_id))) &&
      contract(s) && string(s.strategy,220) && natural(s.seq) && s.seq>0 && targets(s.accounts) &&
      stamp(s.created) && stamp(s.market_time) && s.market_time<=s.created &&
      (!Object.hasOwn(s,"_sent") || stamp(s._sent)) && (!Object.hasOwn(s,"_receipt") || stamp(s._receipt)) &&
      positive(s.signal_validity_seconds) && s.signal_validity_seconds<=300 &&
      arr(s.permissions,1) && s.permissions[0]==="MOCK_LONG" && types.includes(s.order_type) &&
      (s.limit==null || positive(s.limit)) && (s.trigger==null || positive(s.trigger)) &&
      Number.isSafeInteger(s.quantity) && s.quantity>0 && s.quantity<=100 &&
      positive(s.reference_bid) && positive(s.reference_ask) && s.reference_ask>=s.reference_bid &&
      (s.action==="ENTER_"+s.contract.option_type || s.action==="SELL_TO_CLOSE" ||
        (!paper && ["FULL_EXIT","GET_READY","WAIT","AVOID"].includes(s.action)));
  }
  function frameOK(s) {
    // Structural checks precede any acknowledgment or display, including the old
    // simulator grids that render raw numeric cells and finite sets of labels.
    if (!dict(s) || !stamp(s.wall) || !stamp(s.now) || !natural(s.seq) || !modes.includes(s.mode) ||
        ![s.connected,s.halt,s.source_ok,s.paper].every(x=>typeof x==="boolean") ||
        !dict(s.book) || Object.keys(s.book).length>3000 || !arr(s.seen,30) ||
        !dict(s.accounts) || !targets(Object.keys(s.accounts)) || !targets(s.targets) ||
        !s.targets.every(k=>Object.hasOwn(s.accounts,k)) || !settings(s.policy) ||
        !arr(s.events,100) || !arr(s.orders,2000) || !arr(s.paused,2000) ||
        !arr(s.plans,20) || !s.plans.every(k=>plans.includes(k)) ||
        !arr(s.sizes,20) || !s.sizes.every(k=>sizes.includes(k))) return false;
    for (const [key,a] of Object.entries(s.accounts)) {
      if (!dict(a) || a.id!==key || !["ACTIVE","UNKNOWN","HALTED","BREACH"].includes(a.status) ||
          !arr(a.types,10) || !a.types.every(t=>types.includes(t)) || !arr(a.symbols,10) ||
          !a.symbols.every(x=>symbols.includes(x)) || !dict(a.positions) ||
          !Object.values(a.positions).every(p=>dict(p) && natural(p.qty) && num(p.entry) && num(p.mark))) return false;
    }
    for (const [key,q] of Object.entries(s.book)) {
      if (!dict(q) || q.instrument_id!==key || !contract(q) || !stamp(q.at) ||
          !num(q.bid) || !num(q.ask) || !["delta","gamma","theta","vega","volume","oi"].every(k=>
            q[k]==null || Number.isFinite(q[k]))) return false;
    }
    if (!s.orders.every(o=>dict(o) && statuses.includes(o.status) && types.includes(o.type) &&
        account(o.account) && natural(o.left) && num(o.limit) && ident(o.id)) ||
        !s.events.every(x=>dict(x) && string(x.event,100) && stamp(x.at) && (x.order==null || ident(x.order)))) return false;
    const seen=new Set();
    let previous=0;
    for (const row of s.seen) {
      if (!signalOK(row,s.paper) || row.seq<=previous || row.seq>s.seq ||
          seen.has(row.signal_id) || !row.accounts.every(k=>Object.hasOwn(s.accounts,k))) return false;
      seen.add(row.signal_id);
      previous=row.seq;
    }
    return true;
  }
  function commandOK(m) {
    if (!dict(m)) return false;
    const only=(...fields)=>keys(m,["op",...fields]);
    switch (m.op) {
      case "connect": return only("key") && typeof m.key==="string" && /^[a-zA-Z0-9+/]{43}=$/.test(m.key);
      case "disconnect": return only();
      case "mode": return only("value") && modes.includes(m.value);
      case "scenario": return only("value") && ["Normal","Thin","Wide","Outage","Surge","Collapse","Chop"].includes(m.value);
      case "ticket": return only("accounts","code","qty","action","type","limit","trigger","position") &&
        targets(m.accounts) && validCode(m.code) && Number.isInteger(m.qty) && m.qty>0 && m.qty<=2 &&
        [null,"WAIT","SELL_TO_CLOSE","FULL_EXIT"].includes(m.action) && types.includes(m.type) &&
        (m.limit==null || positive(m.limit)) && (m.trigger==null || positive(m.trigger)) &&
        (m.position==null || ident(m.position));
      case "stop": case "resume": case "reset": case "reconcile": case "cancel": case "execute":
        if (!only("account","id")) return false;
        if (m.op==="execute") return ident(m.id) && (m.account==null || m.account===m.id);
        if (m.op==="reconcile" || m.op==="cancel") return !m.id && m.account==null;
        return (m.op==="stop" && !m.id && m.account==null) || (account(m.account) && (!m.id || m.id===m.account));
      case "accounts": return only("value") && targets(m.value);
      case "limits": return only("value","account","strategy","symbols","types") && settings(m.value) &&
        !(m.account && m.strategy) && (!m.account || account(m.account)) && (!m.strategy || string(m.strategy,160)) &&
        arr(m.symbols,10) && m.symbols.every(x=>symbols.includes(x)) &&
        arr(m.types,10) && m.types.every(x=>types.includes(x));
      case "pause": return only("strategy") && string(m.strategy,160);
      case "add": return only("plan","size","stage") && plans.includes(m.plan) && sizes.includes(m.size) &&
        ["Evaluation","Performance"].includes(m.stage);
      case "amend": return only("id","limit") && ident(m.id) && (m.limit===null || positive(m.limit));
      default: return false; // Never accept ACK, transport, feed or external commands from a panel.
    }
  }
  function dataOK(data) {
    return keys(data,dataKeys) && times.every(k=>!Object.hasOwn(data,k) || stamp(data[k])) &&
      flags.every(k=>!Object.hasOwn(data,k) || typeof data[k]==="boolean") &&
      (!Object.hasOwn(data,"reason") || reasons.includes(data.reason)) &&
      (!Object.hasOwn(data,"outcome") || outcomes.includes(data.outcome)) &&
      (!Object.hasOwn(data,"kind") || ["demo","paper"].includes(data.kind)) &&
      (!Object.hasOwn(data,"intent") || ["entry","exit"].includes(data.intent)) &&
      (!Object.hasOwn(data,"platform") || (typeof data.platform==="string" &&
        ["VANQUISH","TRADOVATE","LOCAL"].includes(data.platform.toUpperCase())));
  }
  function requestOK(m) {
    if (!dict(m) || m.v!==1 || m.channel!=="qd-ledger") return false;
    if (["read","lock","unlock","clear"].includes(m.op)) return keys(m,["v","channel","op"]);
    return ["reserve","record"].includes(m.op) && keys(m,["v","channel","op","id","data"]) &&
      ident(m.id) && dataOK(m.data??{});
  }
  function rowOK(row) {
    if (!keys(row,[...dataKeys,"key","duplicates","last","backlog","claimed"]) || !isHash(row.key)) return false;
    const data=Object.fromEntries(Object.entries(row).filter(([k])=>dataKeys.includes(k)));
    return dataOK(data) && natural(row.duplicates) && ["demo","paper"].includes(row.kind) &&
      typeof row.claimed==="boolean" && typeof row.backlog==="boolean" &&
      (row.last===undefined || outcomes.includes(row.last));
  }
  async function hash(id) {
    const digest=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(id));
    return Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,"0")).join("");
  }
  function merge(row,data) {
    for (const key of [...times,...flags,"reason","platform","intent"]) {
      if (data[key]!==undefined && row[key]===undefined) row[key]=data[key];
    }
    if (data.outcome) {
      row.outcome??=data.outcome;
      row.last=data.outcome;
    }
  }
  function create(area) {
    let locked=true, failure=false, rows=[], consumed=new Set(), queue=Promise.resolve();
    // Permission to consume a paper event belongs to the current socket only.
    // Evidence survives reconnect. The right to start an old workflow does not.
    let available=new Set();
    const disconnect=()=>{ available=new Set(); };
    const serial=fn=>{
      const job=queue.then(fn);
      queue=job.catch(()=>{failure=locked=true;});
      return job;
    };
    const ready=serial(async()=>{
      await area.setAccessLevel({accessLevel:"TRUSTED_CONTEXTS"});
      const saved=await area.get([LOG,LOCK]);
      const log=saved[LOG]??{v:1,rows:[],keys:[]};
      if (!dict(log) || log.v!==1 || !arr(log.rows,maxRows) || !log.rows.every(rowOK) ||
          !arr(log.keys,maxKeys) || !log.keys.every(isHash)) throw Error("Diagnostics unavailable");
      rows=log.rows;
      consumed=new Set(log.keys);
      locked=saved[LOCK]!==undefined && saved[LOCK]!==false;
    });
    function add(key,kind,backlog=false) {
      const row={key,kind,backlog,claimed:false,duplicates:0};
      rows.unshift(row);
      if (rows.length>maxRows) available.delete(rows.pop().key);
      consumed.add(key);
      if (consumed.size>maxKeys) consumed.delete(consumed.values().next().value);
      return row;
    }
    const save=()=>area.set({[LOG]:{v:1,rows,keys:[...consumed]}});
    const result=(fields={})=>({ok:true,locked,rows:structuredClone(rows),...fields});
    const deny=(error,fields={})=>result({ok:false,fresh:false,error,...fields});
    async function process(m) {
      if (!requestOK(m)) return deny("invalid");
      if (m.op==="lock") {
        locked=true;
        available.clear();
        await area.set({[LOCK]:true});
        return result();
      }
      if (failure) return deny("storage");
      if (m.op==="unlock") {
        await area.set({[LOCK]:false});
        locked=false;
        return result();
      }
      if (m.op==="read") return result();
      if (m.op==="clear") {
        // Remove all details. Keep only the bounded digest ring for replay protection.
        rows=[];
        available.clear();
        await save();
        return result();
      }
      if (locked) return deny("locked");
      const key=await hash(m.id), data=m.data??{};
      const kind=m.id.startsWith("paper-")?"paper":"demo";
      if (data.kind && data.kind!==kind) return deny("invalid",{key});
      if (kind==="paper" && ["origin","created","sent","arrival","intent"].some(k=>Object.hasOwn(data,k)))
        return deny("invalid",{key});
      let row=rows.find(r=>r.key===key);
      if (m.op==="reserve") {
        if (row?.backlog) return deny("backlog",{key});
        if (row?.claimed || (!row && consumed.has(key))) {
          if (row) {
            row.duplicates++;
            await save();
          }
          return deny("duplicate",{key});
        }
        // Only authenticated, newly observed paper signals can claim a workflow.
        if (kind==="paper" && !row) return deny("unobserved",{key});
        if (kind==="paper" && !available.delete(key)) return deny("backlog",{key});
        row??=add(key,kind);
        row.claimed=true;
      } else if (!row?.claimed) return deny("unreserved",{key});
      merge(row,data);
      await save();
      return result({key,fresh:m.op==="reserve"});
    }
    function stream() {
      // A socket's first snapshot is a baseline, even if a past event is still
      // within its TTL. Neither a reconnect nor an idle worker replays history.
      let seq=null;
      disconnect();
      const claims=available;
      return async (s,arrival)=>{
        if (failure || !stamp(arrival) || !frameOK(s)) throw Error("Invalid gateway frame");
        return serial(async()=>{
          const baseline=seq===null || s.seq<seq;
          if (baseline) claims.clear();
          const fresh=s.seen.filter(x=>baseline || x.seq>seq);
          seq=s.seq;
          const accepted=new Set();
          if (!fresh.length || locked || available!==claims) return accepted;
          const hashes=await Promise.all(fresh.map(x=>hash(x.signal_id)));
          let dirty=false;
          for (const [i,x] of fresh.entries()) {
            const key=hashes[i];
            if (consumed.has(key)) continue;
            if (s.paper) {
              const row=add(key,"paper",baseline);
              row.created=x.created;
              row.intent=x.action==="SELL_TO_CLOSE"?"exit":"entry";
              if (stamp(x.origin)) row.origin=x.origin;
              if (stamp(x._sent)) row.sent=x._sent;
              if (!baseline) {
                row.arrival=arrival;
                // A refresh can publish SIGNAL one frame before source_ok.
                // Reserve evidence only. The panel checks current feed health.
                if (s.connected && !s.halt && s.mode!=="OFF") claims.add(key);
              }
              dirty=true;
            }
            if (!baseline && s.connected && !s.halt && !x._receipt && s.mode!=="OFF" &&
                stamp(x._sent) && Math.abs(arrival-x._sent)<3000) accepted.add(x.signal_id);
          }
          if (dirty) await save();
          return accepted;
        });
      };
    }
    return {ready,stream,disconnect,isLocked:()=>locked,
      dispatch:m=>serial(()=>process(m)).catch(()=>deny("storage"))};
  }
  return {create,frameOK,requestOK,commandOK};
})();
if (typeof module!=="undefined") module.exports=QDLedger;
