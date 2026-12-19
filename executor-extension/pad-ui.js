"use strict";
// Panel rendering only. All native interaction, lockout and validation live in pad.js.
(() => {
  const api=globalThis.PAD;
  if(location.protocol!=="chrome-extension:" || !api) return;
  const by=id=>document.getElementById(id);
  const ui=id=>by("pad-"+id);
  ui("css").disabled=false;
  const field=name=>ui(name).value;
  const validNumber=n=>Number.isFinite(n) && n>=0;
  const print=n=>validNumber(n)?n.toLocaleString("en-US",{maximumFractionDigits:2}):"—";
  const price=n=>validNumber(n)?"$"+n.toFixed(2):"—";
  const describe=(code,n)=>code?code+" · "+price(n):"—";
  const title=s=>String(s||"").replaceAll("_"," ").toLowerCase().replace(/^./,c=>c.toUpperCase());
  const set=(field,value,tone="")=>{
    const node=ui(field);
    if(node.textContent!==value)node.textContent=value;
    if(node.dataset.tone!==tone)node.dataset.tone=tone;
  };
  const make=(tag,cls,label)=>{
    const node=document.createElement(tag);
    if(cls)node.className=cls;
    if(label!==undefined)node.textContent=label;
    return node;
  };
  const bind=(name,callback)=>ui(name).addEventListener("click",e=>{
    if(e.isTrusted && !ui(name).disabled)callback();
  });
  const environmentOK=()=>by("qd-mode").value==="observer" &&
    by("pv-follow").getAttribute("aria-pressed")!=="true" &&
    by("dx-auto").textContent!=="Stop automatic checks";
  let state={}, chartsKey="", pending=false;
  function chooseLab(on,focus) {
    if(on && !environmentOK()){
      set("switch","Stop checks and choose Observer to return");
      return;
    }
    document.body.classList.toggle("pad-active",on);
    ui("classic").hidden=on;
    ui("lab").hidden=!on;
    set("switch",on?"Executor tools":"Hybrid lab");
    ui("switch").hidden=false;
    if(focus) {
      if(on)ui("heading").focus({preventScroll:true});
      else by("qd-mode").focus({preventScroll:true});
      window.scrollTo(0,0);
    }
  }
  bind("switch",()=>chooseLab(ui("lab").hidden,true));
  by("qd-mode").addEventListener("change",()=>{if(ui("lab").hidden)set("switch","Hybrid lab");});
  function chart(data,scale) {
    const box=make("div","pad-plot");
    box.dataset.mode=data.mode;
    const head=make("div","pad-head");
    head.append(make("strong","",data.name),make("span","",data.n?data.n+" · Avg "+print(data.mean)+" ms":"No samples"));
    box.append(head);
    if(!data.n)return box;
    const plot=make("div","pad-scale");
    plot.setAttribute("aria-hidden","true");
    const values=make("div","pad-values");
    let previous=0;
    for(const p of [50,95,99]){
      const mark=make("i");
      mark.style.width=((data[p]-previous)*100/scale)+"%";
      previous=data[p];
      plot.append(mark);
      const label=make("span","","P"+p+" ");
      label.append(make("b","",print(data[p])));
      values.append(label);
    }
    box.append(plot,values);
    return box;
  }
  function diagnostics(rows) {
    const key=JSON.stringify(rows.map(r=>[r.mode,r.id,r.ok,r.reason,r.ms,!!r.imported]));
    if(chartsKey===key)return;
    chartsKey=key;
    const local=rows.filter(r=>!r.imported);
    const valid=local.filter(r=>r.ok===true);
    const data=["A · Executor","B · Direct PAD","C · Hybrid"].flatMap(name=>{
      const mode=name[0];
      const trials=rows.filter(r=>r.mode===mode);
      const groups=trials.length?[false,true].filter(flag=>trials.some(r=>!!r.imported===flag)):[false];
      return groups.map(imported=>{
        const times=trials.filter(r=>r.ok && !!r.imported===imported && validNumber(r.ms))
          .map(r=>r.ms).sort((a,b)=>a-b);
        const n=times.length, summary={mode,name:name+(imported?" · Imported":""),n,
          mean:n?times.reduce((a,b)=>a+b,0)/n:null};
        for(const q of [50,95,99])summary[q]=n?times[Math.ceil(n*q/100)-1]:0;
        return summary;
      });
    });
    const scale=Math.max(1,...data.map(x=>x[99]));
    ui("charts").replaceChildren(...data.map(d=>chart(d,scale)));
    const imports=rows.filter(r=>r.imported).length;
    set("samples",rows.length?rows.length+" trial"+(rows.length===1?"":"s")+
      (imports?" · "+imports+" imported":""):"No trials");
    set("count",valid.length+" / "+(local.length-valid.length));
    const count=re=>String(local.filter(r=>!r.ok && re.test(r.reason)).length);
    set("target",count(/(^|_)(CONTRACT|ROOT|SYMBOL|EXPIRY|EXPIRATION|SIDE|STRIKE|RIGHT|COLUMN|OPTION_TYPE|AMBIGUOUS|WRONG_ROW|WRONG_TARGET|BID_CHANGED|ROW_RECYCLED)(_|$)/));
    set("duplicates",count(/DUPLICATE/));
  }
  function refresh(next) {
    state=next;
    const {connected,pad,terminal,armed,queue,paper,stage,error,last}=next;
    const ready=next.locked===false && stage!=="stopped";
    const busy=queue!==0;
    const idle=connected && pad && terminal && ready && !busy && stage==="idle";
    const status=(name,active)=>set(name,active?"Ready":"Offline",active?"ready":"");
    status("chrome",!!globalThis.chrome?.runtime?.id);
    status("host",connected);
    status("flow",pad);
    status("terminal",terminal);
    set("stage",!ready?"Emergency locked":!connected?"Disconnected":armed?"Waiting for paper signal":
      busy&&stage==="verified"?"Awaiting PAD readback":title(stage)||"Unknown",
      !ready?"error":armed?"warn":idle?"ready":"");
    set("queue","Queue "+([0,1].includes(queue)?queue:"—"));
    const message=stage==="stopped"?"Disconnect and return to Observer. Restart the mock session to continue.":
      !ready?"Return to Observer to restart. No signal resumes automatically.":
      error||(!connected?"Connect the local Windows companion to run a demo.":
      !terminal?"Open the isolated terminal in this test profile. Keep trading tabs closed.":
      !pad?"Start the attended PAD flow and keep the mock terminal in front.":
      armed?"Watching for one eligible paper signal. Cancel to change inputs.":
      busy?"Checking the mock draft. Leave the terminal in front.":
      !idle?"Review and reset the mock terminal before a new test.":
      "Ready for one mock draft. No submission.");
    set("status",message,!ready||error?"error":armed?"warn":idle?"ready":"");
    ui("switch").disabled=!!(connected && (armed||busy));
    ui("connect").hidden=!!connected;
    ui("connect").disabled=!ready;
    ui("open").hidden=!connected||!!terminal;
    ui("open").disabled=!ready||!!armed||busy;
    ui("disconnect").hidden=!connected;
    ui("arm").disabled=!armed && (!idle || !paper);
    ui("arm").setAttribute("aria-pressed",String(!!armed));
    set("arm",armed?"Cancel watch":"Use next paper signal");
    set("mirror",paper?"Mirror ready":"Mirror offline",paper?"ready":"");
    set("arm-tip",paper?"One eligible signal goes to the mock only.":"Pair in Executor tools and select Observer. One eligible signal goes to the mock only.");
    for(const el of ui("form").querySelectorAll("input,select"))el.disabled=!ready||!!armed||!!(connected&&busy);
    ui("demo").disabled=!idle||!!armed||pending;
    const rows=Array.isArray(next.rows)?next.rows.slice(-600):[];
    ui("export").disabled=!rows.some(r=>!r.imported);
    ui("pick").disabled=!!(armed||busy&&connected);
    const local=rows.filter(r=>!r.imported);
    const row=local.at(-1),verified=local.findLast(r=>r.ok&&r.verified_code);
    set("info",next.info||"Local research only. Imported results cannot start a test.");
    const current=last||row, matching=row && row.id===current?.id;
    set("id",current?.id||"—");
    set("request",describe(current?.code,current?.limit_price));
    set("read",matching?describe(row.verified_code,row.verified_limit):"—");
    set("verified",describe(verified?.verified_code,verified?.verified_limit));
    set("error",error||title(local.findLast(r=>!r.ok)?.reason)||"—");
    set("outcome",!matching?last?(busy&&connected?"Pending":"No readback"):"No trials":row.ok?
      (validNumber(row.ms)?"Verified · "+print(row.ms)+" ms":"Verified"):"Stopped",
      matching?row.ok?"ready":"error":"");
    diagnostics(rows);
  }
  bind("connect",()=>api.connect());
  bind("open",()=>api.open());
  bind("disconnect",()=>api.disconnect());
  bind("arm",()=>api.arm(!state.armed));
  bind("export",()=>api.exportLog());
  bind("pick",()=>ui("import").click());
  ui("import").addEventListener("change",e=>{
    const file=e.target.files[0];
    if(e.isTrusted&&file&&!ui("pick").disabled)api.importLog(file);
    e.target.value="";
  });
  ui("strike").addEventListener("input",()=>{ui("strike").dataset.edited="yes";});
  ui("symbol").addEventListener("change",()=>{
    const defaults={SPY:722,QQQ:620,SPX:7000,SPXW:7000};
    // Reflect the default for a new demo, but never replace a user-entered strike.
    if(!ui("strike").dataset.edited)ui("strike").value=defaults[field("symbol")];
  });
  bind("demo",()=>{
    if(pending)return;
    for(const input of ui("form").querySelectorAll("input"))if(!input.reportValidity())return;
    pending=true;
    ui("demo").disabled=true;
    try {
      api.demo({symbol:field("symbol"),expiration:field("expiration"),strike:Number(field("strike")),
        option_type:field("right"),order_side:field("side"),quantity:Number(field("quantity")),limit_price:Number(field("limit"))});
    } finally {
      // Debounce an accidental double press. The companion enforces one intent, even across panels.
      setTimeout(()=>{pending=false;refresh(state);},650);
    }
  });
  chooseLab(location.hash!=="#qd-gateway",false);
  api.subscribe(refresh);
})();
