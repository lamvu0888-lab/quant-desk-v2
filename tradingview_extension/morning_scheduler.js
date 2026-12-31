// The alarm is opt-in. Only open our own marked chart tab. Never capture the user's screen.
(() => {
  if (!chrome.alarms) return;
  const HOST = "com.quantdesk.morning", ALARM = "qd.morning";
  const SOURCES = ["SPREADEX:SPX","AMEX:SPY","NASDAQ:QQQ"];
  const INTERVALS = ["5","10","15","60","120","240","1D"];
  const ticker = source => source.split(":")[1];
  const labels = {"5":"5m","10":"10m","15":"15m","60":"1h","120":"2h","240":"4h","1D":"1D"};
  const et = new Intl.DateTimeFormat("en-US", {timeZone:"America/New_York", weekday:"short",
    year:"numeric",month:"2-digit",day:"2-digit",hourCycle:"h23",hour:"2-digit",minute:"2-digit",second:"2-digit"});
  const OPEN = 9*3600+15*60, END = 9*3600+20*60-15;
  function clock(time=Date.now()) {
    const p = Object.fromEntries(et.formatToParts(new Date(time)).map(f=>[f.type,f.value]));
    const second = 3600*Number(p.hour)+60*Number(p.minute)+Number(p.second);
    const weekday = p.weekday!=="Sat" && p.weekday!=="Sun";
    return {session:p.year+"-"+p.month+"-"+p.day,second,weekday,active:weekday && second>=OPEN && second<END};
  }

  // New York's 09:15 is 13:15 or 14:15 UTC. Resolve the offset on the target
  // date, including weekends when the offset changes. The host checks holidays.
  function nextAlarm(now) {
    if (clock(now).active) return now+60000;
    const midnight = Math.floor(now/86400000)*86400000;
    for (let d=0; d<=4; d++) for (const hour of [13,14]) {
      const goal = midnight + d*86400000 + (hour*60+15)*60000;
      if (goal>now && clock(goal).active) return goal;
    }
    return now+3600000;
  }

  const pause = ms=>new Promise(resolve=>setTimeout(resolve,ms));
  const stop = code=>{throw new Error(code);};
  const enabled = async()=> (await chrome.storage.local.get("morningEnabled")).morningEnabled===true;
  const tips = Object.freeze({
    bridge:"Check the native host installation, extension ID and journal connection.",
    rejected:"The host did not accept the batch. Check its session and journal settings.",
    blocked:"TradingView needs attention. Check the dedicated chart and your data access.",
    navigation:"The dedicated tab changed or closed. Collection stopped to protect your other tabs.",
    not_ready:"The chart did not load. Check your TradingView sign-in and data access.",
    identity:"Confirm that the exact ticker and provider are visible on TradingView.",
    interval:"Add the requested timeframe to TradingView favorites, then test again.",
    hidden:"Leave the dedicated chart visible and your computer awake.",
    layout:"Use a single TradingView chart with visible symbol and timeframe.",
    empty:"Wait for candles to load and check the visible chart area.",
    unchanged:"Two intervals produced the same image. Check the chart and interval favorites.",
    tainted:"Chart layers cannot be exported. Check your chart and its data permissions.",
    too_large:"The image exceeded the size limit. Simplify the chart.",
    deadline:"The capture window closed. No late charts will be submitted.",
    cancelled:"Morning collection turned off.",
    reserved:"The morning capture window takes priority. Test all 21 after 9 a.m. ET.",
    unavailable:"Could not verify the chart. Check the extension and chart setup."
  });
  const reason = e=>Object.hasOwn(tips,e?.message) ? e.message : "unavailable";
  async function timeout(job,ms,code) {
    let timer;
    try {
      return await Promise.race([job,new Promise((_,reject)=>{
        timer=setTimeout(()=>reject(new Error(code)),ms);
      })]);
    } finally { clearTimeout(timer); }
  }

  async function host(message) {
    let reply;
    try { reply=await timeout(chrome.runtime.sendNativeMessage(HOST,message),15000,"bridge"); }
    catch { stop("bridge"); }
    if (reply?.ok!==true || !Array.isArray(reply.received) ||
        reply.received.some(s=>!SOURCES.some(t=>ticker(t)===s))) stop("rejected");
    return reply;
  }

  function chartURL(symbol,interval) {
    const url=new URL("https://www.tradingview.com/chart/");
    url.searchParams.set("symbol",symbol);
    url.searchParams.set("interval",interval);
    url.searchParams.set("qd_morning","1");
    return url.href;
  }
  // Do not take over, close or navigate a tab after an unexpected transition.
  async function inspect(own,loading=false) {
    let tabs;
    try { tabs=await chrome.tabs.query({windowId:own.window}); } catch { stop("navigation"); }
    const tab=tabs[0];
    if (tabs.length!==1 || !tab?.active || tab.id!==own.tab || tab.windowId!==own.window ||
        tab.incognito || tab.pinned || (tab.pendingUrl && tab.pendingUrl!==own.url)) stop("navigation");
    if (loading && (tab.pendingUrl || tab.status==="loading") &&
        (tab.url===own.previous || tab.url===own.url || !tab.url || tab.url==="about:blank")) return false;
    if (tab.url!==own.url || tab.pendingUrl) stop("navigation");
    return tab.status==="complete";
  }
  async function show(own,url) {
    if (own.tab===undefined) {
      const popup=await chrome.windows.create({url,type:"popup",width:1280,height:840,focused:true,incognito:false});
      if (!Number.isInteger(popup?.id)) stop("navigation");
      const tabs=popup.tabs || await chrome.tabs.query({windowId:popup.id});
      if (tabs.length!==1 || !Number.isInteger(tabs[0].id)) stop("navigation");
      Object.assign(own,{window:popup.id,tab:tabs[0].id,url});
    } else {
      if (!await inspect(own)) stop("navigation");
      own.previous=own.url;
      own.url=url;
      await chrome.tabs.update(own.tab,{url});
    }
  }
  async function close(own) {
    if (own.tab===undefined) return;
    try {
      if (await inspect(own)) await chrome.tabs.remove(own.tab);
    } catch { /* Do not touch a tab after navigation or manual closure. */ }
  }

  function guard(run) {
    if (run.preempted) stop("reserved");
    if (run.cancelled) stop("cancelled");
    const call=clock();
    if (run.full && call.active) stop("reserved");
    if (call.session!==run.session || (!run.dry && !call.active)) stop("deadline");
  }
  async function capture(run,symbol,interval) {
    guard(run);
    const since=Date.now();
    await show(run.own,chartURL(symbol,interval));
    let issue="not_ready";
    while (Date.now()-since<24000) {
      await pause(1200);
      guard(run);
      if (!await inspect(run.own,true)) continue;
      const start=Date.now();
      const request={type:"QD_MORNING_CAPTURE",symbol,interval,session:run.session};
      let reply;
      try { reply=await timeout(chrome.tabs.sendMessage(run.own.tab,request,{frameId:0}),4500,"not_ready"); }
      catch { continue; }
      guard(run);
      if (!await inspect(run.own)) stop("navigation");
      if (!reply?.ok) {
        issue=Object.hasOwn(tips,reply?.reason) ? reply.reason : "unavailable";
        if (["not_ready","identity","interval","hidden","layout","empty"].includes(issue)) continue;
        stop(issue);
      }
      const image=reply.image, taken=Date.parse(reply.capturedAt);
      if (!Number.isFinite(taken) || taken<start || taken>Date.now() ||
          typeof image!=="string" || image.length>302000 ||
          !/^data:image\/jpeg;base64,\/9j\/[A-Za-z0-9+/]+=*$/.test(image)) stop("unavailable");
      const b64=image.slice(23);
      if (b64.length%4!==0 || b64.length*3/4-(b64.endsWith("==")?2:b64.endsWith("=")?1:0)>220*1024)
        stop("too_large");
      if (reply.source!==symbol && (symbol===SOURCES[0] || reply.source!=="BATS:"+ticker(symbol))) stop("identity");
      return {source:reply.source,frame:{interval,captured_at:new Date(taken).toISOString(),image}};
    }
    stop(issue);
  }

  // Persist only short, locally generated status messages. Never persist frames.
  let active=null;
  async function report(run,message,done=false) {
    const entry={session:run.session,at:Date.now(),message,done,attempt:run.attempt};
    await chrome.storage.local.set({[run.dry?"morningTest":"morningReport"]:entry});
  }
  async function collect(run) {
    const issues=[];
    const stopRun=["navigation","cancelled","deadline","blocked","bridge","rejected","reserved"];
    const quick=run.dry && !run.full;
    let where="", received=[], verified=0;
    const feeds=[];
    try {
      if (!run.dry) {
        const previous=(await chrome.storage.local.get("morningReport")).morningReport;
        if (previous?.session===run.session) {
          if (previous.done || previous.attempt>=3 || Date.now()-previous.at<55000) return;
          run.attempt=previous.attempt+1;
        }
        await report(run,"Checking the host and exchange session…");
        const response=await host({action:"status"});
        if (response.session!==run.session) stop("rejected");
        if (response.eligible===false) return await report(run,"No eligible exchange session.",true);
        if (response.eligible!==true) stop("rejected");
        received=response.received;
      }
      for (const symbol of quick?[SOURCES[0]]:SOURCES) {
        if (received.includes(ticker(symbol))) continue;
        const frames=[];
        let venue=null;
        try {
          for (const interval of quick?["5"]:INTERVALS) {
            where=symbol+" "+labels[interval];
            await report(run,"Checking "+where+"…");
            try {
              const next=await capture(run,symbol,interval);
              if (venue && venue!==next.source) stop("identity");
              if (frames.some(f=>f.image===next.frame.image)) stop("unchanged");
              venue=next.source;
              frames.push(next.frame);
              verified++;
            } catch (e) {
              if (!run.full || stopRun.includes(reason(e))) throw e;
              issues.push(where+" · "+tips[reason(e)]);
            }
          }
          if (venue) feeds.push(venue);
          if (run.dry) continue;
          where=symbol+" upload";
          if (!await enabled()) stop("cancelled");
          guard(run);
          const reply=await host({action:"submit",session:run.session,symbol:venue,frames});
          if (!reply.received.includes(ticker(symbol))) stop("rejected");
          received=[...new Set([...received,...reply.received])];
        } catch (e) {
          if (run.dry || stopRun.includes(reason(e))) throw e;
          issues.push(where+" · "+tips[reason(e)]);
        } finally { frames.length=0; }
      }
      if (run.dry) {
        const result=quick ? "SPREADEX:SPX 5m chart" : verified+"/21 charts";
        return await report(run,[result+" verified locally. No image was sent.",feeds.join(", "),...issues.slice(0,3)].join(" "),true);
      }
      const count=received.length;
      await report(run,[count+"/3 chart sets acknowledged by the host.",...issues].join(" "),!issues.length);
    } catch (e) {
      const code=reason(e);
      const end=run.dry || ["cancelled","blocked","deadline","navigation"].includes(code);
      await report(run,[where,tips[code]].filter(Boolean).join(" · "),end);
    } finally { await close(run.own); }
  }

  function begin(dry=false,full=false) {
    const today=clock();
    if (!dry && !today.active) return false;
    if (active) {
      if (!dry && active.dry) active.preempted=true;
      return false;
    }
    const run=active={dry,full,session:today.session,attempt:1,own:{}};
    collect(run).catch(()=>{}).finally(()=>{
      active=null;
      if (run.preempted) refresh();
    });
    return true;
  }
  async function schedule() {
    if (!await enabled()) {
      if (active && !active.dry) active.cancelled=true;
      await chrome.alarms.clear(ALARM);
      return;
    }
    await chrome.alarms.create(ALARM,{when:nextAlarm(Date.now())});
    begin();
  }
  const refresh=()=>{schedule().catch(()=>{});};
  chrome.runtime.onStartup.addListener(refresh);
  chrome.runtime.onInstalled.addListener(refresh);
  chrome.alarms.onAlarm.addListener(a=>{if (a.name===ALARM) refresh();});
  chrome.storage.onChanged.addListener((changes,area)=>{
    if (area==="local" && changes.morningEnabled) refresh();
  });
  chrome.runtime.onMessage.addListener((msg,sender,respond)=>{
    if (sender?.id!==chrome.runtime.id || sender.url!==chrome.runtime.getURL("popup.html")) return;
    if (msg?.type==="QD_MORNING_TEST" || msg?.type==="QD_MORNING_TEST_ALL") {
      const full=msg.type==="QD_MORNING_TEST_ALL";
      if (full && clock().active) respond({ok:false,message:tips.reserved});
      else respond({ok:begin(true,full)});
    } else if (msg?.type==="QD_MORNING_PAIR") {
      host({action:"status"}).then(()=>respond({ok:true}),e=>respond({ok:false,message:tips[reason(e)]}));
      return true;
    }
  });
})();
