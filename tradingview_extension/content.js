(() => {
  if(new URL(location.href).searchParams.get("qd_morning")==="1")return;
  if(document.getElementById("qd-tv-root"))return;
  const {scopes,modes,filterDefaults,snapshotRefreshMs,validFilters,validSymbol,cashIndex,scopeLabel,glyph,money,usd}=QDesk;
  const defaultBubbleOpacity=65;
  const validOpacity=value=>Number.isInteger(value)&&value>=10&&value<=100 ? value : defaultBubbleOpacity;
  const settings={...filterDefaults,symbol:"SPY",showBubbles:true,groupSpreads:true,bubbleOpacity:defaultBubbleOpacity,heatOpacity:55};
  const el=(tag,text="",cls="")=>{
    const element=document.createElement(tag);
    if(text)element.textContent=text;
    if(cls)element.className=cls;
    return element;
  };
  const button=(text,hint)=>{
    const b=el("button",text);b.type="button";b.title=hint;b.setAttribute("aria-label",hint);return b;
  };
  const root=el("div");root.id="qd-tv-root";
  root.style.cssText="position:fixed;right:12px;top:72px;width:min(335px,calc(100vw - 12px));z-index:2147483646;color-scheme:dark;color:#eff6fa;font:12px system-ui";
  const shadow=root.attachShadow({mode:"closed"});
  const style=el("style");
  style.textContent=`
    *{box-sizing:border-box} .shell{background:#122338;border:1px solid #49637b;border-radius:9px;box-shadow:0 7px 28px #0007;max-height:calc(100vh - 84px);overflow:auto}
    header{background:#1e3751;position:sticky;top:0;display:flex;align-items:center;gap:5px;padding:8px 10px;z-index:2;cursor:grab;touch-action:none;user-select:none}
    .plan{padding:10px;background:#172d40;border-bottom:1px solid #57718b}.plan[hidden]{display:none}
    .plan textarea{width:100%;margin:3px 0 6px;padding:6px;color:#f4f8ff;background:#20394f;font:inherit;border:1px solid #70889d;border-radius:4px;resize:vertical}
    .plan img{display:block;max-width:100%;max-height:150px;margin:6px auto}.plan img[hidden]{display:none}
    .plan .reply{white-space:pre-wrap;line-height:1.45;overflow-wrap:anywhere;margin-top:5px;user-select:text}
    .plan details{margin-top:6px;color:#c3d5e4;user-select:text;overflow-wrap:anywhere}
    header{flex-wrap:wrap}header strong{flex:1;font-size:12px;line-height:1.25} button,input,select{font:inherit;color:#f7fbff;border:1px solid #668097;border-radius:5px;background:#223f59}
    header .version{font-size:10px;color:#c3d5e4;white-space:nowrap}
    button{cursor:pointer;padding:4px 6px;font-weight:650}button:hover,button:focus-visible{background:#305675}button:disabled{opacity:.6}
    input,select{display:block;width:100%;min-width:0;margin-top:3px;padding:4px}input:invalid{border-color:#f6a495}
    .controls{display:grid;grid-template-columns:.85fr 1.15fr;gap:6px 8px;padding:8px 10px;border-bottom:1px solid #3b5065}
    .premium-box{display:flex;gap:4px;align-items:center}.premium-box input{min-width:0}.premium-box button{padding:5px 7px}
    label{font-size:11px;color:#c3d5e4}.heatrow{grid-column:1/-1;display:flex;align-items:center;gap:8px}.heatrow select{flex:1;margin:0}
    .bubble-opacity{grid-column:1/-1;display:grid;grid-template-columns:auto minmax(48px,1fr) 30px;gap:8px;align-items:center}
    .bubble-opacity input{margin:0;padding:0;accent-color:#75bff5}.bubble-opacity output{text-align:right;font-variant-numeric:tabular-nums}
    .problem{grid-column:1/-1;color:#ffb4a5}.problem:empty{display:none}.body{padding:2px 10px 8px}
    h3{font-size:12px;color:#cadae8;margin:11px 0 5px}.row{display:flex;justify-content:space-between;align-items:center;gap:6px;padding:4px 0;border-top:1px solid #32495e}
    .row span:first-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.price{color:#f3c985;font-weight:650;font-variant-numeric:tabular-nums;white-space:nowrap}
    .meta{color:#bed0de;font-size:11px;line-height:1.45}.error{color:#ffb3a0}.legend{display:flex;flex-wrap:wrap;gap:4px 11px;font-size:11px;align-items:center;color:#eef7ff}
    .legend span{display:inline-flex;align-items:center;gap:4px}.dot{display:inline-block;width:11px;height:11px;border-radius:100%;border:2px solid}
    .footer{position:sticky;bottom:0;padding:7px 10px;background:#14293d;border-top:1px solid #435d74}
    .heatinfo{padding:7px 10px;background:#182f43;line-height:1.4}.heatinfo:empty{display:none}.heatkey{color:#eaf4ff;font-weight:650}.small{font-size:10px;color:#c6d7e4}
    .cvdinfo{border-top:1px solid #3b5065}.cvdinfo canvas{display:block}
    .hidden .body,.hidden .footer,.hidden .controls,.hidden .heatinfo .heatkey,.hidden .heatinfo .meta,.hidden .heatinfo .small{display:none}
    .compact{display:none;font-size:11px;color:#e0ecf5}.hidden .compact{display:block}.hidden .heatinfo{padding:4px 10px}
    .tip{position:fixed;z-index:4;width:max-content;max-width:min(300px,calc(100vw - 12px));padding:9px 12px;color:#f5f9ff;background:#122337;border:1px solid #7890a4;border-radius:7px;box-shadow:0 4px 20px #0006;pointer-events:none;font:12px/1.5 system-ui}
    .tip[hidden]{display:none}.tip.pinned{pointer-events:auto}.tip strong{font-size:13px}.tip .sub{color:#c9dbe8;font-size:11px}.nav{display:flex;align-items:center;gap:6px;margin-top:5px}.nav button:last-child{margin-left:auto}
  `;
  const shell=el("div","","shell"), header=el("header"), heading=el("strong");
  const title=el("span","Quant Desk"), version=el("span","v"+chrome.runtime.getManifest().version,"version");
  heading.append(title,el("br"),version);
  const bubbleShortcut=button("Bubbles on","Show options bubbles");
  const heatShortcut=button("Depth","Change heatmap"), refresh=button("↻","Refresh market data"),
    reset=button("⌖","Reset panel position"), collapse=button("−","Collapse or expand panel");
  header.append(heading,bubbleShortcut,heatShortcut,refresh,reset,collapse);
  const plan=QDeskPlan.create({el,button,shell,chartCrop,chartSymbol});
  header.insertBefore(plan.toggle,bubbleShortcut);
  const controls=el("div","","controls"), dte=el("select"), exactDate=el("input"), premium=el("input"), mode=el("select");
  for(const [value,name] of scopes){const o=el("option",name);o.value=value===null?"all":String(value);dte.append(o);}
  const exact=el("option","Specific expiry…");exact.value="exact";dte.append(exact);exactDate.type="date";
  let choosingDate=false;
  for(const [value,name] of Object.entries(modes)){const o=el("option",name);o.value=value;mode.append(o);}
  premium.type="text";premium.inputMode="numeric";premium.setAttribute("aria-label","Minimum print premium");
  const premiumDown=button("−","Decrease minimum premium by 25000"),premiumUp=button("+","Increase minimum premium by 25000");
  const premiumBox=el("div","","premium-box");premiumBox.append(premiumDown,premium,premiumUp);
  let premiumDirty=false;
  const labeled=(text,input,cls="")=>{const label=el("label",text,cls);label.append(input);return label;};
  const spreadControl=el("select");
  for(const [value,text] of [["true","Group possible spreads"],["false","Show each leg"]]){
    const o=el("option",text);o.value=value;spreadControl.append(o);
  }
  spreadControl.setAttribute("aria-label","Complex trades");
  const problem=el("div","","problem");problem.setAttribute("role","status");
  const exactLabel=labeled("Expiration date",exactDate);exactLabel.style.gridColumn="1/-1";
  const opacitySlider=el("input"), opacityValue=el("output");
  opacitySlider.type="range";opacitySlider.min="10";opacitySlider.max="100";opacitySlider.step="1";
  opacitySlider.setAttribute("aria-label","Bubble opacity");
  const opacityControl=labeled("Bubble opacity",opacitySlider,"bubble-opacity");
  opacityValue.setAttribute("aria-hidden","true");
  opacityControl.append(opacityValue);
  controls.append(labeled("Expiry window",dte),labeled("Min. print premium ($)",premiumBox),exactLabel,opacityControl,
    labeled("Heatmap",mode,"heatrow"),labeled("Complex trades",spreadControl,"heatrow"),problem);
  const cvdToggle=el("input");cvdToggle.type="checkbox";cvdToggle.style.cssText="width:auto;margin:0";
  const cvdControl=labeled("Show estimated CVD on chart",cvdToggle,"heatrow");controls.append(cvdControl);
  cvdToggle.addEventListener("change",()=>saveView({showCVD:cvdToggle.checked}));
  const chartInputs={};
  for(const [key,name,choices] of [
    ["cvdScale","CVD vertical zoom",["include zero","fit visible"]],
    ["profileView","Profile on price chart",["off","on"]],
    ["cvdScope","Delta period",["full","overnight","premarket","regular","1m","3m","5m","15m"]],
    ["cvdSource","Order flow source",["auto","chart","/ES","/MES","/NQ","/MNQ"]],
    ["depthDays","Depth lookback (days)",[1,7,30,90,365]],
    ["cvdDay","Recording date (blank for live)","date"],
    ["cvdHeight","CVD height (px)",[50,240,"range"]],
    ["cvdOpacity","CVD opacity (%)",[20,100,"range"]]
  ]){
    const range=choices[2]==="range",input=el(range||choices==="date"?"input":"select");
    if(range){input.type="range";[input.min,input.max]=choices;}
    else if(choices==="date"){input.type="date";}
    else for(const v of choices){const o=el("option",String(v));o.value=v;input.append(o);}
    chartInputs[key]=input;
    controls.append(labeled(name,input));
    input.addEventListener("change",()=>saveView({[key]:range||key==="depthDays"?Number(input.value):input.value}));
  }
  const heatSlider=el("input"),heatValue=el("output");
  heatSlider.type="range";heatSlider.min="10";heatSlider.max="100";heatSlider.step="1";heatSlider.setAttribute("aria-label","Heatmap opacity");
  const heatControl=labeled("Heat opacity",heatSlider,"bubble-opacity");heatControl.append(heatValue);controls.append(heatControl);
  const heatInfo=el("div","","heatinfo"),body=el("div","","body"),footer=el("div","","footer meta");
  controls.inert=true;
  const quotaInfo=el("div","","meta");quotaInfo.style.padding="6px 10px";
  const cvdInfo=el("div","","heatinfo cvdinfo");
  shell.append(header,plan.panel,controls,quotaInfo,heatInfo,body,footer);
  cvdInfo.style.cssText="position:fixed;pointer-events:none;overflow:hidden;padding:0;border-top:1px solid #70879b;background:#102438ef;color:#ecf6ff;z-index:-1;display:none";
  let chartRect=null;
  cvdInfo.setAttribute("role","region");cvdInfo.setAttribute("aria-label","Estimated ES cumulative volume delta");
  controls.addEventListener("keydown",event=>event.stopPropagation());
  const tip=el("div","","tip");tip.hidden=true;tip.setAttribute("role","tooltip");
  shadow.append(style,cvdInfo,shell,tip);document.documentElement.append(root);
  const chart=QDeskChart.create();
  const fmtTime=new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",month:"short",day:"numeric",hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false});
  const et=s=>s && Number.isFinite(new Date(s).getTime()) ? fmtTime.format(new Date(s))+" ET" : "—";
  const num=n=>Number(n).toLocaleString("en-US");
  const px=n=>n==null?"—":usd.format(n);
  function chartSymbol(){
    const label=document.querySelector('[aria-label^="Chart for "]')?.getAttribute("aria-label")??"";
    const match=label.match(/^Chart for (?:[^:\s,]+:)?([^,\s]+)/i);
    return match ? match[1].toUpperCase() : settings.symbol;
  }
  let symbol=null, snapshot=null, snapRequest=0, snapBusy=false, init=false, axis=null;
  let scopeReady=false, scopeVersion=0;
  async function saveView(patch){
    if(!scopeReady)return;
    const target=symbol,version=scopeVersion;
    Object.assign(settings,patch);
    if("bubbleOpacity" in patch)chart.setBubbleOpacity(settings.bubbleOpacity);
    if(["dte","expiry","minPremium","groupSpreads","maxStrikes"].some(k=>k in patch)){
      snapshot=null;hideTip();pointer=null;renderPanel();
    }
    if("heatMode" in patch||"depthDays" in patch)clearDepth();
    if(["cvdDay","cvdScope","cvdSource"].some(k=>k in patch))clearCVD();
    controlsFromSettings();draw();
    try{
      const result=await chrome.runtime.sendMessage({type:"SAVE_CHART_SETTINGS",symbol:target,patch});
      if(!result?.ok)throw Error(result?.error??"Could not save chart settings.");
      if(version===scopeVersion && ["dte","expiry","minPremium","groupSpreads","maxStrikes"].some(k=>k in patch))loadSnapshot(true);
    }catch(e){if(version===scopeVersion)problem.textContent=e.message;}
  }
  let depth=null, depthRange="", depthRequest=0, depthBusy=false, depthError="", depthVersion=0, depthLastPoll=0;
  const cvdLabels=QDeskCVDLabels.create();
  let cvd=null,cvdError="",cvdRequest=0,cvdBusy=false,cvdLastPoll=0;
  function clearCVD(){cvdLabels.bind(cvdInfo,null);cvdLabels.move(null,null);cvdRequest++;cvd=null;cvdError="";cvdBusy=false;cvdLastPoll=0;cvdInfo.replaceChildren();}
  const cvdSupported=()=>validSymbol(symbol);
  async function pollCVD(force=false){
    if(!init||!scopeReady||document.hidden||!cvdSupported()||settings.showCVD===false||cvdBusy||(!force&&Date.now()-cvdLastPoll<2000))return;
    const id=++cvdRequest,target=symbol;cvdBusy=true;cvdLastPoll=Date.now();
    try{
      const res=await chrome.runtime.sendMessage({type:"GET_CVD",symbol:target,source:settings.cvdSource,scope:settings.cvdScope,day:settings.cvdDay});
      if(id!==cvdRequest||target!==symbol)return;
      if(!res?.ok)throw Error(res?.error??"ES CVD unavailable.");
      if(res.data.symbol!==target)throw Error("ES CVD chart mismatch.");
      cvd=res.data;cvdError="";
    }catch(e){if(id===cvdRequest){cvd=null;cvdError=e.message;}}
    finally{if(id===cvdRequest){cvdBusy=false;showCVD();}}
  }
  function showCVD(){
    cvdLabels.bind(cvdInfo,null);
    cvdInfo.replaceChildren();
    const r=chartRect;
    if(!r||settings.showCVD===false||!cvdSupported()||r.width<160||r.height<130){cvdInfo.style.display="none";return;}
    const fresh=cvd?.available===true&&Number.isFinite(cvd.last_trade)&&cvd.last_trade<=Date.now()/1000&&Date.now()/1000-cvd.last_trade<=15;
    const value=Number.isFinite(cvd?.value)?(cvd.value>0?"+":"")+num(cvd.value)+" "+(cvd.source_units||"contracts"):"—";
    const points=[];
    for(const point of cvd?.points??[]){
      const when=point.as_of??point.t;
      const bar=QDeskChart.barAt(axis,when);
      if(!bar||!Number.isFinite(point.value))continue;
      const x=bar[1]+(when-bar[0])/axis.seconds*(bar[2]-bar[1]+1);
      if(x>=0&&x<r.width)points.push({...point,x});
    }
    const height=points.length?Math.min(settings.cvdHeight||90,Math.round(r.height*.4)):24;
    Object.assign(cvdInfo.style,{display:"block",opacity:(settings.cvdOpacity||90)/100,left:r.left+"px",top:(r.top+r.height-height)+"px",width:r.width+"px",height:height+"px"});
    const status=cvdError||(!cvd?"Connecting to recorder":!fresh?(cvd.message||"Waiting for ES trades"):!axis?"Waiting for chart time":!points.length?"No samples in view":"");
    const change=fresh&&!cvd.scope?.endsWith("m")?QDesk.completedDelta(cvd.points,Date.now()/1000):null;
    const deltaText=change===null?"":" · 3m Δ "+(change>0?"+":"")+num(change);
    const headline=el("div","Estimated "+(cvd?.contract||cvd?.source||"")+" "+(cvd?.scope||"")+" Δ "+value+deltaText+(cvd?.historical?" · historical":cvd&&!fresh?" · partial/stale":"")+"  |  "+(status||"Partial Level One trades · inferred sides"),"heatkey");
    headline.style.cssText="height:21px;padding:2px 7px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:11px";
    if(cvd){
      const pct=cvd.classified_fraction;
      headline.textContent+=" · "+(Number.isFinite(pct)?Math.round(pct*100)+"% classified":"coverage unknown");
      if(cvd.last_trade)headline.textContent+=" · "+new Date(cvd.last_trade*1000).toLocaleTimeString("en-US",{timeZone:"America/New_York"})+" ET";
      if(cvd.profile)headline.textContent+=" · observed "+cvd.source+" POC "+cvd.profile.poc+" / VA "+cvd.profile.val+"–"+cvd.profile.vah;
      headline.title=headline.textContent+" · "+(cvd.connection||"")+" · 3m slope "+(cvd.slope_3m??"—")+" per minute";
    }
    cvdInfo.append(headline);
    if(!points.length)return;
    const canvas=el("canvas"), h=height-22, w=Math.floor(r.width), scale=Math.min(window.devicePixelRatio||1,3);
    canvas.width=Math.round(w*scale);canvas.height=Math.round(h*scale);
    canvas.style.cssText="width:100%;height:"+h+"px;display:block";
    canvas.setAttribute("role","img");canvas.setAttribute("aria-label","Estimated ES CVD aligned to visible chart bars");
    cvdInfo.append(canvas);
    const ctx=canvas.getContext("2d");if(!ctx)return;
    ctx.scale(scale,scale);
    const values=points.map(p=>p.value), low=settings.cvdScale==="fit visible"?Math.min(...values):Math.min(0,...values),high=settings.cvdScale==="fit visible"?Math.max(...values):Math.max(0,...values);
    const y=v=>h-4-(v-low)/(high-low||1)*(h-8);
    ctx.strokeStyle="#556e83";ctx.beginPath();ctx.moveTo(0,y(0));ctx.lineTo(w,y(0));ctx.stroke();
    ctx.strokeStyle=fresh?"#6fe1ec":"#aab5c3";ctx.fillStyle=ctx.strokeStyle;ctx.lineWidth=1.8;ctx.beginPath();
    for(const [i,p] of points.entries()){
      if(!i||p.epoch!==points[i-1].epoch||p.t-points[i-1].t>65){ctx.moveTo(p.x,y(p.value));ctx.fillRect(p.x-1,y(p.value)-1,2,2);}
      else ctx.lineTo(p.x,y(p.value));
    }
    ctx.stroke();
    cvdLabels.bind(cvdInfo,{points,r,top:r.top+r.height-h,h,y,fresh,source:cvd.source,units:cvd.source_units});
  }
  let pointer=null, pinned=false, pinnedIds=[], selection=0, tipKey="";
  function hideTip(){tip.hidden=true;tip.classList.remove("pinned");tipKey="";pinned=false;pinnedIds=[];selection=0;}
  function clearDepth(){
    depthRequest++;depthBusy=false;depth=null;depthRange="";depthError="";depthVersion++;depthLastPoll=0;
  }
  function controlsFromSettings(){
    cvdControl.style.display=cvdSupported()?"flex":"none";
    for(const [key,input] of Object.entries(chartInputs))input.value=settings[key]??"";
    cvdToggle.checked=settings.showCVD!==false;
    dte.value=choosingDate||settings.expiry?"exact":settings.dte===null?"all":String(settings.dte);
    exactLabel.hidden=dte.value!=="exact";
    if(!choosingDate)exactDate.value=settings.expiry??"";
    if(!premiumDirty)premium.value=String(settings.minPremium);
    mode.value=settings.heatMode;
    heatSlider.value=String(settings.heatOpacity);heatValue.textContent=settings.heatOpacity+"%";
    spreadControl.value=String(settings.groupSpreads);
    opacitySlider.value=String(settings.bubbleOpacity);
    opacityValue.textContent=settings.bubbleOpacity+"%";
    bubbleShortcut.textContent=settings.showBubbles?"Bubbles on":"Bubbles off";
    bubbleShortcut.setAttribute("aria-pressed",String(settings.showBubbles));
    heatShortcut.textContent={depth:"Depth",flow:"Flow",off:"Heat off"}[settings.heatMode];
    heatShortcut.style.background=settings.heatMode==="depth"?"#265c83":settings.heatMode==="flow"?"#69458e":"";
    title.textContent="Quant Desk · "+(symbol??settings.symbol)+" · "+scopeLabel(settings.dte,settings.expiry);
  }
  async function saveFilters(){
    const value=premium.value.trim().replace(/^\$/,"").replaceAll(",","");
    const amount=/^\d+$/.test(value)?Number(value):NaN;
    if(!validFilters(settings.dte,amount)){problem.textContent="Enter a whole-dollar premium of $25,000 or more.";return;}
    problem.textContent="";premiumDirty=false;
    if(amount!==settings.minPremium)await saveView({minPremium:amount});
    else controlsFromSettings();
  }
  premium.addEventListener("input",()=>{premiumDirty=true;});
  premium.addEventListener("change",saveFilters);
  premium.addEventListener("keydown",e=>{
    if(e.key==="Enter"){e.preventDefault();saveFilters();}
    if(e.key==="Escape"){premiumDirty=false;problem.textContent="";controlsFromSettings();}
  });
  for(const [control,delta] of [[premiumDown,-25000],[premiumUp,25000]])control.addEventListener("click",()=>{
    const draft=Number(premium.value.replaceAll(",",""));
    const value=Number.isSafeInteger(draft)&&draft>=25000?draft:settings.minPremium;
    premiumDirty=false;problem.textContent="";
    saveView({minPremium:Math.max(25000,Math.min(Number.MAX_SAFE_INTEGER,value+delta))});
  });
  dte.addEventListener("change",()=>{
    choosingDate=dte.value==="exact";exactLabel.hidden=!choosingDate;
    if(choosingDate){exactDate.focus();return;}
    saveView({dte:dte.value==="all"?null:Number(dte.value),expiry:null});
  });
  exactDate.addEventListener("change",()=>{
    if(!QDesk.validExpiry(exactDate.value))return;
    choosingDate=false;saveView({dte:null,expiry:exactDate.value});
  });
  spreadControl.addEventListener("change",()=>saveView({groupSpreads:spreadControl.value==="true"}));
  mode.addEventListener("change",()=>saveView({heatMode:mode.value}));
  opacitySlider.addEventListener("input",()=>{
    settings.bubbleOpacity=validOpacity(Number(opacitySlider.value));
    opacityValue.textContent=settings.bubbleOpacity+"%";chart.setBubbleOpacity(settings.bubbleOpacity);
  });
  opacitySlider.addEventListener("change",()=>saveView({bubbleOpacity:settings.bubbleOpacity}));
  heatSlider.addEventListener("input",()=>{
    settings.heatOpacity=Number(heatSlider.value);heatValue.textContent=settings.heatOpacity+"%";draw();
  });
  heatSlider.addEventListener("change",()=>saveView({heatOpacity:settings.heatOpacity}));
  bubbleShortcut.addEventListener("click",()=>saveView({showBubbles:!settings.showBubbles}));
  heatShortcut.addEventListener("click",()=>saveView({heatMode:{depth:"flow",flow:"off",off:"depth"}[settings.heatMode]}));
  function row(parent,left,right){
    const line=el("div","","row");line.append(el("span",left),el("span",right,"price"));parent.append(line);
  }
  function legend(){
    const box=el("div","","legend");
    for(const [type,side] of [["call","bought"],["put","sold"],["put","bought"],["call","sold"],["put","mid"]]){
      const entry=el("span"), icon=el("i","","dot"), style=glyph(type,side);
      // Slightly lighter outlines stay readable on the dark panel.
      const color=style.dotted?"#aab6c0":style.color==="#00864f"?"#48d79a":"#ff8190";
      icon.style.borderColor=color;if(style.fill)icon.style.background=color;if(style.dotted)icon.style.borderStyle="dotted";
      entry.append(icon,document.createTextNode(style.dotted?"Unclear side":type[0].toUpperCase()+type.slice(1)+" "+side+" ("+(style.fill?"solid":"hollow")+")"));box.append(entry);
    }
    const note=el("div","Dashed = possible spread (solid debit, hollow credit). Overlap leaders mark the original price/time.","meta");
    box.append(note);return box;
  }
  const researchInfo=el("div","","meta");
  researchInfo.style.whiteSpace="pre-line";
  const researchDigest=el("details","","meta");
  function renderResearch(){
    const now=Date.now(), lines=[], {dealer,pressure,fast}=snapshot??{};
    if(dealer && now<=dealer.validUntil){
      const age=t=>Math.floor((now-t)/1000)+"s";
      lines.push("SPX 0DTE · "+QDeskResearch.format(dealer.total)+" per 1% · model "+age(dealer.modelAt)+" · spot "+age(dealer.spotAt));
      if(dealer.changes.length) lines.push("Level change · "+dealer.changes.join(" · "));
    } else if(fast) lines.push("SPX 0DTE · waiting for fresh levels");
    if(pressure && pressure.close===Math.floor(now/60000)*60000){
      lines.push("All expiries · 3m net "+QDeskResearch.format(pressure.net)+" · 1m acceleration "+QDeskResearch.format(pressure.acceleration));
      if(QDeskResearch.disagreement(pressure,cvd,symbol,now))
        lines.push("Opposing 3m options flow and estimated "+cvd.source+" CVD · research only");
    }
    researchInfo.textContent=lines.join("\n");
  }
  function renderPanel(error=""){
    body.replaceChildren();controlsFromSettings();quotaInfo.textContent="";
    if(!snapshot){body.append(el("div",error||"Loading Tradytics…",error?"error":"meta"));return;}
    const {sources,orders,levels}=snapshot;
    const usage=snapshot.quota;
    quotaInfo.textContent=usage?"Tradytics · browser "+usage.calls.toLocaleString()+"/"+Number(usage.cap).toLocaleString()+
      " requests today"+(usage.remaining===null?"":" · account ≤"+usage.remaining.toLocaleString()+" left")+" · reset 00:00 UTC":"";

    if(snapshot.shared){
      quotaInfo.textContent="Private cache · sampled flow · 0DTE dealer only";
      if(snapshot.digest){
        const d=snapshot.digest;
        researchDigest.replaceChildren(el("summary","Market digest · "+(d.historical?"historical · ":"")+et(d.time)),el("p",d.summary));
        body.append(researchDigest);
      }
    }
    renderResearch();
    body.append(researchInfo);
    body.append(el("div","Dealer "+et(sources.dealer)+" · Latest print "+et(orders[0]?.time),"meta"),el("h3",QDesk.isES(symbol)?"SPX source levels (cash)":"Price levels"));
    const liveLevels=!snapshot.fast || Date.now()<=snapshot.dealer?.validUntil;
    if(liveLevels)for(const l of levels)row(body,l.label,l.price.toFixed(l.price<10?3:2));
    if(QDesk.isES(symbol)){
      body.append(el("div","ES chart labels use the current ES minus SPX basis. Mapping pauses when either quote ages.","meta"));
      for(const error of snapshot.errors)body.append(el("div",error,"error"));
      return;
    }
    if(!levels.length)body.append(el("div","No levels returned.","meta"));
    body.append(el("h3","Options prints · "+scopeLabel(settings.dte,settings.expiry)+" · ≥"+money(settings.minPremium)),legend());
    if(settings.groupSpreads)body.append(el("div","Dashed packages are possible matches. Green = bullish, red = bearish, gray = unclear. Premium filter and size use gross traded premium.","meta"));
    if(!orders.length)body.append(el("div","No matching prints returned for these filters.","meta"));
    for(const p of orders.slice(0,12))row(body,(p.label??(QDeskSpreads.tagged(p)?"Complex leg":p.type.toUpperCase()+" "+p.side))+" · "+money(p.premium_usd),p.spot?"@ "+px(p.spot):"Time only");
    for(const error of snapshot.errors)body.append(el("div",error,"error"));
  }
  async function loadSnapshot(force=false){
    if(!init || !scopeReady || !validSymbol(symbol) || (snapBusy&&!force))return;
    const id=++snapRequest, target=symbol;
    snapBusy=true;refresh.disabled=true;
    try{
      const res=await chrome.runtime.sendMessage({type:"GET_SNAPSHOT",force,symbol:target});
      if(id!==snapRequest||target!==symbol)return;
      if(!res?.ok)throw Error(res?.error||"Tradytics unavailable.");
      if(res.data.symbol!==target || res.data.dte!==settings.dte || (res.data.expiry??null)!==settings.expiry || res.data.minPremium!==settings.minPremium)return;
      snapshot=res.data;renderPanel();
    }catch(e){
      if(id===snapRequest){snapshot=null;renderPanel(e.message);}
    }finally{if(id===snapRequest){snapBusy=false;refresh.disabled=false;draw();}}
  }
  function watchSymbol(){
    const target=chartSymbol();
    if(target===symbol)return false;
    plan.reset();symbol=target;scopeReady=false;controls.inert=true;const version=++scopeVersion;
    snapshot=null;snapRequest++;snapBusy=false;axis=null;clearDepth();clearCVD();hideTip();chart.clear();premiumDirty=false;
    renderPanel(validSymbol(target)?"Loading this tab's "+target+" settings…":"This chart symbol is outside the stock and index feeds.");
    if(!validSymbol(target))return true;
    chrome.runtime.sendMessage({type:"GET_CHART_SETTINGS",symbol:target,chartProfileId:sessionStorage.getItem("quantDeskChartId")}).then(result=>{
      if(version!==scopeVersion)return;
      if(!result?.ok)throw Error(result?.error??"Could not read chart settings.");
      if(result.data.chartProfileId)sessionStorage.setItem("quantDeskChartId",result.data.chartProfileId);
      Object.assign(settings,result.data);scopeReady=true;controls.inert=false;premiumDirty=false;
      if(settings.panelPosition)place(settings.panelPosition.left,settings.panelPosition.top);
      else{root.style.left="auto";root.style.right="12px";root.style.top="72px";shell.style.maxHeight="";}
      controlsFromSettings();loadSnapshot(true);draw();
    }).catch(e=>{if(version===scopeVersion)problem.textContent=e.message;});
    return true;
  }
  function requestedWindow(){
    const now=Math.floor(Date.now()/1000);
    const first=axis?.bars[0]?.[0]??now-3600;
    const last=axis?axis.bars.at(-1)[0]+axis.seconds:now;
    const from=Math.max(Math.floor((now-86400*(settings.depthDays||7))/900)*900,Math.floor(first/900)*900);
    const to=Math.min(Math.ceil((now+15)/900)*900,Math.ceil(last/900)*900);
    return from<=to ? {from,to} : {from:Math.floor(now/900)*900,to:Math.ceil((now+15)/900)*900};
  }
  async function pollDepth(force=false){
    if(!init||!scopeReady||document.hidden||(settings.heatMode!=="depth"&&!QDesk.isES(symbol))||!validSymbol(symbol)||(cashIndex(symbol)&&symbol!=="SPX"))return;
    const range=requestedWindow(), key=symbol+"/"+range.from+"/"+range.to;
    if(key!==depthRange){
      depthRequest++;depthRange=key;depthBusy=false;depth={segments:[],latest:depth?.latest};
      depthVersion++;force=true;
    }
    if(depthBusy || (!force && Date.now()-depthLastPoll<900))return;
    const id=++depthRequest,target=symbol;
    depthLastPoll=Date.now();depthBusy=true;
    try{
      const res=await chrome.runtime.sendMessage({type:"GET_DEPTH",symbol:target,from:range.from,to:range.to});
      if(id!==depthRequest)return;
      if(!res?.ok)throw Error(res?.error??"Depth recorder unavailable.");
      const data=res.data;
      if(data.symbol!==target)throw Error("Recorder symbol mismatch.");
      depth.basis=data.basis;depth.symbol=target;depth.contract=data.contract;depth.prints=data.prints;
      depth.status=data.status;depth.provider=data.provider;depth.latest=data.latest??null;
      depth.segments=data.segments;depth.cvd=data.cvd;depth.truncated=data.truncated;
      depthError=data.message??"";depthVersion++;
    }catch(e){if(id===depthRequest){depthError=e.message;depth.status="offline";depth.basis=null;depthVersion++;}}
    finally {if(id===depthRequest){depthBusy=false;draw();}}
  }
  function heatText(cells, map){
    if(settings.heatMode==="off")return ["",""];
    if(settings.heatMode==="flow"){
      return ["Options flow · executed premium",
        cells?cells+" visible time/price cells · deeper purple = more premium. Bottom strip totals each bar.":
          !map||!axis?"Waiting for a verified intraday chart scale.":"No matched price cells. Prints without cash stay in the time lane."];
    }
    if(symbol==="SPX")return ["ES best bid/ask mapped to SPX",cells?"Recorded ES liquidity · cash price = futures price minus the sampled basis":"Waiting for overlapping ES liquidity and a fresh SPX / ES price pair."];
    if(cashIndex(symbol))return ["Schwab DOM","Cash index. Choose Options flow here or open SPY for its share book."];
    const latest=depth?.latest;
    const title="Schwab DOM"+(latest?.service?" · "+latest.service:"");
    if(!latest)return [title,(cells?"Showing recorded depth. ":"")+(depthError||"Connecting to the local recorder…")];
    const levels=Math.max(latest.bids.length,latest.asks.length)===1?"Top of book only":latest.bids.length+" bid / "+latest.asks.length+" ask levels";
    const indicative=depthError || (latest.delay>0?"Feed delay "+latest.delay+" min.":
      (!depth.fresh?"Last quote is stale.":""));
    let desc=levels+" · "+et(latest.t*1000)+". ";
    if(indicative)desc+=indicative+" ";
    if(!cells)desc+=!map||!axis?"Waiting for a verified intraday chart scale.":"No recorded depth in this view. Go to the quote time and price.";
    else desc+="Violet → cyan → gold = increasing displayed size. Active bands project to the right edge.";
    return [title,desc];
  }
  let lastHeatText="";
  function showHeatText(cells,map) {
    const [heading,desc]=heatText(cells,map);
    let compact="";
    if(settings.heatMode==="depth"){
      if(symbol==="SPX")compact=depthError||"ES Level One proxy";
      else if(cashIndex(symbol))compact="Cash index · choose Options flow";
      else if(depthError)compact=depthError;
      else if(!depth?.latest)compact="Waiting for the first Schwab book…";
      else compact=(cells?"Recorded depth":"No recorded depth in view")+" · "+(depth.fresh?"":"Last quote ")+et(depth.latest.t*1000);
    }else if(settings.heatMode==="flow")compact=cells?"Options premium · "+cells+" cells in view":"No matching options flow in view";
    const basis=depth?.basis;
    const basisText=QDesk.isES(symbol)?(Number.isFinite(basis?.points)&&Date.now()/1000-basis.asOf<=45?
      "SPX → ES · basis "+(basis.points>=0?"+":"")+basis.points.toFixed(2)+" pt · "+et(basis.asOf*1000):
      "SPX → ES paused · waiting for fresh, time-matched SPX and ES quotes."):"";
    const key=heading+desc+compact+basisText+(depth?.cvd?.message??"");
    if(key===lastHeatText)return;
    lastHeatText=key;heatInfo.replaceChildren();
    if(basisText)heatInfo.append(el("div",basisText,"meta"));
    if(heading)heatInfo.append(el("div",heading,"heatkey"),el("div",desc,"meta"),el("div",compact,"compact"));
    if(settings.heatMode==="depth"&&depth?.latest){
      const palette=el("div");
      palette.style.cssText="height:7px;margin:5px 0;background:linear-gradient(90deg,#2a286c,#4c41a8,#306fc5,#22bdde,#87eded,#ffde6f);border-radius:3px";
      heatInfo.append(palette,el("div","Small → large displayed size · lighter right extensions are projections","small"));
    }

    if(depth?.truncated)heatInfo.append(el("div","Zoom into a shorter time window for full depth detail.","small"));
    heatShortcut.title=(desc||"Heat off")+" · Click to change";
    const book=settings.heatMode==="depth"&&depth?.latest;
    if(book){
      const levels=["bids","asks"].map((side,index)=>{
        const top=book[side].reduce((best,v)=>!best||v[1]>best[1]?v:best,null);
        return top?(index?"Ask ":"Bid ")+num(top[1])+" @ "+px(top[0]):null;
      }).filter(Boolean);
      if(levels.length)heatInfo.append(el("div","Largest quoted · "+levels.join(" · "),"small"));
    }
  }
  function showTip(){
    if(!pointer)return;
    const matches=pinned?chart.byIds(pinnedIds):chart.near(pointer.x,pointer.y);
    if(!matches.length){hideTip();return;}
    selection=(selection+matches.length)%matches.length;
    const selected=matches[selection];
    const {item}=selected;
    if(pinned)pointer={x:selected.x,y:selected.y};
    const key=JSON.stringify([matches.map(m=>m.item.id),selection,pinned,item]);
    if(key!==tipKey){
      tip.replaceChildren();
      const name=item.label??(QDeskSpreads.tagged(item)?"Complex leg":item.type.toUpperCase()+" "+(item.side==="mid"?"at mid":item.side));
      if(item.kind==="future"){
        tip.append(el("strong",name+" · "+num(item.size)+" contracts"),el("div",(item.contract||"/ES")+" @ "+num(item.price)),
          el("div",et(item.time)+" · inferred side: "+item.side,"sub"));
      }else if(item.legs){
        tip.append(el("strong",name+" · "+(item.direction??"direction unclear")),
          el("div",symbol+" · "+et(item.time),"sub"),
          el("div","Gross premium "+usd.format(item.premium_usd)),
          el("div",item.net_premium_usd===null?"Net debit/credit unclear":"Inferred net "+item.cash_flow+" "+usd.format(item.net_premium_usd)));
        for(const leg of item.legs){
          tip.append(el("div",leg.type.toUpperCase()+" "+leg.side+" "+px(leg.strike)+" · "+leg.expiry),
            el("div",num(leg.size)+" contracts · "+usd.format(leg.premium_usd)+" · option "+px(leg.price),"sub"));
        }
        tip.append(el("div","Possible match by exact timestamp, contract size and option root. Package linkage and opening/closing intent are unverified.","sub"));
      }else{

        tip.append(el("strong",name+" · "+usd.format(item.premium_usd)),
          el("div",symbol+" · "+et(item.time),"sub"),
          el("div","Strike "+px(item.strike)+" · Exp "+(item.expiry??"—")+(item.dte==null?"":" · "+item.dte+" DTE")),
          el("div",item.spot?(item.spotSource+" "+px(item.spot)+" · "+et(item.spotTime)):"Time only · no matching cash price"),
          el("div",item.mid?"Contract midpoint "+px(item.mid):"Option "+px(item.price)));
        const details=[item.size==null?null:num(item.size)+" contracts",item.kind].filter(Boolean);
        if(details.length)tip.append(el("div",details.join(" · ")));
        if(item.bid!=null||item.ask!=null)tip.append(el("div","At print · bid "+px(item.bid)+" / ask "+px(item.ask),"sub"));
        tip.append(el("div","Tradytics · "+(item.side==="mid"||item.side==="unknown"?"trade direction unclear":"inferred trade side"),"sub"));
        if(QDeskSpreads.tagged(item))tip.append(el("div","Tagged complex leg. Package direction is unclear.","sub"));
      }
      if(selected.offset)tip.append(el("div","Marker offset for overlap; leader points to original time/price.","sub"));
      if(pinned){
        const nav=el("div","","nav");
        if(matches.length>1){
          const prev=button("‹","Previous print"), next=button("›","Next print");
          prev.onclick=()=>{selection--;showTip();};next.onclick=()=>{selection++;showTip();};
          nav.append(prev,el("span",(selection+1)+" / "+matches.length),next);
        }
        const close=button("Close","Close print details");close.onclick=()=>{pointer=null;hideTip();};nav.append(close);tip.append(nav);
      }else if(matches.length>1)tip.append(el("div",matches.length+" overlapping prints · click to inspect","sub"));
      tipKey=key;
    }
    tip.classList.toggle("pinned",pinned);tip.hidden=false;
    const box=tip.getBoundingClientRect();
    const left=pointer.x+14+box.width<=innerWidth?pointer.x+14:pointer.x-box.width-14;
    const top=pointer.y+14+box.height<=innerHeight?pointer.y+14:pointer.y-box.height-14;
    tip.style.left=Math.max(4,left)+"px";tip.style.top=Math.max(4,top)+"px";
  }
  document.addEventListener("pointermove",e=>{
    if(e.target===root||e.buttons)cvdLabels.move(null,null);
    else cvdLabels.move(e.clientX,e.clientY);
    if(pinned)return;
    if(e.target===root||e.buttons){pointer=null;hideTip();return;}
    pointer={x:e.clientX,y:e.clientY};showTip();
  },{capture:true,passive:true});
  document.addEventListener("click",e=>{
    if(e.target===root)return;
    pointer={x:e.clientX,y:e.clientY};
    const matched=chart.near(pointer.x,pointer.y);
    if(!matched.length){hideTip();return;}
    pinnedIds=matched.map(hit=>hit.item.id);pinned=true;selection=0;showTip();
  },{capture:true,passive:true});
  document.addEventListener("pointerout",e=>{if(!e.relatedTarget)cvdLabels.move(null,null);if(!e.relatedTarget&&!pinned){pointer=null;hideTip();}},{passive:true});
  document.addEventListener("keydown",e=>{if(e.key==="Escape"){pointer=null;hideTip();}},true);
  window.addEventListener("blur",()=>{cvdLabels.move(null,null);pointer=null;hideTip();});
  function draw(){
    if(!init||document.hidden)return;
    watchSymbol();
    const map=validSymbol(symbol)?globalThis.quantDeskPriceOverlay?.locate():null;
    chartRect=map?.chartRect??(cvdSupported()&&document.querySelectorAll('[aria-label^="Chart for "]').length===1?document.querySelector(".chart-gui-wrapper")?.getBoundingClientRect():null);
    axis=chartRect?QDeskChart.chartTime():null;
    if(depth)depth.fresh=depth.status==="ok"&&!!depth.latest&&!(depth.latest.delay>0)&&Date.now()/1000-depth.latest.t<=30;
    if(snapshot?.dealer && Date.now()>snapshot.dealer.validUntil){
      snapshot={...snapshot,levels:[],dealer:null};
      renderPanel();
    } else renderResearch();
    let result={levels:0,prints:0,cells:0};
    if(map){
      result=chart.draw(map,axis,snapshot,settings.heatMode,depth,depthVersion,settings.showBubbles,settings.bubbleOpacity,settings.heatOpacity,
        settings.profileView==="on"&&cvd?.profile&&(cvd.source===symbol||(QDesk.isES(symbol)&&cvd.source==="/ES"))?cvd.profile:null);
      const printStatus=settings.showBubbles?result.prints+" prints in view"+(result.timeOnly?" · "+result.timeOnly+" time only":""):"Bubbles hidden";
      footer.textContent=result.levels+" levels · "+(axis?printStatus:"Chart time unavailable. Use one intraday pane.");
      if(pointer)showTip();
    }else{
      chart.clear();hideTip();
      footer.textContent="Waiting for a readable price scale on the main chart.";
    }
    showHeatText(result.cells,map);
    // A completed poll also redraws. The throttle prevents a fetch loop.
    pollDepth();
    showCVD();pollCVD();
  }
  refresh.addEventListener("click",()=>{loadSnapshot(true);pollDepth(true);pollCVD(true);});
  const place=(left,top)=>{
    root.style.right="auto";root.style.left=Math.max(4,Math.min(left,innerWidth-root.offsetWidth-4))+"px";
    root.style.top=Math.max(4,Math.min(top,innerHeight-42))+"px";
    shell.style.maxHeight="calc(100vh - "+(Number.parseFloat(root.style.top)+4)+"px)";
  };
  let drag=null;
  header.addEventListener("pointerdown",e=>{
    if(e.button!==0||e.target.closest("button"))return;
    const r=root.getBoundingClientRect();drag={id:e.pointerId,x:e.clientX,y:e.clientY,left:r.left,top:r.top};
    header.setPointerCapture(e.pointerId);e.preventDefault();
  });
  header.addEventListener("pointermove",e=>{if(drag?.id===e.pointerId)place(drag.left+e.clientX-drag.x,drag.top+e.clientY-drag.y);});
  function finish(e){if(drag?.id!==e.pointerId)return;drag=null;const r=root.getBoundingClientRect();saveView({panelPosition:{left:r.left,top:r.top}});}
  header.addEventListener("pointerup",finish);header.addEventListener("pointercancel",finish);
  reset.onclick=()=>{root.style.left="auto";root.style.right="12px";root.style.top="72px";shell.style.maxHeight="";saveView({panelPosition:null});};
  collapse.onclick=()=>{const hidden=shell.classList.toggle("hidden");collapse.textContent=hidden?"+":"−";collapse.setAttribute("aria-expanded",String(!hidden));};
  window.addEventListener("resize",()=>{if(root.style.left&&root.style.left!=="auto"){const r=root.getBoundingClientRect();place(r.left,r.top);}draw();});
  document.addEventListener("visibilitychange",()=>{if(init&&!document.hidden){draw();loadSnapshot();}});
  chrome.storage.onChanged.addListener((changes,area)=>{
    if(area!=="local"||!init)return;
    // Credentials, data mode and fallback symbol are shared between charts.
    if("symbol" in changes)settings.symbol=changes.symbol.newValue??"SPY";
    if(("apiKey" in changes || "feedMode" in changes) && scopeReady){
      snapshot=null;chart.clear();hideTip();renderPanel();loadSnapshot(true);
    }
  });
  function chartCrop(){
    const panes=document.querySelectorAll(".chart-gui-wrapper");
    if(!panes.length||document.querySelectorAll('[aria-label^="Chart for "]').length!==1)throw Error("Open a single TradingView chart to capture it.");
    const rect=panes[0].getBoundingClientRect();
    // Include the chart's adjacent price and time axes when they are visible.
    const bounds={left:rect.left,top:rect.top,right:rect.right,bottom:rect.bottom};
    for(const pane of panes){
      const a=pane.getBoundingClientRect();
      if(Math.abs(rect.left-a.left)<8&&Math.abs(rect.width-a.width)<8)bounds.bottom=Math.max(bounds.bottom,a.bottom);
    }
    for(const node of document.querySelectorAll(".price-axis canvas,.time-axis canvas")){
      const a=node.getBoundingClientRect();
      if((Math.abs(a.top-rect.top)<6&&Math.abs(a.height-rect.height)<8&&
           (Math.abs(a.left-rect.right)<7||Math.abs(a.right-rect.left)<7))||
         (Math.abs(a.top-bounds.bottom)<8&&Math.abs(a.left-rect.left)<8&&a.height<70)){
        bounds.left=Math.min(bounds.left,a.left);bounds.right=Math.max(bounds.right,a.right);bounds.bottom=Math.max(bounds.bottom,a.bottom);
      }
    }
    const left=Math.max(0,bounds.left),top=Math.max(0,bounds.top);
    const right=Math.min(innerWidth,bounds.right),bottom=Math.min(innerHeight,bounds.bottom);
    if(document.hidden||right-left<120||bottom-top<80)throw Error("Bring the TradingView chart into view.");
    return {left,top,width:right-left,height:bottom-top,symbol:chartSymbol()};
  }
  async function start(){
    const global=await chrome.storage.local.get(["symbol"]);
    settings.symbol=global.symbol??"SPY";
    init=true;controlsFromSettings();draw();
    setInterval(()=>{if(!document.hidden)loadSnapshot();},snapshotRefreshMs);
    setInterval(draw,1000);
  }
  start().catch(()=>{body.append(el("div","Reload this TradingView tab to reconnect the extension.","error"));});
})();
