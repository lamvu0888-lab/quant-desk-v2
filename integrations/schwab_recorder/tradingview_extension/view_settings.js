// One session-scoped profile per browser tab, with independent profiles for its tickers.
(() => {
  const defaults={...QDesk.filterDefaults,maxStrikes:4,showCVD:true,showBubbles:true,groupSpreads:true,bubbleOpacity:65,heatOpacity:55,profileView:"off",cvdScale:"include zero",cvdScope:"full",cvdDay:"",cvdSource:"auto",cvdHeight:90,cvdOpacity:90,depthDays:7,panelPosition:null};
  const validators={
    dte:v=>QDesk.scopes.some(([days])=>v===days),
    expiry:v=>v===null||QDesk.validExpiry(v),
    minPremium:v=>Number.isSafeInteger(v)&&v>=25000,
    maxStrikes:v=>Number.isInteger(v)&&v>=0&&v<=8,
    profileView:v=>["off","on"].includes(v),cvdScale:v=>["include zero","fit visible"].includes(v),
    cvdScope:v=>["full","regular","overnight","premarket","1m","3m","5m","15m"].includes(v),
    cvdDay:v=>v===""||/^\d{4}-\d{2}-\d{2}$/.test(v),
    cvdSource:v=>["auto","chart","/ES","/MES","/NQ","/MNQ"].includes(v),
    cvdHeight:v=>Number.isInteger(v)&&v>=50&&v<=240,
    cvdOpacity:v=>Number.isInteger(v)&&v>=20&&v<=100,
    depthDays:v=>[1,7,30,90,365].includes(v),
    showCVD:v=>typeof v==="boolean",showBubbles:v=>typeof v==="boolean",groupSpreads:v=>typeof v==="boolean",
    heatMode:v=>Object.hasOwn(QDesk.modes,v),
    bubbleOpacity:v=>Number.isInteger(v)&&v>=10&&v<=100,
    heatOpacity:v=>Number.isInteger(v)&&v>=10&&v<=100,
    panelPosition:v=>v===null||(Number.isFinite(v?.left)&&Number.isFinite(v?.top))
  };
  let queue=Promise.resolve();
  function exclusive(work){
    const task=queue.then(work);
    queue=task.catch(()=>{});
    return task;
  }
  function clean(raw){
    const result={...defaults};
    for(const [key,valid] of Object.entries(validators))if(valid(raw[key]))result[key]=raw[key];
    return result;
  }
  async function read(tabId,symbol,persistedId){
    if(!QDesk.validSymbol(symbol))throw Error("Invalid chart symbol");
    const legacy=await chrome.storage.local.get(Object.keys(defaults));
    if(!Number.isInteger(tabId))return clean(legacy);
    const key="chart:"+tabId, idKey="chartId:"+tabId;
    const stored=await chrome.storage.session.get([key,idKey]);
    const profiles=stored[key]??{};
    let id=stored[idKey];
    if(!id){
      const candidate=typeof persistedId==="string"&&/^[a-f0-9-]{36}$/.test(persistedId)?persistedId:null;
      const all=candidate?await chrome.storage.session.get(null):{};
      id=candidate&&!Object.entries(all).some(([k,v])=>k.startsWith("chartId:")&&v===candidate)?candidate:crypto.randomUUID();
      await chrome.storage.session.set({[idKey]:id});
    }
    const diskKey="chartProfile:"+id;
    if(!profiles[symbol]){
      const disk=(await chrome.storage.local.get(diskKey))[diskKey];
      profiles[symbol]=disk?.[symbol]?clean(disk[symbol]):{...clean(legacy),panelPosition:null};
      await chrome.storage.session.set({[key]:profiles});
    }
    return {...clean(profiles[symbol]),chartProfileId:id};
  }
  async function get(tabId,symbol,id){return exclusive(()=>read(tabId,symbol,id));}
  async function save(tabId,symbol,patch){
    if(!Number.isInteger(tabId))throw Error("Chart settings require a TradingView tab");
    if(!patch||typeof patch!=="object"||Array.isArray(patch))throw Error("Invalid chart settings");
    for(const [name,value] of Object.entries(patch))if(!validators[name]?.(value))throw Error("Invalid "+name+" setting");
    return exclusive(async()=>{
      const old=await read(tabId,symbol),profile={...clean(old),...patch},diskKey="chartProfile:"+old.chartProfileId;
      const key="chart:"+tabId, stored=await chrome.storage.session.get(key);
      const disk=(await chrome.storage.local.get(diskKey))[diskKey]??{};
      await chrome.storage.local.set({[diskKey]:{...disk,[symbol]:profile}});
      await chrome.storage.session.set({[key]:{...stored[key],[symbol]:profile}});
      return profile;
    });
  }
  chrome.tabs?.onRemoved?.addListener(tabId=>exclusive(()=>chrome.storage.session.remove(["chart:"+tabId,"chartId:"+tabId])));
  globalThis.QDeskViews={get,save};
})();
