// Local browser test only. Run this closure on the disposable loopback terminal.
// Keep worker events private. Panel code must use the real port and RPC schemas.
if (window !== window.top || location.origin !== "http://127.0.0.1:8770") return;
const listeners={};
const event=name=>({addListener:f=>{listeners[name]=f;}});
const makeStore=name=>{
  const memory={};
  return {
    async get(keys) {
      const wanted=keys==null?Object.keys(memory):[keys].flat();
      return structuredClone(Object.fromEntries(wanted.filter(k=>Object.hasOwn(memory,k)).map(k=>[k,memory[k]])));
    },
    async set(data) {
      const changes={};
      for(const [k,v] of Object.entries(structuredClone(data))){
        changes[k]={oldValue:memory[k],newValue:v};
        memory[k]=v;
      }
      queueMicrotask(()=>listeners.changed?.(structuredClone(changes),name));
    },
    async remove(keys){for(const k of [keys].flat())delete memory[k];},
    async setAccessLevel(config) {
      if(config.accessLevel!=="TRUSTED_CONTEXTS")throw Error("Untrusted fixture storage");
    }
  };
};
const chrome={
  runtime:{
    id:"lab-test",getURL:p=>"chrome-extension://lab-test/"+p,
    onConnect:event("connect"),onMessage:event("message")
  },
  storage:{session:makeStore("session"),local:makeStore("local"),onChanged:event("changed")},
  sidePanel:{setPanelBehavior(){}},alarms:{create(){},onAlarm:event("alarm")}
};
const panelSender=()=>({id:chrome.runtime.id,url:chrome.runtime.getURL("index.html")+location.hash,frameId:0});
window.chrome=window.chrome||{};
window.chrome.storage={local:chrome.storage.local,onChanged:chrome.storage.onChanged};
window.chrome.runtime={
  connect({name}){
    let receiver,client,closed=false;
    const close=()=>{closed=true;};
    listeners.connect({name,sender:panelSender(),disconnect:close,
      postMessage:v=>queueMicrotask(()=>client(structuredClone(v))),
      onMessage:{addListener:f=>{receiver=f;}},onDisconnect:{addListener(){}}});
    if(closed||!receiver)throw Error("Panel port rejected by worker");
    return {postMessage:m=>queueMicrotask(()=>receiver(structuredClone(m))),
      onMessage:{addListener:f=>{client=f;}},onDisconnect:{addListener(){}}};
  },
  sendMessage:request=>new Promise((resolve,reject)=>{
    const sent=listeners.message(structuredClone(request),panelSender(),r=>resolve(structuredClone(r)));
    if(!sent)reject(Error("Panel message rejected by worker"));
  })
};
