/* Session-only chart. All coordinates use minutes from the exchange open.
   Never fill an absent minute or attach an option price to the cash axis. */
function createChart({ $, num, fmt, money, sign, icon, notify, bubbles }) {
  const zone = $('plot'), svg = $('drawing'), pointer = $('pointer');
  const colors = {up:'#41d6ac', down:'#fc7081', grid:'#202a36', muted:'#94a6bc',
                  fast:'#6ca9ff', slow:'#f4bf63', vwap:'#b29aff'};
  const minutes = time => Number(time.slice(0,2))*60 + Number(time.slice(3,5));
  const clock = at => [Math.floor(at/60),at%60].map(x=>String(x).padStart(2,'0')).join(':');
  const clamp = (n, a, b) => Math.max(a, Math.min(b,n));
  const clean = value => Math.round(value*100)/100;
  let data, open, span, bars, flows, scope, state, active, geometry, hover, drag, renderId;
  const settings = {period:1, line:false, fast:true, slow:true, vwap:true, cumulative:false};
  const path = (d, color, width=1, dashed=false) =>
    `<path d="${d}" fill="none" stroke="${color}" stroke-width="${width}" ${dashed?'stroke-dasharray="4 4"':''}/>`;
  const rect = (x,y,w,h,color,extra="") =>
    `<rect x="${clean(x)}" y="${clean(y)}" width="${clean(w)}" height="${clean(h)}" fill="${color}" ${extra}/>`;
  const line = (x,y,a,b,color,dashed=false) => path(`M${clean(x)} ${clean(y)}L${clean(a)} ${clean(b)}`,color,1,dashed);
  const text = (x,y,value,color=colors.muted,anchor="middle") =>
    `<text x="${clean(x)}" y="${clean(y)}" fill="${color}" text-anchor="${anchor}">${value}</text>`;
  function makeBars() {
    const p=settings.period;
    let next=0, total=0, value=0, available=true;
    const source=new Map();
    for (const c of data.candles) {
      const t=minutes(c.time)-open;
      if(t!==next || !num(c.volume) || (c.volume>0 && !num(c.vwap))) available=false;
      if(available){total+=c.volume;value+=(c.vwap||0)*c.volume;}
      source.set(t,{...c,vwap:available && total>0 ? value/total : null});
      next=t+1;
    }
    bars=[];
    let last=null;
    for(let t=0;t+p<=span;t+=p) {
      const group=Array.from({length:p},(_,i)=>source.get(t+i));
      if(group.some(c=>!c)){last=null; continue;}
      const end=group.at(-1);
      const b={t, open:group[0].open, close:end.close, vwap:end.vwap,
        high:Math.max(...group.map(c=>c.high)),low:Math.min(...group.map(c=>c.low)),
        volume:group.every(c=>num(c.volume))?group.reduce((s,c)=>s+c.volume,0):null};
      // EMAs restart at gaps and need a complete seeding window.
      b.count=(last?.count||0)+1;
      for(const [key,n] of [['fast',9],['slow',21]]) {
        if(b.count===n) b[key]=(bars.slice(1-n).reduce((sum,c)=>sum+c.close,0)+b.close)/n;
        if(b.count>n) b[key]=last[key]+2/(n+1)*(b.close-last[key]);
      }
      bars.push(b);last=b;
    }
  }
  function setData(snapshot, reset, pick) {
    const previousSpan=span;
    data=snapshot;
    open=minutes(data.opened);
    let total=0;
    flows=data.flow.map(f=>({t:minutes(f.time)-open,net:f.net,total:total+=f.net}));
    span=Math.max(1, ...data.candles.map(c=>minutes(c.time)-open+1), flows.at(-1)?.t||0,
      ...data.prints.map(r=>minutes(r.time)-open+(r.time.endsWith(':00')?0:1)));
    const key=[data.ticker,data.provider,data.session,data.mode,data.scope].join('/');
    if(scope!==key || reset) {
      state={size:null,offset:0}; scope=key; hover=null; drag=null;
    } else if(state.size && state.offset) {
      // Keep the viewed time range fixed while reading an earlier move.
      state.offset=clamp(state.offset+span-previousSpan,0,Math.max(0,span-state.size));
    }
    active=pick;
    makeBars(); draw();
  }
  function windowBounds() {
    const width=Math.min(Math.max(16,settings.period*7,span),state.size??Infinity);
    const end=Math.max(width,span-state.offset);
    return [end-width,end];
  }
  function zoom(amount, pivot=1) {
    const [a,b]=windowBounds();
    const width=clamp(Math.round((b-a)*amount),Math.max(16,settings.period*7),Math.max(16,settings.period*7,span));
    const right=clamp(Math.round(a+(b-a)*pivot+width*(1-pivot)),width,Math.max(span,width));
    state={size:width>=span ? null:width,offset:Math.max(0,span-right)};
    hover=null;draw();
  }
  function fit(){state={size:null,offset:0};hover=null;draw();}
  function selection(pick) {
    active=pick;
    if(active?.time){
      const t=minutes(active.time)-open;
      const [a,b]=windowBounds();
      if(t<a||t>=b)state.offset=clamp(Math.round(span-t-(b-a)*.5),0,Math.max(0,span-b+a));
    }
    hover=null;draw();
  }
  function readout(b, end) {
    const caption={O:b?.open,H:b?.high,L:b?.low,C:b?.close};
    $('ohlc').innerHTML=Object.entries(caption).map(([k,v])=>`<span>${k} <b>${fmt(v)}</b></span>`).join('');
    const f=flows.findLast(r=>r.t<=end && end-r.t<5);
    const value=settings.cumulative ? f?.total : f?.net;
    $('binValue').textContent=money(value,true);
    $('binValue').className=sign(value);
    $('binValue').title=f ? `Through ${clock(open+f.t)} ET`:'No matching completed interval';
  }
  function controls(){
    for(const b of document.querySelectorAll('[data-period]'))b.setAttribute('aria-pressed',+b.dataset.period===settings.period);
    for(const b of document.querySelectorAll('[data-study]')){
      const key=b.dataset.study, valid=bars.some(r=>num(r[key]));
      b.setAttribute('aria-pressed',settings[key]&&valid);b.disabled=!valid;
      b.title=valid ? `Toggle ${b.textContent} · session only` : key==='vwap'?'Requires contiguous minute VWAP and volume':'Needs more consecutive bars';
    }
    $('chartStyle').innerHTML=icon(settings.line?'candle':'line');
    $('chartStyle').setAttribute('aria-label',settings.line?'Switch to candles':'Switch to line chart');
    $('flowMode').innerHTML=(settings.cumulative?'Cumulative':'5m')+icon('swap');
    $('flowMode').setAttribute('aria-label',settings.cumulative?'Use five-minute premium':'Use cumulative premium');
    $('flowMode').disabled=!flows.length;
    const [a,b]=windowBounds();
    document.querySelector('[data-action="out"]').disabled=!state.size;
    document.querySelector('[data-action="in"]').disabled=b-a<=Math.max(16,settings.period*7);
    $('chartTime').textContent=`${clock(a+open)} – ${clock(Math.min(span,b)+open)} ET`;
  }
  function draw(){
    if(!data)return;
    const w=zone.clientWidth,h=zone.clientHeight;
    if(w<80||h<100)return;
    controls();
    const [a,b]=windowBounds(),p=settings.period;
    const visible=bars.filter(c=>c.t+p>a && c.t<b);
    const subset=flows.filter(f=>f.t>a && f.t<=b);
    const left=w<500?10:15,right=w-(data.spot>=1000?81:70);
    const x=t=>left+(right-left)*(t-a)/(b-a);
    const dx=(right-left)/(b-a), px=t=>x(t+p/2);
    const tight=h<280;
    const top=11,divider=Math.floor(h*(h<168 ? .58 : tight ? .62 : .68)),floor=h-(tight?19:24);
    const vol=visible.some(c=>num(c.volume)&&c.volume>0),bottom=divider-(vol?Math.floor(h*.117):11);
    const extrema=visible.flatMap(c=>[c.high,c.low]);
    const atEnd=b>=span;
    if(atEnd && num(data.spot) && visible.length) extrema.push(data.spot);
    const pinned=active?.price;
    if(num(pinned) && visible.length)extrema.push(pinned);
    const low=extrema.length?Math.min(...extrema):0,high=extrema.length?Math.max(...extrema):1;
    const pad=Math.max((high-low)*.07,high*.0001,.005);
    const y=v=>top+(high+pad-v)/(high-low+pad*2)*(bottom-top);
    const last=visible.at(-1);
    const price=atEnd&&num(data.spot) ? data.spot:last?.close;
    const priceHue=price>=last?.open ? colors.up:colors.down;
    const bodyWidth=clamp(dx*p*.69,1,21);
    const maxVol=Math.max(1,...visible.map(c=>c.volume||0));
    const ticks=[1,2,3,5,10,15,20,30,60,90,120].find(step=>step*dx>(w<500?52:83))||120;
    const markup=[`<defs><clipPath id="cut"><rect x="${left}" width="${right-left}" y="0" height="${divider}"/></clipPath>
      <linearGradient id="fog" x2="0" y2="1"><stop stop-color="${colors.up}" stop-opacity=".18"/><stop offset="1" stop-color="${colors.up}" stop-opacity=".01"/></linearGradient></defs>`];
    for(let t=Math.ceil(a/ticks)*ticks;t<=b;t+=ticks){
      const at=x(t);
      markup.push(line(at,top,at,floor,colors.grid));
      if(at>=left-1&&at<=right) markup.push(text(Math.max(20,at),h-7,clock(t+open)));
    }
    const count=clamp(Math.floor((bottom-top)/(tight?26:34)),2,10);
    for(let i=0;i<=count;i++){
      const v=low+(high-low)*i/count,at=y(v);
      markup.push(line(left,at,right,at,colors.grid));
      if(visible.length && Math.abs(at-y(price))>15 && high!==low)markup.push(text(w-9,at+3.5,fmt(v),colors.muted,'end'));
    }
    markup.push(`<g clip-path="url(#cut)">`);
    const curve=key=>{
      let previous=-2*p;
      return visible.map(c=>{
        if(!num(c[key]))return '';
        const cmd=previous+p===c.t?'L':'M';previous=c.t;
        return cmd+clean(px(c.t))+' '+clean(y(c[key]));
      }).join('');
    };
    if(settings.line && visible.length) {
      const d=curve('close');
      if(!d.slice(1).includes('M'))markup.push(`<path d="${d}L${px(last.t)} ${bottom}L${px(visible[0].t)} ${bottom}Z" fill="url(#fog)"/>`);
      markup.push(path(d,colors.up,1.8));
    }
    for(const c of visible){
      const cx=px(c.t),color=c.close>=c.open?colors.up:colors.down;
      if(!settings.line){
        markup.push(line(cx,y(c.high),cx,y(c.low),color),
          rect(cx-bodyWidth/2,Math.min(y(c.open),y(c.close)),bodyWidth,Math.max(1,Math.abs(y(c.open)-y(c.close))),color));
      }
      if(c.volume>0){
        const vh=(divider-bottom-5)*c.volume/maxVol;
        markup.push(rect(cx-bodyWidth/2,divider-3-vh,bodyWidth,vh,color,'opacity=".47"'));
      }
    }
    for(const key of ['vwap','slow','fast'])if(settings[key])markup.push(path(curve(key),colors[key],1.6,key==='vwap'));
    if(visible.length) {
      if(!num(pinned) && num(data.flip) && data.flip>low && data.flip<high && Math.abs(y(data.flip)-y(price))>22) {
        const at=y(data.flip);
        markup.push(line(left,at,right,at,colors.vwap,true),rect(left,at-9,51,18,'#26233d','rx="3"'),text(left+25,at+3.5,'Flip',colors.vwap));
      }
      if(num(pinned)){
        const at=y(pinned);
        markup.push(line(left,at,right,at,'#efc077',true),rect(left,at-9,73,18,'#41331d','rx="3"'),text(left+36,at+3.5,fmt(pinned),'#fdd687'));
      }
      markup.push(line(left,y(price),right,y(price),priceHue,true));
    }
    markup.push('</g>');
    if(visible.length){
      markup.push(rect(right,y(price)-10,w-right-4,20,priceHue,'rx="3"'),text((right+w-4)/2,y(price)+3.7,fmt(price),'#07131c'));
    }
    const time=active?.time;
    if(time){
      const t=minutes(time)-open+Number(time.slice(6))/60;
      if(t>=a && t<=b){
        markup.push(line(x(t),top,x(t),floor,'#edc478',true));
        if(num(pinned)&&visible.length)markup.push(`<circle cx="${x(t)}" cy="${y(pinned)}" r="5" fill="#f7bf62" stroke="#10161f" stroke-width="2"/>`);
      }
    }
    markup.push(line(0,divider,w,divider,'#293340'));
    zone.querySelector('.flowLabel').style.top=(divider+(tight?2:5))+'px';
    const v=f=>settings.cumulative?f.total:f.net;
    const values=subset.map(v);
    const max=Math.max(0,...values),min=Math.min(0,...values);
    const ft=divider+(tight?22:28), range=max-min;
    const fy=value=>range?ft+(floor-ft)*(max-value)/range:(ft+floor)/2;
    const zero=fy(0);
    markup.push(line(left,zero,right,zero,'#455164'));
    if(subset.length){
      if(floor-ft>=40 && zero-ft>14 && floor-zero>14)markup.push(text(w-9,zero+3.5,'0',colors.muted,'end'));
      markup.push(text(w-9,ft+4,money(max),colors.muted,'end'));
      if(floor-ft>=18 && range)markup.push(text(w-9,floor+2,money(min),colors.muted,'end'));
      for(const f of subset){
        const x0=x(Math.max(a,f.t-5)),x1=x(f.t);
        const fw=Math.max(.9,(x1-x0)*.75);
        markup.push(rect((x1+x0-fw)/2,Math.min(zero,fy(v(f))),fw,Math.max(.6,Math.abs(zero-fy(v(f)))),v(f)>=0?colors.up:colors.down,'opacity=".78" rx="1"'));
      }
    }
    svg.innerHTML=markup.join('');
    bubbles.draw({data,open,a,b,x,y,top,bottom,left,right,visible,period:p,active});
    $('noBars').hidden=visible.length>0;
    $('noBars').textContent=bars.length?'No completed candles in view':data.candles.length?'Waiting for a complete interval':data.health.bars.detail;
    $('noFlow').hidden=subset.length>0;
    $('noFlow').textContent='No completed 5m intervals in view';
    geometry={a,b,w,h,left,right,top,bottom,x,y,dx,px,visible,low,high,pad};
    inspect();
  }
  function inspect() {
    if(!geometry)return;
    const {a,b,w,h,left,right,top,bottom,x,y,dx,px,visible,low,high,pad}=geometry;
    const t=hover?.t;
    const c=visible.find(r=>r.t===t);
    pointer.replaceChildren();
    if(!c){readout(visible.at(-1),b);return;}
    const cx=px(t),cy=clamp(hover.cy??y(c.close),top,bottom);
    const price=high+pad-(cy-top)/(bottom-top)*(high-low+2*pad);
    const tooltipX=clamp(cx,32,right-5);
    const dots=Object.keys(settings).filter(k=>settings[k]&&num(c[k])&&y(c[k])>=top&&y(c[k])<=bottom)
      .map(k=>`<circle cx="${cx}" cy="${y(c[k])}" r="3.4" fill="${colors[k]}" stroke="#10161f" stroke-width="1.4"/>`).join('');
    pointer.innerHTML=`<svg>${line(cx,top,cx,h-22,'#9eafc6',true)}${line(left,cy,right,cy,'#9eafc6',true)}
        ${rect(right,cy-10,w-right-4,20,'#344358','rx="3"')}${text((right+w-4)/2,cy+4,fmt(price),'#fff')}
        ${rect(tooltipX-30,h-21,60,20,'#344358','rx="3"')}${text(tooltipX,h-7,clock(t+open),'#fff')}${dots}</svg>`;
    readout(c,t+settings.period);
  }
  function inspectEvent(e){
    const {left,dx,a,top,bottom}=geometry;
    const box=zone.getBoundingClientRect();
    const t=Math.floor((a+(e.clientX-box.left-left)/dx)/settings.period)*settings.period;
    const cy=e.clientY-box.top;
    hover={t,cy:cy>=top&&cy<=bottom ? cy:null};
    inspect();
  }
  zone.addEventListener('pointermove',e=>{
    if(!geometry)return;
    if(!drag && e.target.closest('[data-bubble]')){hover=null;inspect();return;}
    if(drag && state.size){
      const amount=Math.round((e.clientX-drag.x)/geometry.dx);
      state.offset=clamp(drag.offset+amount,0,Math.max(0,span-state.size));hover=null;
      cancelAnimationFrame(renderId);renderId=requestAnimationFrame(draw);return;
    }
    if(e.pointerType!=='touch'||drag)inspectEvent(e);
  });
  zone.addEventListener('pointerdown',e=>{
    if(!geometry||e.target.closest('button')||e.button!==0)return;
    zone.setPointerCapture(e.pointerId);
    drag={x:e.clientX,offset:state.offset};inspectEvent(e);
  });
  for(const event of ['pointerup','pointercancel','lostpointercapture'])zone.addEventListener(event,()=>{drag=null;});
  zone.addEventListener('pointerleave',e=>{if(!drag&&e.pointerType!=='touch'){hover=null;inspect();}});
  zone.addEventListener('dblclick',e=>{if(!e.target.closest('button'))fit();});
  zone.addEventListener('keydown',e=>{
    if(!geometry||e.target!==zone)return;
    if(['+','=','-'].includes(e.key)){zoom(e.key==='-'?1.5:.68);return;}
    if(e.key==='Home'){fit();return;}
    if(!['ArrowLeft','ArrowRight'].includes(e.key))return;
    e.preventDefault();
    const list=geometry.visible;
    if(!list.length)return;
    const i=list.findIndex(b=>b.t===hover?.t);
    const bar=list[clamp(i<0?list.length-1:i+(e.key==='ArrowLeft'?-1:1),0,list.length-1)];
    hover={t:bar.t};inspect();notify(`${clock(open+bar.t)} ET. Close ${fmt(bar.close)}.`);
  });
  const observer=new ResizeObserver(()=>{cancelAnimationFrame(renderId);renderId=requestAnimationFrame(draw);});
  observer.observe(zone);
  function action(a) {
    if(a==='style')settings.line=!settings.line;
    if(a==='flow')settings.cumulative=!settings.cumulative;
    if(a==='fit')return fit();
    if(a==='in'||a==='out')return zoom(a==='in'?.66:1.55);
    draw();
  }
  return {setData,selection,action,draw,
    period(p){settings.period=p;makeBars();fit();},
    study(key){settings[key]=!settings[key];draw();}};
}
