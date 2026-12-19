'use strict';
(() => {
  if (window.self !== window.top || location.origin !== 'http://127.0.0.1:8775') return;
  const key=location.hash.slice(1);
  history.replaceState(null,'','/');
  const status=document.querySelector('#status');
  if (!/^[a-f0-9]{64}$/.test(key)) {status.textContent='Reopen from Executor';return;}
  let busy=false,halted=false,dirty=false,timer,baseline;
  const post=async (path,data)=>{
    const res=await fetch(path,{method:'POST',redirect:'error',credentials:'omit',cache:'no-store',
      signal:AbortSignal.timeout(900),headers:{'Authorization':'Bearer '+key,'Content-Type':'application/json'},
      body:JSON.stringify(data)});
    if (!res.ok) throw new Error('Link');
    return await res.json();
  };
  function halt(label){
    if (halted) return;
    halted=true;
    clearTimeout(timer);
    window.terminal.stop();
    status.textContent=label;
    post('/halt',{}).catch(()=>{});
  }
  function schedule(){
    if (busy){dirty=true;return;}
    clearTimeout(timer);timer=setTimeout(tick,0);
  }
  async function tick(){
    if (halted||busy) return;
    busy=true; dirty=false;
    try {
      const s=window.terminal.snapshot();
      // While the operator types, compare the immutable initial Bid and
      // all current non-price fields. Re-read all fields on commit.
      const draft=s.stage==='draft';
      if (!draft) baseline=null;
      else if (baseline==null) baseline=s.ticket?.limit_price;
      const ticket=draft?{...s.ticket,limit_price:baseline}:s.ticket;
      const r=await post('/web',{...s,ticket,strict:document.querySelector('#strict')?.checked===true});
      if (halted) return;
      status.textContent='Local session';
      if (r.stage==='arm'){
        if (!document.hasFocus()||document.hidden) {
          status.textContent='Focus mock terminal';return;
        }
        window.terminal.arm(r.intent,r.lease);
        dirty=true;
      } else if (r.stage==='stopped') halt('Stopped');
      else if (['blocked','reset'].includes(r.stage)&&['draft','ready'].includes(s.stage)) {
        window.terminal.stop();
        status.textContent='Blocked · reset required';
      } else if (r.stage==='blocked') status.textContent='Blocked · reset required';
    } catch {halt('Link lost · stopped');}
    finally {
      busy=false;
      if (!halted) timer=setTimeout(tick,dirty?0:80);
    }
  }
  document.querySelector('#stop').addEventListener('click',()=>halt('Stopped'),true);
  addEventListener("qd-stop",()=>halt("Stopped"));
  addEventListener('qd-stage',schedule);
  addEventListener('pagehide',()=>halt('Closed'));
  tick();
})();
