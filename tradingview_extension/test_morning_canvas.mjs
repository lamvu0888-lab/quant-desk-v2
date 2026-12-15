import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const code=readFileSync(new URL("./morning_canvas.js",import.meta.url),"utf8");
const now="2026-12-15T02:00:00.000Z"; // Still Dec 14 in New York.
const labels={"5":"5 minutes","10":"10 minutes","15":"15 minutes","60":"1 hour","120":"2 hours","240":"4 hours","1D":"1 day"};
const symbol="SPREADEX:SPX";
const packet={type:"QD_MORNING_CAPTURE",symbol,interval:"5",session:"2026-12-14"};
const sender={id:"test",url:"chrome-extension://test/background.js"};
const fakeJpeg="data:image/jpeg;base64,/9j/2Q==";

function rect(left,top,width,height) {
  return {left,top,width,height,right:left+width,bottom:top+height};
}
function node(box,attrs={}) {
  return {box,attrs,isConnected:true,innerText:"",getAttribute:k=>attrs[k]??null,
    getBoundingClientRect(){return this.box;},getClientRects(){return [this.box];},
    closest(){return null;},matches(){return false;},querySelectorAll(){return [];}};
}
// Model a panel with two high-DPI paint layers, indicator strip, axes and an unrelated sidebar.
function region(name,box) {
  const el=node(box);
  el.canvases=[0,1].map(i=>Object.assign(node(box),{name:name+i,width:box.width*2,height:box.height*2}));
  el.querySelectorAll=q=>q===":scope > canvas" ? el.canvases : [];
  return el;
}
const cache=new Map();
function pixels(w,h,kind) {
  const key=[w,h,kind].join("-");
  if(cache.has(key))return cache.get(key);
  const data=new Uint8ClampedArray(w*h*4);
  const point=(i,j,r,g,b)=>data.set([r,g,b,255],(j*w+i)*4);
  for(let i=0;i<w;i++) for(let j=0;j<h;j++)
    point(i,j,...((kind!=="blank" && (i%90===0 || j%55===0))?[40,44,54]:[19,23,34]));
  if(kind==="candle") {
    for(let i=9;i<w-12;i+=10){
      const y=Math.round(h*(.5+.22*Math.sin(i/90)+.1*Math.cos(i/23)));
      const rising=i%30!==9, ink=rising?[8,153,129]:[242,54,69];
      for(let j=y-12;j<y+13;j++) {
        point(i,j,...ink);
        if(Math.abs(j-y)<7)for(let d=-3;d<=3;d++)point(i+d,j,...ink);
      }
    }
  }
  if(kind==="price"||kind==="time"){
    for(let y=6;y<h-7;y+=45)for(let x=5;x<w-21;x+=72)
      for(let d=0;d<20;d+=4)for(let j=0;j<7;j++)point(x+d,y+j,208,208,208);
  }
  cache.set(key,{data});
  return {data};
}

function fixture({source=symbol,interval="5",onSettle=()=>{}}={}) {
  const state={sent:[],quality:[],clicked:0};
  const main=region("plot",rect(75,55,1030,520));
  const lower=region("indicator",rect(75,575,1030,100));
  const price=region("price",rect(1105,55,80,520));
  const time=region("time",rect(75,675,1030,28));
  time.querySelectorAll=q=>q.includes(":scope > div > canvas") ? time.canvases : [];
  const sidebar=region("account",rect(1185,55,95,650));
  const chart=node(rect(75,55,1110,648),{"aria-label":"Chart for "+source+", "+labels[interval]});
  const header=node(rect(0,0,1100,54));
  const option=node(rect(310,4,40,40),{"data-value":interval,"aria-label":labels[interval]});
  option.click=()=>state.clicked++;
  header.querySelectorAll=()=>state.options || [];
  const regions={".chart-gui-wrapper":[main,lower],".price-axis":[price],".time-axis":[time]};
  chart.contains=el=>el===main;
  chart.querySelectorAll=q=>regions[q] || (q.includes('aria-busy') && state.loading ? [chart] : []);
  const draw={
    fillRect(){},
    drawImage(layer){
      state.sent.push(layer.name);
      this.kind=layer.name.slice(0,-1);
    },
    getImageData(x,y,w,h){
      if(state.taint)throw Object.assign(new Error("Private detail"),{name:"SecurityError"});
      return pixels(w,h,typeof state[this.kind]==="string" ? state[this.kind] : (this.kind==="plot"?"candle":this.kind));
    }
  };
  const result={getContext:()=>draw,toDataURL(mime,q){
    assert.equal(mime,"image/jpeg");state.quality.push(q);
    if(state.badMime)return "data:image/png;base64,abcd";
    return q>(state.qualityLimit??1) ? fakeJpeg+"X".repeat(300000) : fakeJpeg;
  }};
  const document={visibilityState:"visible",title:"SPX",readyState:"complete",
    querySelectorAll:q=>q.startsWith('[aria-label^="Chart for') ? state.charts :
      q==='canvas' ? sidebar.canvases : [],
    querySelector:q=>q==="#header-toolbar-intervals" ? header : null,
    createElement:tag=>{assert.equal(tag,"canvas");return result;}};
  const location={href:"https://www.tradingview.com/chart/?symbol="+encodeURIComponent(source)+"&interval="+interval+"&qd_morning=1"};
  const window={};window.top=window;
  const runtime={id:"test",getURL:path=>"chrome-extension://test/"+path,
    onMessage:{addListener:handler=>state.handle=handler}};
  const env={chrome:{runtime},document,location,window,innerWidth:1280,innerHeight:840,
    getComputedStyle:el=>({display:"block",opacity:1,visibility:el.hidden?"hidden":"visible"}),
    URL,Date:class extends Date {constructor(){super(now);}},
    setTimeout:resolve=>{onSettle(state);queueMicrotask(resolve);}};
  Object.assign(state,{env,chart,main,price,time,option,regions,charts:[chart],result,document,location,
    ask:(fields={},from=sender)=>new Promise(resolve=>state.handle({...packet,symbol:source,interval,...fields},from,resolve))});
  vm.runInNewContext(code,env);
  return state;
}

