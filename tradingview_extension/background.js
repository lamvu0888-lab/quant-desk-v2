importScripts("common.js","research.js","quota.js","spreads.js","view_settings.js","morning_scheduler.js");
const endpointCache=new Map();
const endpointInflight=new Map();
const {snapshotRefreshMs, cashIndex, validSymbol, printDte, sideOf} = QDesk;
const API = "https://tradytics.com/api/public/v1";
let revision = 0;
let lastDealer = null;
const spxSpotHistory=new Map();
const cache = new Map();
const inflight = new Map();
const pos = value => {
  const n = Number(value);
  return value !== null && value !== "" && Number.isFinite(n) && n > 0 ? n : null;
};
const sym = value => validSymbol(value) ? value : null;

async function fetchQuery(path, params, key) {
  const quotaDay=await TradyticsQuota.reserve();
  const url = new URL(API + path);
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null) url.searchParams.set(k, String(v));
  url.searchParams.set("apiKey", key);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 10000);
  try {
    const response = await fetch(url, {signal: controller.signal, cache: "no-store", redirect: "error", referrerPolicy: "no-referrer"});
    const json = await response.json().catch(()=>null);
    await TradyticsQuota.observe(response,quotaDay,json);
    if (!response.ok) throw new Error(response.status === 403 ? "API key needs options / darkpool scope" : `Tradytics HTTP ${response.status}`);
    if (!json || !Object.hasOwn(json, "data")) throw new Error("Unexpected Tradytics response");
    return {...json, received_at:new Date().toISOString()};
  } finally { clearTimeout(timeout); }
}
function query(path,params,key) {
  const parts=new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",weekday:"short",hour:"2-digit",minute:"2-digit",hourCycle:"h23"}).formatToParts(new Date());
  const local=Object.fromEntries(parts.map(p=>[p.type,p.value]));
  const minute=Number(local.hour)*60+Number(local.minute);
  const active=!["Sat","Sun"].includes(local.weekday)&&minute>=570&&minute<975;

  const cacheKey=JSON.stringify([revision,path,params]);
  const old=endpointCache.get(cacheKey);
  const ttl=path==="/options/flow"?(active?10000:60000):path==="/darkpool/levels"?120000:
    params.symbol==="SPX"&&(params.dte===0||path==="/options/exposure/0dte")?(active?30000:300000):300000;
  if(old&&Date.now()-old.at<ttl)return Promise.resolve(old.data);
  if(endpointInflight.has(cacheKey))return endpointInflight.get(cacheKey);
  const pending=fetchQuery(path,params,key).then(data=>{
    if(endpointCache.size>=40)endpointCache.delete(endpointCache.keys().next().value);
    endpointCache.set(cacheKey,{at:Date.now(),data});
    return data;
  }).catch(error=>{
    if(old)return {...old.data,qd_error:error.message+" · Showing cached data."};
    throw error;
  }).finally(()=>endpointInflight.delete(cacheKey));
  endpointInflight.set(cacheKey,pending);
  return pending;
}
function normalLevels(exposure, dark, symbol, maxStrikes, fast) {
  const levels = [];
  const info = exposure?.data;
  const at = info?.time ?? exposure?.meta?.as_of ?? null;
  if (info?.symbol === symbol && (fast || info?.greek === "gamma")) {
    for (const [key, label] of Object.entries({call_wall:"Call wall",put_wall:"Put wall",flip:"Gamma flip",max_pain:"Max pain"})) {
      const price = pos(info.levels?.[key]);
      if (!price || (fast && key === "max_pain")) continue;
      const net = fast && key !== "flip" ? info.rows.find(r=>r?.strike===price)?.net : null;
      const amount = Number.isFinite(net) ? " "+QDeskResearch.format(net) : "";
      levels.push({label:label+amount, price, kind:"dealer", as_of:at});
    }
    const spot = pos(info.spot);
    const strikes = (Array.isArray(info.rows) ? info.rows : []).filter(r => pos(r.strike) && Number.isFinite(Number(r.net)) &&
      Number(r.net) !== 0 && spot && Math.abs(Number(r.strike)/spot-1) <= 0.03);
    strikes.sort((a,b)=>Math.abs(Number(b.net))-Math.abs(Number(a.net)));
    const compact = new Intl.NumberFormat("en-US",{notation:"compact", maximumFractionDigits:2,signDisplay:"always"});
    for (const [i,r] of strikes.slice(0,maxStrikes).entries()) levels.push({
      label:`#${i+1} GEX ${compact.format(Number(r.net))}`, weight:Math.abs(r.net/strikes[0].net), rank:i+1, price:Number(r.strike),
      kind:Number(r.net)>0?"gex_pos":"gex_neg", strength:Number(r.net), as_of:at
    });
  }
  if (!cashIndex(symbol)) {
    for (const [i,r] of (Array.isArray(dark?.data)?dark.data:[]).entries()) {
      if (i >= 4) break;
      if (r && (!r.symbol || r.symbol === symbol) && pos(r.price) && pos(r.notional_usd)) levels.push({
        label:`Dark pool ${i+1}`,price:Number(r.price),kind:"dark",strength:Number(r.notional_usd),
        as_of:dark?.meta?.as_of ?? null
      });
    }
  }
  return levels;
}
function normalOrders(flow, symbol, minimum, scope, expiry, quotes, shared) {
  const spotFor = QDeskResearch.priceAt(symbol,quotes,Date.now());
  const byId = new Map();
  const rows=Array.isArray(flow?.data)?flow.data:[];
  const times=rows.map(r=>Date.parse(r?.time)).filter(Number.isFinite);
  const boundary=(flow?.next_cursor||flow?.incomplete_sample||shared)&&times.length?Math.min(...times):null;
  for (const row of rows) {
    if(!row)continue;
    const premium = pos(row.premium_usd);
    if (row.symbol !== symbol || !["call","put"].includes(row.type) || !premium || premium < minimum ||
        !row.time || !(QDeskResearch.stamp(row.time) <= QDeskResearch.stamp(flow.received_at))) continue;
    if (expiry && row.expiry !== expiry) continue;
    const days = printDte(row.time, row.expiry);
    if (scope !== null && ((days === null && shared) || (days !== null && (days < 0 || days > scope)))) continue;
    const id = String(row.id ?? [row.time,row.contract,row.type,row.side,row.spot,row.strike,row.size,premium].join("|"));
    byId.set(id, {id, time:row.time, spot:null, ...spotFor(row), premium_usd:premium, type:row.type,
      side:sideOf(row.side), kind:row.kind ?? (row.sweep ? "sweep" : "print"), strike:pos(row.strike),
      expiry:row.expiry ?? null, dte:days, size:pos(row.size), price:pos(row.price), mid:pos(row.mid_price),
      bid:pos(row.bid), ask:pos(row.ask), contract:row.contract ?? null,
      condition:row.condition??null,side_checked:row.side_checked===true,
      incomplete_sample:Date.parse(row.time)===boundary});
  }
  return [...byId.values()].sort((a,b)=>Date.parse(b.time)-Date.parse(a.time));
}
async function readGateway(symbol) {
  if (!["SPX","SPY","QQQ"].includes(symbol)) throw Error("Shared mode covers SPX, SPY and QQQ only.");
  const {gatewayToken} = await chrome.storage.session.get("gatewayToken");
  if (!gatewayToken) throw Error("Enter a session token for the private cache in the extension popup.");
  const url = new URL("http://127.0.0.1:8767/v1/snapshot");
  url.searchParams.set("symbol",symbol);
  let response;
  try {
    response = await fetch(url, {cache:"no-store", redirect:"error", credentials:"omit",
      referrerPolicy:"no-referrer", headers:{Authorization:"Bearer "+gatewayToken},
      signal:AbortSignal.timeout(3500)});
  } catch {
    throw Error("Private cache unavailable. Direct requests are disabled in shared mode.");
  }
  if (!response.ok) throw Error("Private cache returned HTTP "+response.status);
  const result = await response.json().catch(()=>null);
  if (result?.symbol !== symbol) throw Error("Private cache symbol mismatch.");
  return result;
}

