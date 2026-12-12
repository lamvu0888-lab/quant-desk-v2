// The service worker serializes reservations so tabs share one browser allowance.
(() => {
  let queue=Promise.resolve();
  const today=()=>new Date().toISOString().slice(0,10);
  const midnight=()=>Date.parse(today()+"T00:00:00Z")+86400000;
  const exclusive=job=>{
    const result=queue.then(job);
    queue=result.catch(()=>{});
    return result;
  };
  async function state() {
    const {tradyticsUsage}=await chrome.storage.local.get("tradyticsUsage");
    return tradyticsUsage?.day===today()?tradyticsUsage:{day:today(),calls:0,remaining:null,limit:null,blockedUntil:0};
  }
  async function reserve() {
    return exclusive(async()=>{
      const usage=await state();
      const {dailyCallBudget=8000}=await chrome.storage.local.get("dailyCallBudget");
      const cap=Number.isSafeInteger(dailyCallBudget)?Math.max(100,Math.min(50000,dailyCallBudget)):8000;
      if(usage.blockedUntil>Date.now())throw Error("Tradytics paused until "+new Date(usage.blockedUntil).toLocaleTimeString()+" local time.");
      if(usage.calls>=cap)throw Error("Extension daily request budget reached. Resumes at 00:00 UTC.");
      if(usage.remaining!==null&&usage.remaining<=1000)throw Error("Tradytics account reserve reached (1,000 calls). Resumes at 00:00 UTC.");
      usage.calls++;
      if(usage.remaining!==null)usage.remaining=Math.max(0,usage.remaining-1);
      await chrome.storage.local.set({tradyticsUsage:usage});
      return usage.day;
    });
  }
  async function observe(response,day,payload) {
    return exclusive(async()=>{
      const usage=await state();
      if(day!==usage.day)return;
      const header=name=>{
        const raw=response.headers?.get(name);
        return typeof raw==="string"&&/^\d+$/.test(raw)?Number(raw):null;
      };
      const remaining=header("X-RateLimit-Remaining-Day");
      if(remaining!==null)usage.remaining=usage.remaining===null?remaining:Math.min(usage.remaining,remaining);
      const limit=header("X-RateLimit-Limit-Day");
      if(limit!==null)usage.limit=limit;
      if(payload?.error?.code==="quota_exceeded")usage.remaining=0;
      const exhausted=usage.remaining===0;
      if(response.status===429||exhausted){
        const seconds=header("Retry-After")??(exhausted?Math.ceil((midnight()-Date.now())/1000):60);
        usage.blockedUntil=Math.max(usage.blockedUntil,Date.now()+Math.max(1,seconds)*1000);
      }
      await chrome.storage.local.set({tradyticsUsage:usage});
    });
  }
  async function summary() {
    await queue;
    const usage=await state();
    const {dailyCallBudget=8000}=await chrome.storage.local.get("dailyCallBudget");
    return {...usage,cap:dailyCallBudget};
  }
  globalThis.TradyticsQuota={reserve,observe,summary};
})();