for(const source of ["SPREADEX:SPX","AMEX:SPY","NASDAQ:QQQ"]) for(const interval of Object.keys(labels)){
  const f=fixture({source,interval});
  const response=await f.ask();
  assert.equal(response.ok,true,JSON.stringify(response));
  assert.equal(response.image,fakeJpeg);
  assert.equal(response.source,source);
  assert.equal(response.capturedAt,now);
  assert.deepEqual(f.sent,["plot0","plot1","price0","price1","time0","time1"]);
  assert.equal(f.result.width,960); assert.equal(f.result.height,540);
  assert.equal(f.clicked,0);
}
async function refused(f,reason,fields={},from=sender){
  const response=await f.ask(fields,from);
  assert.deepEqual({...response},{ok:false,reason});
  assert(!JSON.stringify(response).includes("Private"));
}
for (const source of ["AMEX:SPY","NASDAQ:QQQ","SPREADEX:SPX"]) {
  const f=fixture({source});
  const [venue,ticker]=source.split(":");
  f.chart.attrs["aria-label"]="Chart for BATS:"+ticker+", 5 minutes";
  await refused(f,"identity");
  const btn=node(rect(1,2,80,15),{"aria-label":"Data updates once per second · "+venue+" by Cboe One"});
  f.regions['button[aria-label]']=[btn];
  if (ticker==="SPX") await refused(f,"identity");
  else {
    const result=await f.ask();
    assert.equal(result.source,"BATS:"+ticker);
    f.chart.attrs["aria-label"]="Chart for BATS:SPX, 5 minutes";
    await refused(f,"identity");
  }
}
for(const fields of [{symbol:"CBOE:SPX"},{symbol:"AMEX:SPY"},{interval:"1"},{interval:"60"},{session:"2026-12-15"}])
  await refused(fixture(),"invalid_request",fields);
for(const from of [{id:"other"},{...sender,tab:{}},{...sender,url:"chrome-extension://test/popup.html"}])
  await refused(fixture(),"invalid_request",{},from);
for(const [change,reason] of [
  [f=>f.env.window.top={},"invalid_request"],
  [f=>f.location.href=f.location.href.replace("www.","other."),"invalid_request"],
  [f=>f.location.href=f.location.href.replace("qd_morning=1",""),"invalid_request"],
  [f=>f.location.href+="&symbol=SPY","invalid_request"],
  [f=>f.document.visibilityState="hidden","hidden"],
  [f=>f.document.title="Too many requests","blocked"],
  [f=>f.charts.push(f.chart),"layout"],
  [f=>f.chart.attrs["aria-label"]="Chart for SPX, 5 minutes","identity"],
  [f=>f.chart.attrs["aria-label"]="Chart for CBOE:SPX, 5 minutes","identity"],
  [f=>f.chart.attrs["aria-label"]="Chart for SPREADEX:SPX2, 5 minutes","identity"],
  [f=>f.chart.attrs["aria-label"]="Chart for SPREADEX:SPX, 5M","interval"],
  [f=>f.chart.attrs["aria-label"]="Chart for SPREADEX:SPX, 1 hour","interval"],
  [f=>f.main.canvases=[],"not_ready"],
  [f=>f.time.hidden=true,"layout"],
  [f=>f.loading=true,"not_ready"],
  [f=>f.regions[".price-axis"]=[],"layout"],
  [f=>f.main.box=rect(-100,15,1000,200),"layout"]
]){
  const f=fixture(); change(f); await refused(f,reason);
  assert.equal(f.sent.length,0);
}
for(const change of [f=>f.chart.attrs["aria-label"]="Chart for AMEX:SPY, 5 minutes",f=>f.main.canvases.pop()]){
  const f=fixture({onSettle:change});
  assert.equal((await f.ask()).ok,false);
  assert.equal(f.sent.length,0);
}
for(const [settings,reason] of [
  [{taint:true},"tainted"],[{badMime:true},"encode"],[{qualityLimit:0},"too_large"],
  [{plot:"blank"},"empty"],[{plot:"grid"},"empty"],[{time:"blank"},"empty"],[{price:"blank"},"empty"]
]){
  const f=fixture();Object.assign(f,settings);await refused(f,reason);
}
{
  const f=fixture();f.qualityLimit=.65;
  assert((await f.ask()).ok);
  assert.deepEqual(f.quality,[.86,.74,.62]);
}
{
  const f=fixture();
  f.chart.attrs["aria-label"]="Chart for SPREADEX:SPX, 4 hours";
  f.options=[f.option];
  await refused(f,"interval");
  await refused(f,"interval");
  assert.equal(f.clicked,1);
  f.chart.attrs["aria-label"]="Chart for SPREADEX:SPX, 5 minutes";
  assert((await f.ask()).ok);
}
{
  const f=fixture();
  f.options=[f.option];
  f.chart.attrs["aria-label"]="Chart for CBOE:SPX, 4 hours";
  await refused(f,"identity");
  assert.equal(f.clicked,0);
  assert.equal(f.handle({type:"UNRELATED"},sender,()=>assert.fail()),undefined);
}
console.log("Morning chart validation passed for 21 views, navigation, identity, interval, layout, pixels and encoding failures.");
