"use strict";
(()=>{
const $=id=>document.getElementById(id), origin="http://127.0.0.1:8776", token=location.hash.slice(1);
history.replaceState(null,"","/");
if(!/^[0-9a-f]{32}$/.test(token)||location.href!==origin+"/"||window!==top)throw Error("Session");
const title="QD Isolated Mock "+token.slice(0,12);
document.title=title;
let stopped=false,running=false,disconnect,sequence=0,active=false;
const records=[], used=new Set(), check=(ok,msg)=>{if(!ok)throw Error(msg)};
function halt(reason){
 if(stopped)return;
 stopped=true; if(active)terminal.stop();
 $("status").textContent="STOPPED • "+reason;
 if(disconnect)disconnect();
}
$("stop").addEventListener("pointerdown",()=>halt("Operator"),true);
window.addEventListener("keydown",e=>{if(e.key==="Escape")halt("Escape")},true);
window.addEventListener("blur",()=>{if(running)halt("Focus lost")});
const sleep=n=>new Promise(r=>setTimeout(r,n));
function context(){
 check(!stopped&&document.hasFocus()&&!document.hidden&&document.title===title&&location.href===origin+"/"&&window===top,"Focus or identity");
 check($("strict").checked&&!$("switch").checked&&!$("switch").indeterminate&&!$("switch").disabled&&$("fault").value==="none"&&$("behavior").value==="SELL TO CLOSE"&&!document.querySelector("form,iframe,dialog[open],[role=dialog]"),"Unsafe settings");
}
function inspect(s,stage,price){
 context();check(Date.now()<s.expires&&document.body.dataset.stage===stage&&$("signal-id").textContent===s.id&&$("request").textContent===s.code,"Stage or expiry");
 const vals={account:"MOCK-1",symbol:s.symbol,expiration:s.expiration,strike:String(s.strike),option_type:s.option_type,code:s.code,order_side:s.order_side,quantity:String(s.quantity),order_type:"LIMIT",limit:price};
 check(document.querySelectorAll("#ticket input").length===10,"Field count");
 for(const [k,v] of Object.entries(vals))check(document.querySelectorAll("#"+k).length===1&&$("ticket").contains($(k))&&$(k).value===(stage==="ready"?"":v),"Ticket "+k);
}
async function action(s,op,el,value=""){
 context();const r=el.getBoundingClientRect();
 check(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)===el&&!el.disabled,"Obscured");
 const res=await fetch("/step",{method:"POST",headers:{"X-QD":token,"Content-Type":"text/plain"},body:[++sequence,op,s.code,s.order_side==="BUY TO OPEN"?"Ask":"Bid",value,s.expires].join("|"),redirect:"error",signal:AbortSignal.timeout(3000)});
 check(res.ok&&await res.text()==="OK","Native input blocked");
}
async function run(s,sent){
 const start=performance.now();context();check(!used.has(s.id)&&document.body.dataset.stage==="idle","Duplicate or occupied");used.add(s.id);
 active=true;const buy=s.order_side==="BUY TO OPEN",col=buy?"ask":"bid",initial=(buy?s.reference_ask:s.reference_bid).toFixed(2),limit=s.limit_price.toFixed(2);
 const edit=initial!==limit;
 check(terminal.arm(s,crypto.randomUUID()).stage==="ready","Rejected signal");
 const hits=document.querySelectorAll('#chain button[data-code="'+s.code+'"][data-column="'+col+'"]');
 check(hits.length===1&&hits[0].dataset.target==="yes"&&hits[0].textContent===initial,"Quote mismatch");
 inspect(s,"ready","");const target=performance.now();
 await action(s,"QUOTE",hits[0]);if(edit){inspect(s,"draft",initial);
 const l=$("limit");check(l.dataset.code===s.code&&!l.readOnly,"Limit disabled");
 await action(s,"FIELD",l);inspect(s,"draft",initial);
 check(document.activeElement===l&&l.dataset.selected==="yes"&&l.selectionStart===0&&l.selectionEnd===initial.length,"Not selected");
 await action(s,"PRICE",l,limit);inspect(s,"draft",limit);
 check(document.activeElement===l&&l.dataset.focused==="yes","Lost field");
 await action(s,"BLUR",l);}inspect(s,"verified",limit);
 const snap=terminal.snapshot(), end=performance.now(),now=Date.now();
 check(snap.strict&&snap.submissions===0&&snap.events.every(e=>e.trusted)&&snap.events.filter(e=>e.target===col&&e.name==="click").length===1&&snap.events.some(e=>e.target===col&&e.name==="pointerdown")&&(!edit||["pointerdown","keydown","input","change"].every(n=>snap.events.some(e=>e.target==="limit"&&e.name===n))),"Event proof");
 records.push([s.source,s.code,col,initial,limit,s.quantity,s.created,sent||"",s.received,now,sent?sent-s.created:"",sent?s.received-sent:"",(target-start).toFixed(3),(end-target).toFixed(3),now-s.received,now-s.created,edit?"VERIFIED":"VERIFIED_UNCHANGED"]);
 active=false;$("status").textContent=records.length+" verified • "+(now-s.created)+" ms";
}
function begin(){
 check(!running&&!stopped,"Busy");running=true;
 for(const id of ["buy","sell","batch","observe"])$(id).disabled=true;
 $("stop").disabled=false;
}
async function demos(n,offset){
 try{begin();
 for(let j=0;j<n;j++){
  context();if(j){terminal.reset();await sleep(60)}
  const i=j+offset,root=["SPY","QQQ","SPX","SPXW"][Math.floor(i/4)%4],right=i%4<2?"CALL":"PUT";
  const s=QDPadIntent.demo({symbol:root,expiration:new Date(Date.now()+604800000).toISOString().slice(0,10),strike:{SPY:722,QQQ:620,SPX:7000,SPXW:7000}[root],option_type:right,order_side:i%2?"SELL TO CLOSE":"BUY TO OPEN",quantity:1,limit_price:n===1?1.20:(110+i%10)/100});
  await run({...s,reference_bid:right==="CALL"?1.23:2.07,reference_ask:right==="CALL"?1.26:2.10});
 }
 running=false;
 }catch(e){halt(e.message)}
}
$("buy").onclick=()=>demos(1,0);$("sell").onclick=()=>demos(1,1);$("batch").onclick=()=>demos(300,0);
$("observe").onclick=()=>{
 try{begin();context();let key=$("key").value;$("key").value="";
 check(/^[A-Za-z0-9+/]{43}=$/.test(key),"Pair locally");
 let baseline=null,claimed=false;
 disconnect=observeMock(key,(state,at)=>{
 try{
 check(QDPadIntent.observer(state)&&Array.isArray(state.seen),"Observer unavailable");
 if(baseline===null){baseline=state.seq;$("status").textContent="Waiting for one fresh paper LIMIT";return}
 if(claimed)return;
 const fresh=state.seen.filter(x=>x.seq>baseline);
 if(!fresh.length)return;check(fresh.length===1,"Multiple signals");
 const raw=fresh[0],s=QDPadIntent.paper(raw,state,at);claimed=true;
 run(s,raw._sent).then(()=>{running=false;disconnect()}).catch(e=>halt(e.message));
 }catch(e){halt(e.message)}
 },()=>{if(running)halt("Gateway disconnected")});
 setTimeout(()=>{if(running&&!claimed)halt("Observer timeout")},120000);
 }catch(e){halt(e.message)}
};
$("export").onclick=()=>{
 const csv=["source,code,column,quote,limit,qty,created_ms,sent_ms,received_ms,verified_ms,publication_ms,delivery_ms,match_ms,input_readback_ms,receipt_to_verified_ms,created_to_verified_ms,result",...records.map(r=>r.join(","))];
 if(stopped)csv.push(",".repeat(16)+"STOPPED");
 const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([csv.join("\r\n")],{type:"text/csv"}));a.download="QD-Chrome-"+Date.now()+".csv";a.click();
};
$("status").textContent="Local mock ready";
})();