async function getSnapshot(force=false, requestedSymbol=null, tabId=null) {
  const currentRevision = revision;
  const global=await chrome.storage.local.get(["apiKey","symbol","feedMode"]);
  const shared=global.feedMode==="shared";
  const symbol=requestedSymbol??global.symbol??"SPY", apiKey=global.apiKey;
  const {dte=0,expiry:configuredExpiry=null,minPremium=100000,maxStrikes=4,groupSpreads=true}=await QDeskViews.get(tabId,symbol);
  const expiry=QDesk.validExpiry(configuredExpiry)?configuredExpiry:null;
  const window=expiry?{expiry}:{dte};
  if (!sym(symbol)) throw new Error("Invalid symbol");
  if (!apiKey && !shared) return {symbol,dte,expiry,minPremium,checkedAt:new Date().toISOString(),levels:[],orders:[],
    sources:{},errors:["Add a Tradytics API key in the extension popup for levels and options flow."]};
  const cacheKey = [currentRevision,global.feedMode,symbol,dte,expiry,minPremium,maxStrikes,groupSpreads].join(":");
  const old = cache.get(cacheKey);
  const requestedAt = Date.now();
  // Leave room for timer jitter while sharing fresh snapshots across chart tabs.
  if (!force && old && requestedAt-old.requestedAt < snapshotRefreshMs-1000) return old.payload;
  if (inflight.has(cacheKey)) return inflight.get(cacheKey);
  const promise = (async () => {
    const futures=QDesk.isES(symbol), source=futures||symbol==="SPXW"?"SPX":symbol;
    const sharedData = shared ? await readGateway(source) : null;
    if (revision !== currentRevision) throw Error("Source changed. Refresh the chart.");
    const sameDay = expiry ? expiry === QDeskResearch.sessionDate(Date.now()) : dte === 0;
    const fast = sameDay && source==="SPX" && (shared || global.feedMode==="fast");
    const messages=[];
    function cached(name) {
      const packet=sharedData[name];
      if (packet?.meta?.symbol && packet.meta.symbol !== source)
        return Promise.reject(Error("Cache scope mismatch."));
      if (name==="flow" && packet?.meta?.incomplete_sample) messages.push("Partial options tape. Older rows and package legs may be missing.");
      return QDeskResearch.valid(packet,Date.now()) ? Promise.resolve(packet) :
        Promise.reject(Error("Missing, stale or undated in private cache."));
    }
    const jobs = [
      shared ? (sameDay ? cached("dealer") : Promise.reject(Error("Choose 0 DTE for cached dealer levels."))) :
        fast ? query("/options/exposure/0dte",{symbol:"SPX",view:"strikes"},apiKey) :
        query("/options/exposure",{symbol:source,greek:"gamma",by:"strike",...window},apiKey),
      futures || cashIndex(symbol) ? Promise.resolve(null) : shared ? cached("darkpool") : query("/darkpool/levels",{symbol,window:5,limit:4},apiKey),
      futures ? Promise.resolve(null) : shared ? cached("flow") : query("/options/flow",{symbol:source,...window,min_premium:25000,limit:1000},apiKey)
    ];
    const [exposure,dark,flow] = await Promise.allSettled(jobs);
    if (revision !== currentRevision) throw Error("Source changed. Refresh the chart.");
    for (const [i,result] of [exposure,dark,flow].entries())
      if (result.status === "rejected") messages.push(`${["Dealer","Dark pool","Flow"][i]}: ${result.reason?.message ?? "unavailable"}`);
    for(const result of [exposure,dark,flow])
      if(result.status==="fulfilled"&&result.value?.qd_error)messages.push(result.value.qd_error);
    const data = (v) => v.status === "fulfilled" ? v.value : null;
    const now=Date.now();
    const dealer = fast ? QDeskResearch.dealer(data(exposure),now,lastDealer) : null;
    if (dealer) lastDealer = dealer;
    if (fast && !dealer) messages.push("SPX 0DTE levels hidden. Model or spot unavailable, delayed or over 75s old.");
    // Retain only cash observations that were available when subsequent prints occurred.
    if (dealer) {
      const packet=data(exposure);
      if (!spxSpotHistory.has(dealer.spotAt)) {
        if (spxSpotHistory.size >= 800) spxSpotHistory.delete(spxSpotHistory.keys().next().value);
        spxSpotHistory.set(dealer.spotAt,{symbol:"SPX",time:packet.data.spot_at,
          received_at:packet.received_at,price:packet.data.spot});
      }
    }
    const quotes = shared && Array.isArray(sharedData.quotes) ? [...sharedData.quotes] : [];
    if (source==="SPX") quotes.push(...spxSpotHistory.values());
    const packet = data(exposure);
    const badEtf = shared && sameDay && source!=="SPX" && packet &&
      (packet.data?.unit!=="usd_per_1pct_move" || packet.data?.symbol!==source ||
       packet.data?.greek!=="gamma" || !(QDeskResearch.stamp(packet.data?.time)<=QDeskResearch.stamp(packet.received_at)) ||
       now-QDeskResearch.stamp(packet.data.time)>420000 || packet.data.date!==QDeskResearch.sessionDate(now));
    if (badEtf) messages.push("ETF dealer levels hidden. Check scope and freshness.");
    const visibleExposure = (fast && !dealer) || badEtf ? null : packet;
    const orders = normalOrders(data(flow),source,25000,expiry?null:dte,expiry,quotes,shared);
    const payload = {
      dealer, shared, fast,
      pressure:shared ? QDeskResearch.pressure(sharedData.timeline,now,source) : null,
      digest:shared ? QDeskResearch.digest(sharedData.insights,now) : null,
      symbol, dte, expiry, minPremium, checkedAt:new Date().toISOString(),
      levels:normalLevels(visibleExposure,data(dark),source,fast?0:maxStrikes,fast),
      orders:QDeskSpreads.group(orders,groupSpreads,minPremium),
      sources:{dealer:data(exposure)?.data?.time ?? null,darkpool:data(dark)?.meta?.as_of ?? null,
        flow:data(flow)?.meta?.as_of ?? null},
      quota:shared?null:await TradyticsQuota.summary(),errors:messages
    };
    if (currentRevision === revision) {
      if (cache.size >= 24) cache.delete(cache.keys().next().value);
      cache.set(cacheKey,{requestedAt,payload});
    }
    return payload;
  })();
  inflight.set(cacheKey,promise);
  try {return await promise;} finally {inflight.delete(cacheKey);}
}
async function getDepth(message) {
  const symbol = message.symbol;
  if (!validSymbol(symbol) || (cashIndex(symbol)&&symbol!=="SPX")) throw new Error("Share depth is available for stocks and ETFs. Select Options flow for a cash index.");
  const url = new URL("http://127.0.0.1:8766/v2/depth");
  url.searchParams.set("symbol",symbol);
  for (const key of ["from","to"]) {
    if (!Number.isSafeInteger(message[key]) || message[key] < 0) throw new Error("Invalid chart window");
    url.searchParams.set(key, String(message[key]));
  }
  let reply;
  try {
    reply = await fetch(url,{cache:"no-store",redirect:"error",credentials:"omit",referrerPolicy:"no-referrer",
      headers:{"X-Quant-Desk":"depth-v2"},signal:AbortSignal.timeout(4500)});
  } catch {
    throw new Error("Schwab recorder offline. Run START_SCHWAB_HEATMAP.cmd on this PC.");
  }
  if (!reply.ok) {
    const body = await reply.json().catch(()=>({}));
    throw new Error(typeof body.message==="string" ? body.message : "Local depth recorder returned HTTP "+reply.status);
  }
  const payload = await reply.json();
  if (payload.version!==2 || payload.provider!=="schwab" || payload.symbol!==symbol || !Array.isArray(payload.segments))
    throw new Error("Unexpected recorder response. Use START_SCHWAB_HEATMAP.cmd from this update.");
  return payload;
}
async function getCVD(message) {
  const symbol=message.symbol;
  if(!QDesk.validSymbol(symbol))throw Error("Choose a supported chart.");
  const params=new URLSearchParams({symbol,scope:message.scope||"full",source:message.source==="chart"?symbol:message.source||"auto"});
  if(message.day)params.set("day",message.day);
  let reply;
  try {
    reply=await fetch("http://127.0.0.1:8766/v2/cvd?"+params,{
      cache:"no-store",redirect:"error",credentials:"omit",referrerPolicy:"no-referrer",
      headers:{"X-Quant-Desk":"depth-v2"},signal:AbortSignal.timeout(4500)});
  }catch{throw Error("CVD recorder offline. Start START_SCHWAB_HEATMAP.cmd from this update.");}
  if(!reply.ok)throw Error("ES CVD endpoint HTTP "+reply.status+". Update and restart the Schwab recorder.");
  const data=await reply.json();
  if(data.version!==2||data.provider!=="schwab"||data.symbol!==symbol||!(["/ES","/MES","/NQ","/MNQ",symbol].includes(data.source))||data.mode!=="estimated"||!Array.isArray(data.points))
    throw Error("Unexpected ES CVD response. Update the Schwab recorder.");
  return data;
}
async function chartPlan(message,sender){
  if(sender.id!==chrome.runtime.id||sender.frameId!==0||!/^https:\/\/(?:www\.)?tradingview\.com\/chart\//.test(sender.url||""))
    throw Error("Open Plan from the Quant Desk chart panel.");
  const checking=message.type==="CHART_PLAN_RESULT";
  const payload=checking?{action:"result",ticket:message.ticket}:{action:"start",question:message.question,image:message.image};
  if(checking?!/^[a-f0-9]{32}$/.test(payload.ticket):typeof payload.image!=="string"||payload.image.length>3000000||typeof payload.question!=="string"||!payload.question.trim()||payload.question.length>1200)
    throw Error("Preview the chart and enter a question first.");
  let reply;
  try{
    reply=await fetch("http://127.0.0.1:8766/v2/chart-reader",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify(payload),credentials:"omit",redirect:"error",cache:"no-store",signal:AbortSignal.timeout(9000)});
  }catch{throw Error("Cannot reach the local recorder. Start the updated START_SCHWAB_HEATMAP.cmd.");}
  const result=await reply.json().catch(()=>({}));
  if(!reply.ok)throw Error(result.message||"Check the recorder's OpenAI key and extension ID.");
  return result;
}
chrome.runtime.onMessage.addListener((message,sender,sendResponse)=>{
  let job;
  if (message?.type === "GET_SNAPSHOT") job = getSnapshot(Boolean(message.force), sym(message.symbol),sender?.tab?.id);
  else if (message?.type === "GET_CHART_SETTINGS") job=QDeskViews.get(sender?.tab?.id,sym(message.symbol),message.chartProfileId);
  else if (message?.type === "SAVE_CHART_SETTINGS") job=QDeskViews.save(sender?.tab?.id,sym(message.symbol),message.patch);
  else if (["CHART_PLAN_START","CHART_PLAN_RESULT"].includes(message?.type)) job=chartPlan(message,sender);
  else if (message?.type === "GET_DEPTH") job = getDepth(message);
  else if (message?.type === "GET_CVD") job = getCVD(message);
  else return;
  job.then(data=>sendResponse({ok:true,data})).catch(error=>sendResponse({ok:false,error:error.message || "Unknown error"}));
  return true;
});
chrome.storage.onChanged.addListener((changes,area)=>{
  if((area==="session" && "gatewayToken" in changes) || (area==="local" && ["apiKey","feedMode","symbol","dte","expiry","minPremium","maxStrikes","dailyCallBudget","groupSpreads"].some(k=>k in changes))){
    if(["apiKey","feedMode","gatewayToken"].some(k=>k in changes)){revision++;endpointCache.clear();lastDealer=null;spxSpotHistory.clear();}
    cache.clear();
  }
});
