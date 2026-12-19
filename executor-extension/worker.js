"use strict";
importScripts("link.js");
importScripts("ledger.js");
const panels = new Set();
const ledger = QDLedger.create(chrome.storage.local);
const pairKeys = ["pair","until","client"];
const panelURL = chrome.runtime.getURL("index.html");
let conn, latest, retry, epoch=0, generation=0, emergency=false;
chrome.sidePanel.setPanelBehavior({openPanelOnActionClick:true});

function trusted(sender) {
  return sender?.id===chrome.runtime.id && [panelURL,panelURL+"#qd-gateway"].includes(sender.url) &&
    (sender.frameId==null || sender.frameId===0);
}
function blocked() {
  return emergency || ledger.isLocked();
}
function show(data) {
  latest=data;
  for (const panel of panels) {
    try {panel.postMessage(data);} catch {panels.delete(panel);}
  }
}
async function message(m) {
  if (!QDLedger.requestOK(m)) return {ok:false,error:"invalid"};
  if (m.op==="lock" && !emergency) {
    // Cut off queued sends and incoming mock acknowledgments synchronously.
    emergency=true;
    generation++;
    clearTimeout(retry);
    conn?.send({op:"stop",account:null});
  }
  const before=generation;
  const result=await ledger.dispatch(m);
  if (m.op==="unlock" && result.ok && before===generation) {
    emergency=false;
    // A gateway halt still requires the ordinary reconciliation procedure.
    // No mode or order is restored by this operation.
    if (!conn) start();
  }
  return blocked() ? {...result,locked:true,fresh:false} : result;
}

async function start() {
  clearTimeout(retry);
  const id=++epoch;
  ledger.disconnect();
  latest=null;
  conn?.close();
  conn=null;
  await ledger.ready;
  if (blocked() || epoch!==id) return;
  const {pair,until,client}=await chrome.storage.session.get(pairKeys);
  if (!pair || !Number.isSafeInteger(until) || Date.now()>=until || !client ||
      !QDLedger.commandOK({op:"connect",key:pair}) || epoch!==id || blocked()) return;
  const ingest=ledger.stream();
  conn=connectMock(pair,
    state=>{if (epoch===id) show(state);},
    code=>{
      if (epoch!==id) return;
      ledger.disconnect();
      conn=null;
      show({offline:true});
      if (code===1008) chrome.storage.session.remove(pairKeys);
      else if (!blocked()) retry=setTimeout(start,1800);
    },
    client,{
      generation:()=>generation,
      allowed:m=>epoch===id && (!blocked() || m.op==="ping" || m.op==="stop"),
      ingest:(state,at)=>{
        if (epoch!==id) throw Error("Session replaced");
        return ingest(state,at);
      }
    });
}
async function fromPanel(m) {
  if (!QDLedger.commandOK(m)) return;
  if (m.op==="stop" && !m.account) {
    return message({v:1,channel:"qd-ledger",op:"lock"});
  }
  if (m.op==="disconnect") {
    ++epoch;
    ledger.disconnect();
    clearTimeout(retry);
    conn?.close();
    conn=null;
    show({offline:true});
    await chrome.storage.session.remove(pairKeys);
    return;
  }
  const before=generation;
  await ledger.ready;
  if (blocked() || generation!==before) return;
  if (m.op==="connect") {
    await chrome.storage.session.set({
      pair:m.key,until:Date.now()+7200000,client:crypto.randomUUID().slice(0,12)
    });
    if (generation===before && !blocked()) await start();
    return;
  }
  if (!latest?.connected) return;
  if (latest.paper && ["ticket","scenario"].includes(m.op)) return;
  if (m.op==="execute") {
    const x=latest.seen.find(s=>s.signal_id===m.id);
    const age=latest.now-x?.created+Math.max(0,Date.now()-latest.wall);
    if (latest.mode!=="Mock Manual" || !latest.source_ok || latest.halt ||
        x?._manual!==true || x._handled || ["WAIT","GET_READY","AVOID"].includes(x.action) ||
        age<0 || age>=x.signal_validity_seconds*1000) return;
  }
  conn?.send(m.op==="execute"?{op:m.op,id:m.id}:m);
}

// Register synchronously at worker evaluation, before any hydration completes.
chrome.runtime.onMessage.addListener((request,sender,reply)=>{
  if (!trusted(sender) || request?.channel!=="qd-ledger") return false;
  message(request).then(reply,()=>reply({ok:false,locked:true,error:"unavailable"}));
  return true;
});
chrome.runtime.onConnect.addListener(port=>{
  if (!trusted(port.sender) || port.name!=="mock-panel") {
    port.disconnect();
    return;
  }
  panels.add(port);
  if (latest) port.postMessage(latest);
  port.onDisconnect.addListener(()=>panels.delete(port));
  port.onMessage.addListener(m=>fromPanel(m).catch(()=>show({offline:true})));
});
chrome.alarms.create("recover",{periodInMinutes:1});
chrome.alarms.onAlarm.addListener(alarm=>{
  if (alarm.name==="recover" && !conn && !blocked()) start();
});
start().catch(()=>show({offline:true}));
