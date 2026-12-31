/* Archive is a display projection. No provider calls or execution messages. */
const overview=(()=>{
 const $=id=>document.getElementById(id),num=Number.isFinite;
 const esc=v=>String(v??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const tone=v=>v>0?'up':v<0?'down':'', price=v=>num(v)?v.toLocaleString('en-US',{maximumFractionDigits:2}):'—';
 const cash=v=>!num(v)?'—':(v<0?'−':v>0?'+':'')+'$'+(Math.abs(v)>=1e9?(Math.abs(v)/1e9).toFixed(2)+'B':Math.abs(v)>=1e6?(Math.abs(v)/1e6).toFixed(1)+'M':price(Math.abs(v)));
 const clock=new Intl.DateTimeFormat('en-GB',{timeZone:'America/New_York',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
 const time=t=>num(t)?clock.format(t):'—', line=(k,v,c='')=>'<div class="valueLine">'+esc(k)+'<b class="'+c+'">'+esc(v)+'</b></div>';
 let length=1,scope='',model='',identity='',chosen='',prev='',plotKey='',draw=()=>{},current;
 const wrap=(title,s)=>'<section class="card"><h2>'+esc(title)+'</h2>'+s+'</section>';
 function outlook(d) {
   const box=$('dailyOutlook'),p=d.outlook,live=d.status==='OPEN'&&d.mode==='Live';
   box.hidden=!p||!live;
   if(box.hidden){box.replaceChildren();return}
   const levels=(d.levels||[]).map(x=>x.price).filter(v=>num(v)&&v>0&&num(d.spot));
   const lo=Math.max(...levels.filter(v=>v<d.spot)),hi=Math.min(...levels.filter(v=>v>d.spot));
   const condition=(side,v)=>{
     if(p.direction===side && num(p.trigger)&&num(p.invalidation)&&['Ready','Triggered'].includes(p.state))
       return '5m close '+(side>0?'above ':'below ')+price(p.trigger)+' with flow · invalid back through '+price(p.invalidation);
     return num(v)?'Watch '+price(v)+' with aligned flow · invalid on failed hold':'No verified boundary';
   };
   const items=[['Daily Market Outlook', [d.session+' · '+d.time+' ET',p.bias,p.state,
      num(p.agreement)?p.agreement+'/2 agreement':'Agreement unavailable'].filter(Boolean).join(' · ')],
     ['A   /   Bullish',condition(1,hi)],
     ['B   /   Rotation',num(lo)&&num(hi)?price(lo)+' – '+price(hi)+' · invalid on sustained break':'Range unavailable'],
     ['C   /   Bearish',condition(-1,lo)]];
   const markup=items.map(([name,text])=>'<div><b>'+esc(name)+'</b>'+esc(text)+'</div>').join('');
   if(box.innerHTML!==markup)box.innerHTML=markup;
 }
 function cards(d,levels,events){
   outlook(d);
   const s=d.decision,w=d.evidence||{},r=events.at(-1),side=w.side,dir=side===1?'Bullish':side===-1?'Bearish':'Unresolved';
   const last=events.findLast(x=>x[6]!==r?.[6]||x[7]!==r?.[7]);
   const transition=last&&events[events.indexOf(last)+1];
   const e=w.ema?.['5m']?.direction,net=d.flow.at(-1)?.net,cv=d.delta?.points?.at(-1)?.value;
   const bias=s.status==='ENTER LONG'?1:s.status==='ENTER SHORT'?-1:side;
   const conf=[['EMA 9/21 · 5m',e],['VWAP',num(w.vwap)&&num(d.spot)?d.spot-w.vwap:null],['Options flow',net??w.flow],['CVD level',cv],['Δ acceleration',w.acceleration],['Cross-market',w.cross]];
   const checks=conf.map(([k,v])=>{
     const t=num(v)&&bias?v*bias:0;
     return '<span class="confirm"><b class="'+tone(t)+'">'+(t>0?'✓':t<0?'×':'—')+'</b> '+k+'</span>';
   }).join('');
   const status=d.mode==='Preview'?'Preview · '+s.status:d.mode==='Paused'?'PAUSED':d.status==='OPEN'?s.status:'Last · '+s.status;
   const frame=d.warningStrip?.structure;
   const past=d.warningStrip?.mode?.startsWith('Historical');
   const headline=frame?(past?'Last session · ':'')+frame.trend:'Awaiting trend';
   const text=wrap('Market Regime','<div class="direction '+tone(frame?.side)+'">'+esc(headline)+'</div>'+
      line('Session',frame?frame.phase+' · '+frame.at+' ET':'Waiting')+
      line('Fast pressure',dir,tone(side))+line('Volatility',s.regime)+line('3-bar persistence',price(w.persistence))+line('Compression',typeof w.compressed==='boolean'?(w.compressed?'Yes':'No'):'—')+
      '<small>'+esc(last?'Prior fast signal · '+last[7]+' · '+time(transition[0])+' ET':'Transition unavailable')+'</small>')+
    wrap('Signal Status','<div class="setupBox"><div><div class="direction '+tone(s.status==='ENTER LONG'?1:['ENTER SHORT','EXIT','AVOID'].includes(s.status)?-1:0)+'">'+esc(status)+'</div>'+esc(s.setup)+line('Entry score',num(s.score)?price(s.score)+'/100':'—')+'</div><div>'+checks+'</div></div><small>'+esc(s.reason)+'</small>')+
    wrap('Key Levels · '+d.ticker,levels.map(([k,v,c],i)=>'<button class="valueLine" data-guideprice="'+v+'" data-key="'+esc(k)+'" title="'+esc(k)+'"><span>'+esc(k)+'</span><b style="color:'+c+'">'+price(v)+'</b></button>').reduce((a,v,i)=>a+(i===5?'<details><summary>More levels</summary>':'')+v,'')+(levels.length>5?'</details>':'')+(levels.length?'':'Awaiting verified levels'))+
    wrap('Market Internals',line(num(net)?"Net flow · 5m":"Movement flow",cash(net??w.flow),tone(net??w.flow))+line((d.delta?.symbol||'Volume')+' delta',price(cv),tone(cv))+line('IV rank',num(d.ivRank)?price(100*d.ivRank)+'%':'—')+line('Dealer GEX',cash(d.gex),tone(d.gex))+'<small>'+esc(d.scope)+' · '+esc(d.session)+'</small>'+'<small>'+esc((d.delta?.source||'Delta unavailable')+' · Tradytics '+d.health.gamma.state+' '+(d.health.gamma.time||''))+'<br>VIX / breadth / A–D unavailable</small>');
   if(prev!==text){
     const open=$('overviewGrid').querySelector('details')?.open;
     $('overviewGrid').innerHTML=text;prev=text;
     if(open&&$('overviewGrid').querySelector('details'))$('overviewGrid').querySelector('details').open=true;
   }
   const summary=$('gammaBox').querySelector('label');
   summary.textContent='GEX / 1% · '+d.scope;
   summary.style.whiteSpace='normal';
   const watch=['SPX','SPY','QQQ'].map(k=>{
     const on=k===d.ticker,local=on&&!num(d.spot)?r:null;
     const q=on?(d.spot??local?.[19]):d.peers?.[k]?.price;
     return '<button data-watch="'+k+'" aria-pressed="'+on+'"><strong>'+k+'</strong><b>'+price(q)+'</b><small>'+esc(local?'Saved scan · '+time(local[0])+' ET':on?d.provider+' · '+(d.quoteTime||'—')+' ET':d.peers?.[k]?.stamp||'Open chart ↗')+'</small></button>';
   }).join('');
   if($('rail').lastWatch!==watch){
     $('rail').lastWatch=watch;
     $('rail').innerHTML=watch;
   }
 }
 function plot(rows,a,issue,events){
   const box=$('gxPlot'),canvas=document.createElement('canvas'),tip=document.createElement('output');
   tip.hidden=true;box.replaceChildren(canvas,tip);
   const steps=rows.map(x=>x[2]),values=rows.map(x=>x[3]),max=Math.max(1,...values),min=Math.min(-1,...values);
   const span=Math.max(max-min,1),hi=max+span*.08,lo=min-span*.08;
   let X,Y;
   draw=()=>{
     const W=box.clientWidth,H=box.clientHeight,dpr=Math.min(2,devicePixelRatio);
     if(!W||!H)return;
     canvas.width=W*dpr;canvas.height=H*dpr;
     const g=canvas.getContext('2d');g.scale(dpr,dpr);
     g.font='11px Arial';g.fillStyle='#9fb4ca';
     if(!rows.length){g.textAlign='center';g.fillText(issue||'No verified models for this session and scope',W/2,H/2,W-24);return}
     X=t=>64+(W-80)*(t-a.start)/(a.end-a.start);
     Y=v=>16+(H-44)*(hi-v)/(hi-lo);
     function stroke(x,y,u,v,c,w=1){
       g.beginPath();g.moveTo(x,y);g.lineTo(u,v);g.strokeStyle=c;g.lineWidth=w;g.stroke()
     }
     g.textAlign='right';
     for(let i=0;i<=4;i++){
       const v=max-i*(max-min)/4;
       stroke(64,Y(v),W-12,Y(v),'#1b3145');
       if(Math.abs(Y(v)-Y(0))>13)g.fillText(cash(v),59,Y(v)+4)
     }
     g.fillText('$0',59,Y(0)+3);
     g.textAlign='center';
     for(let t=a.start;t<=a.end;t+=(W<600?90:30)*60000){
       stroke(X(t),10,X(t),H-26,'#14283a');
       g.fillText(time(t).slice(0,5),Math.min(W-20,X(t)),H-8);
     }
     stroke(64,Y(0),W-12,Y(0),'#aec4d7',1.4);
     // Cash price uses its own normalized scale and actual decision time,
     // not the earlier gamma model timestamp. Break lines at missing minutes.
     const observed=events.filter(e=>num(e[19])&&num(e[24])&&e[24]<=e[0]&&e[0]-e[24]<60000);
     if(observed.length){
       const base=observed[0][19], moves=observed.map(e=>100*(e[19]/base-1));
       const pmin=Math.min(0,...moves),pmax=Math.max(0,...moves),span=Math.max(.001,pmax-pmin);
       const py=v=>16+(H-44)*(pmax-v)/span;
       for(let i=1;i<observed.length;i++){
         const p=observed[i-1],e=observed[i];
         if(e[24]-p[24]>90000||e[20]!==p[20])continue;
         stroke(X(p[0]),py(moves[i-1]),X(e[0]),py(moves[i]),'#78c7ff',1.4);
         if(p[6]!==e[6]){
           g.fillStyle='#e2c585';g.fillRect(X(e[0])-1,10,2,7);
         }
       }
       g.textAlign='left';g.fillStyle='#78c7ff';
       g.fillText('Cash % '+pmin.toFixed(2)+' to '+pmax.toFixed(2)+' (own scale) · gold: regime change',70,12,W-80);
     }
     rows.forEach((x,i)=>{
       const v=x[3],p=rows[i-1],xx=X(x[2]),y=Y(v),color=v<0?'#ff4360':'#38df87';
       const linked=p&&x[2]-p[2]<=330000&&!x.break;
       if(linked){
         const left=X(p[2]),py=Y(p[3]),pc=p[3]<0?'#ff4360':'#38df87';
         const grad=g.createLinearGradient(0,Y(0),0,py===Y(0)?py+1:py);
         grad.addColorStop(0,pc+'10');grad.addColorStop(1,pc+'55');
         g.fillStyle=grad;g.fillRect(left,Y(0),xx-left,py-Y(0));
         stroke(left,py,xx,py,pc,2);stroke(xx,py,xx,y,color,1.5)
       }
       g.beginPath();g.arc(xx,y,linked?2.5:3,0,2*Math.PI);g.fillStyle=color;g.fill();
       if(linked&&p[3]*v<0){g.strokeStyle='#ffcf61';g.lineWidth=2;g.stroke();g.fillStyle='#ffcf61';g.fillText(v>0?'↑':'↓',xx,y+(v>0?-8:16))}
     });
   };
   canvas.onpointermove=canvas.onpointerdown=e=>{
     if(!rows.length||!X)return;
     const i=steps.reduce((b,t,i)=>Math.abs(X(t)-e.offsetX)<Math.abs(X(steps[b])-e.offsetX)?i:b,0),x=rows[i];
     if(Math.abs(X(x[2])-e.offsetX)>18){tip.hidden=true;return}
     tip.hidden=false;tip.style.left=Math.max(0,Math.min(box.clientWidth-190,X(x[2])+5))+'px';
     tip.textContent='Model '+time(x[2])+' ET\n$'+x[3].toLocaleString('en-US',{maximumFractionDigits:8})+' / 1%\nReceipt '+time(x[4])+'\nFirst saved '+time(x[0])
   };
   canvas.onpointerleave=e=>{if(e.pointerType==='mouse')tip.hidden=true};
   draw();
 }
 // Fixed decision-time pairs, one sample per model. Underlying observations only.
 function response(events,conflicts){
   const samples=[[],[]],used=new Set();
   let end=-Infinity;
   for(let i=0;i<events.length;i++){
     const x=events[i],t=x[0],model=x[2];
     if(t<end||!num(model)||!num(x[3])||!num(x[4])||!x[20]||!num(x[19])||x[19]<=0||
        x[3]===0||used.has(model)||conflicts.has(model)||model>x[4]||x[4]>t||t-model>420000)continue;
     let y=x;
     for(let j=i+1;j<events.length&&y[0]<t+300000;j++){
       const z=events[j];
       if(z[0]-y[0]>90000||z[20]!==x[20]||!num(z[19])||z[19]<=0)break;
       y=z;
     }
     if(y[0]<t+300000||y[0]>t+315000)continue;
     samples[x[3]>0?0:1].push(Math.abs(y[19]/x[19]-1)*10000);
     used.add(model);end=y[0];
   }
   return samples.map((a,i)=>(i?'−GEX':'+GEX')+' · '+(a.length?(a.reduce((x,y)=>x+y,0)/a.length).toFixed(1)+' bp (n='+a.length+')':'—')).join('   /   ');
 }
 function update(){
   const {d,post,offline}=current,a=d.archive||{},dates=a.dates||[d.session],offset=a.offset||0;
   const key=[d.ticker,d.session,d.scope,offset].join('|');
   if(key!==identity){identity=key;scope=d.scope;model='';chosen='';length=Math.max(length,offset+1)}
   const initial=offset||!a.scopes?.includes(d.scope)?(a.scopes?.find(v=>v.startsWith('0 DTE'))||a.scopes?.[0]||d.scope):d.scope;
   const scopes=[...new Set([initial,...a.scopes||[]])];
   if(!scopes.includes(scope))scope=initial;
   const options=(id,items,val)=>{
     const select=$(id),html=items.map(([v,label])=>'<option value="'+esc(v)+'">'+esc(label)+'</option>').join('');
     if(select.lastMarkup!==html){select.innerHTML=html;select.lastMarkup=html}
     select.value=val;
   };

   options('gxScope',scopes.map(s=>[s,s]),scope);
   options('gxDay',dates.slice(0,length).map((day,i)=>[i,(i===1?'Prev · ':'')+day]),offset);
   $('gxRange').innerHTML=[1,2,5,20].map(n=>'<button data-window="'+n+'" aria-pressed="'+(n===length)+'">'+(n===2?'Prev':n+'D')+'</button>').join('');
   const scoped=(a.events||[]).filter(x=>x[1]===scope&&x[0]<=a.asof);
   const models=[...new Set(scoped.map(x=>x[23]).filter(Boolean))].sort();
   if(!models.includes(model))model=scoped.at(-1)?.[23]||models.at(-1)||'';
   options('gxModel',models.map(v=>[v,'Model '+v]),model);
   const all=scoped.filter(x=>x[23]===model);
   if(!all.some(x=>String(x[0])===chosen))chosen='';
   const cutoff=chosen?Number(chosen):a.asof,events=all.filter(x=>x[0]<=cutoff);
   options('gxAsOf',[['','Latest saved decision'],...all.map((x,i)=>[x[0],time(x[0])+' ET · '+(x[7]||'—')+' · '+x[10]+(i&&x[7]!==all[i-1][7]?' • transition':'')])],chosen);
   const last=events.at(-1),prior=events.at(-2);
   $('gxTitle').textContent='· '+d.ticker+' · '+(scope?.split(' · ')[0]||'Unverified')+(scope!==d.scope||offset?' · Archive':'');
   const map=new Map(),conflicts=new Set();let gap=false;
   for(const x of events){
     if(!num(x[2])||!num(x[3])||!num(x[4])||x[4]>cutoff||x[2]>x[4]){gap=true;continue}
     const old=map.get(x[2]);if(old&&old[3]===x[3])old[4]=Math.max(old[4],x[4]);
     if(old&&old[3]!==x[3])conflicts.add(x[2]);
     if(!old){const row=x.slice();row.break=gap;if(x[5]>cutoff)row[4]=null;map.set(x[2],row);gap=false}
   }
   // Do not merge an unversioned live model into an archived model series.
   $('gxEvent').textContent=last?[time(last[0])+' ET',last[6],last[7],last[8]===1?'Bullish':last[8]===-1?'Bearish':'Neutral',last[9],last[16]?'Compressed':'',last[17]?'Break '+last[17]:'',last[18]?'Sweep '+last[18]:'',last[10],last[11],last[13],...[['GEX',3],['Flow',14],['Est. CVD',15],['Cross-market proxy',21]].map(([label,i])=>i===3&&(conflicts.has(last[2])||conflicts.has(prior?.[2]))?'GEX unavailable (conflict)':label+' '+(i===3||i===14?cash:price)(last[i])+' (Δ '+(num(last[i])&&num(prior?.[i])?(i===3||i===14?cash:price)(last[i]-prior[i]):'—')+')')].filter(Boolean).join('  ·  '):'No saved movement records';
   const rows=[];
   let interrupted=false;
   for(const row of [...map.values()].sort((x,y)=>x[2]-y[2])){
     if(conflicts.has(row[2])){interrupted=true;continue}
     if(interrupted)row.break=true;
     rows.push(row);interrupted=false;
   }
   $('gxResponse').textContent='Mean absolute move · 5m to 5m15s after saved decision · '+response(events,conflicts)+' · Non-overlapping observations, one per model. No direction inferred.';
   const tag=JSON.stringify([key,scope,model,a.issue,rows.map(x=>[x[2],x[3],x[4],x.break]),events.map(x=>[x[0],x[19],x[6]])]);
   if(tag!==plotKey){plotKey=tag;plot(rows,a,a.issue||(d.mode==='Preview'?'Preview · journal disconnected':null),events)}
   const m=rows.at(-1),v=m?.[3],ts=m?.[2],age=m?Math.round((cutoff-ts)/1000):null;
   const history=offset||chosen||d.status!=='OPEN',stale=age>420;
   const diff=n=>{
     if(!m)return null;
     const target=ts-n*60000,ref=rows.findLast(x=>x[2]<=target&&target-x[2]<=90000);
     if(!ref)return null;
     const tail=rows.slice(rows.indexOf(ref));
     return tail.some((x,i)=>i&&(x.break||x[2]-tail[i-1][2]>420000))?null:v-ref[3];
   };
   const open=rows[0]?.[3],vals=rows.map(x=>x[3]);
   const stat=(k,z,format=cash)=>'<div>'+k+'<b class="'+(format===cash?tone(z):'')+'">'+esc(format(z))+'</b></div>';
   $('gxStats').innerHTML=stat(history?'Last saved':stale?'Stale model':'Net GEX',v)+stat('Updates',rows.length,price)+[5,15,30].map(n=>stat('Δ '+n+'m',diff(n))).join('')+stat('First saved',open)+stat('High',m?Math.max(...vals):null)+stat('Low',m?Math.min(...vals):null)+stat('Δ from first',num(open)?v-open:null)+stat('Model ET',ts,time)+stat('Receipt ET',m?.[4],time);
   const five=diff(5),direction=num(five)?(five===0?'Unchanged':five>0?'More positive':'More negative')+' over 5m. '+(Math.abs(v)>Math.abs(v-five)?'Magnitude grew.':Math.abs(v)<Math.abs(v-five)?'Magnitude fell.':''):'5m comparison unavailable.';
   $('gxInsight').innerHTML='<b>◇ GEX Insight</b>'+(!m?'No comparable model observation.':(v<0?'Negative gamma may amplify moves in either direction. ':v>0?'Positive gamma may favor pinning. ':'At zero. ')+direction);
   if(m&&last&&last[2]===ts&&(history||!stale)&&num(last[19])){
     const area=(last[22]||[]).filter(x=>num(x[1])).sort((x,y)=>Math.abs(x[1]-last[19])-Math.abs(y[1]-last[19]))[0];
     if(area){
       const dist=Math.abs(area[1]-last[19]);
       const approaching=num(prior?.[19])&&dist<Math.abs(area[1]-prior[19]);
       $('gxInsight').append(' '+(approaching?'Approaching ':'Nearest ')+area[0]+' '+price(area[1])+' · '+price(dist)+' pts.');
     }
     if(typeof last[16]==='boolean'&&v!==0)$('gxInsight').append(' '+(last[16]?(v<0?'Compression contrasts with expansion risk.':'Compression is consistent with pinning.'):'Structure: '+(last[7]||'unknown')+'.'));
   }
   if(!history&&stale)$('gxInsight').textContent='Stale model. Live interpretation withheld.';
   if(!m&&a.issue)$('gxInsight').textContent=a.issue;
   $('gxNote').textContent=[dates[offset],scope,model?'Model '+model:'Model unavailable','Tradytics · strike model · USD per 1% move',m?(chosen?(stale?'Stale at decision':'At decision'):history?'Historical':stale?'STALE':'Latest')+' · age '+age+'s · receipt age '+(num(m[4])?Math.round((cutoff-m[4])/1000)+'s':'—'):'Unavailable','Cash hours · saved steps only · ET · — missing · changes use nearest earlier model within 90s',conflicts.size?conflicts.size+' conflicts excluded':'',a.unidentified?a.unidentified+' unclassified':'',a.missing?a.missing+' missing or unverified':'',chosen?'As-of applies to GEX and history only':''].filter(Boolean).join('   •   ');
 }
 function send(action,args){
   const {d,post,offline}=current;
   if(action==='archive_day')return d.pickDay?.(args.offset);
   if(!offline)post('setComponentValue',{dataType:'json',value:{action,ticker:d.ticker,...args,request:Date.now()}})
 }
 $('rail').onclick=e=>{const symbol=e.target.closest('button')?.dataset.watch;if(symbol&&symbol!==current.d.ticker)send('watch_symbol',{symbol})};
 $('gxRange').onclick=e=>{const n=Number(e.target.dataset.window);if(!n)return;length=n;
    const offset=n===2?1:0;if((current.d.archive?.offset||0)!==offset)send('archive_day',{offset});else update()};
 $('gxDay').onchange=e=>send('archive_day',{offset:Number(e.target.value)});
 $('gxScope').onchange=e=>{scope=e.target.value;model='';chosen='';update()};
 $('gxModel').onchange=e=>{model=e.target.value;chosen='';update()};
 $('gxAsOf').onchange=e=>{chosen=e.target.value;update()};
 new ResizeObserver(()=>draw()).observe($('gxPlot'));
 let revision,previous;
 return (d,levels,post,offline)=>{current={d,post,offline};cards(d,levels,(d.archive?.events||[]).filter(x=>!d.archive.offset&&x[1]===d.scope&&x[0]<=d.archive.asof));const sig=[d.ticker,d.scope,d.session,d.status,d.mode,d.modelTime,d.modelReceipt,d.gex].join('|');if(d.archive!==previous||sig!==revision){previous=d.archive;revision=sig;update()}};
})();

