/* A print belongs to its own exchange time. Bubble price is independently
   validated by the same minute matching code as the advanced chart. */
function createBubbles({$,num,fmt,money,strike,esc,tradeKey,buttons,side,redraw,pick}) {
  const layer=$('bubbles'), tip=$('bubbleTip'), menu=$('bubbleMenu');
  const toggle=$('bubbleToggle'), settings=$('bubbleSettings');
  let density='auto', previous='auto', points=[], hovered=null, pending=null;

  function close(){
    menu.hidden=true;
    settings.setAttribute('aria-expanded','false');
    hovered=null;
    tip.hidden=true;
  }
  function mode(d){
    density=d;
    if(d!=='off')previous=d;
    close();
    redraw();
  }
  toggle.addEventListener('click',()=>mode(density==='off'?previous:'off'));
  settings.addEventListener('click',()=>{
    menu.hidden=!menu.hidden;
    settings.setAttribute('aria-expanded',String(!menu.hidden));
    if(!menu.hidden)tip.hidden=true;
    else describe();
  });
  menu.addEventListener('click',e=>{
    const target=e.target.closest('button');
    if(target?.dataset.density)mode(target.dataset.density);
    if(target?.dataset.kind)close();
  });
  document.addEventListener('pointerdown',e=>{
    if(!menu.hidden && !e.target.closest('#bubbleMenu,.bubbleControls'))close();
    if(e.target.closest('#plot') && !e.target.closest('[data-bubble]')){
      hovered=null;
      tip.hidden=true;
    }
  });
  document.addEventListener('keydown',e=>{if(e.key==='Escape')close();});

  function describe(){
    const point=points.find(p=>p.key===hovered)||points.find(p=>p.selected);
    tip.hidden=!point || !menu.hidden;
    if(tip.hidden)return;
    const {row:r,cx}=point;
    const sideText=r.side==='Unknown'?'Side unverified':r.side;
    const size=num(r.size)?fmt(r.size,0)+' contracts':'Size unavailable';
    const quote=n=>num(n)?'$'+fmt(n):'—';
    const basis=r.bubbleBasis==='Underlying at print'?'Underlying at print':'Prior 1m close · estimate';
    tip.classList.toggle('onLeft',cx>layer.clientWidth/2);
    tip.innerHTML=`<div><strong>${strike(r.strike)} ${esc(r.type)}</strong><b>${money(r.premium)}</b></div>
      <div><span>${esc(r.time)} ET</span><span>${esc(r.expiry)}</span></div>
      <div><span>${esc(sideText)}</span><span>${esc(r.classification)}</span></div>
      <div><span>${size}</span><span>${quote(r.price)}</span></div>
      <div><span>Bid / ask</span><span>${quote(r.bid)} / ${quote(r.ask)}</span></div>
      <div class="basis"><span>${basis}</span><b>${fmt(r.bubblePrice)}</b></div>`;
  }

  function inspect(e){
    const b=e.target.closest('[data-bubble]');
    if(!b)return;
    hovered=points[Number(b.dataset.bubble)]?.key;
    describe();
  }
  layer.addEventListener('pointerover',e=>{if(e.pointerType!=='touch')inspect(e);});
  layer.addEventListener('focusin',inspect);
  for(const name of ['pointerout','focusout']){
    layer.addEventListener(name,()=>{hovered=null;describe();});
  }
  // Freeze the identity at pointer-down. A refreshed tape can reorder the rows.
  layer.addEventListener('pointerdown',e=>{
    const b=e.target.closest('[data-bubble]');
    pending=b?points[Number(b.dataset.bubble)]?.key:null;
  });
  layer.addEventListener('pointercancel',()=>{pending=null;});
  layer.addEventListener('click',e=>{
    const b=e.target.closest('[data-bubble]');
    if(!b)return;
    const p=points[Number(b.dataset.bubble)];
    if(p && (!e.detail || pending===p.key)){
      hovered=null;
      pick(p.row);
    }
    pending=null;
  });

  function draw({data,open,a,b,x,y,top,bottom,left,right,visible,period,active}){
    const width=right-left, small=width<440 || bottom-top<130;
    const stamps=new Set(visible.map(c=>c.t));
    const candidates=[];
    const allowed=data.ordersEnabled!==false;
    const filter=side();
    buttons('kind',filter);
    if(allowed)for(const r of data.prints){
      if(filter!=='All' && r.type!==filter)continue;
      if(!num(r.bubblePrice)||r.bubblePrice<=0||!num(r.premium)||r.premium<=0)continue;
      const [hh,mm,ss]=r.time.split(':').map(Number);
      const t=hh*60+mm-open+(ss||0)/60;
      if(t<a || t>=b || !stamps.has(Math.floor(t/period)*period))continue;
      const cy=y(r.bubblePrice);
      if(cy<top||cy>bottom)continue;
      const key=tradeKey(r);
      candidates.push({row:r,key,cx:x(t),cy,selected:active?.key===key});
    }
    const peak=Math.max(1,...candidates.map(c=>c.row.premium));
    const automatic=density==='auto';
    const cap=Math.min(32,Math.max(6,Math.floor(width/(small?30:38))));
    const chosen=[];
    // Prioritize an explicit selection, then the largest premiums. Suppress
    // collisions in Auto without moving a marker off its time or price.
    candidates.sort((a,b)=>Number(b.selected)-Number(a.selected)||b.row.premium-a.row.premium);
    if(density!=='off')for(const p of candidates){
      p.radius=Math.max(small?5.5:6.5,(small?8:12)*Math.sqrt(p.row.premium/peak));
      if(automatic && chosen.some(q=>Math.hypot(p.cx-q.cx,p.cy-q.cy)<p.radius+q.radius+(small?8:10)))continue;
      chosen.push(p);
      if(automatic && chosen.length>=cap)break;
    }

    const on=allowed && density!=='off';
    buttons('density',density);
    toggle.setAttribute('aria-pressed',String(on));
    toggle.disabled=!allowed;
    $('bubbleCount').textContent=on?(chosen.length===candidates.length?String(chosen.length):`${chosen.length}/${candidates.length}`):'Off';
    const summary=!allowed?'Enable Large order markers under Advanced chart & filters.':
      `${chosen.length} of ${candidates.length} matched in view · ${money(data.premium,false,0)}+ · ${data.orderType||'Calls & puts'} · ${data.scope}`;
    $('bubbleScope').textContent=summary+(allowed && automatic?' · Auto keeps larger prints where bubbles overlap.':'');
    toggle.title=summary;
    toggle.setAttribute('aria-label',`Trade bubbles. ${summary}`);
    const focused=layer.contains(document.activeElement)?points[Number(document.activeElement.dataset.bubble)]?.key:null;
    points=chosen.sort((a,b)=>a.cx-b.cx);
    const keep=new Set();
    for(const [i,p] of points.entries()){
      const r=p.row, buy=r.side==='Buy', sold=r.side==='Sell';
      const sideText=buy?'Buy':sold?'Sell':'Side unverified';
      const cls=[r.type.toLowerCase(),buy?'buy':sold?'sell':'unknown'];
      if(r.bubbleBasis!=='Underlying at print')cls.push('estimate');
      const el=layer.children[i]||layer.appendChild(document.createElement('button'));
      el.dataset.bubble=i;
      el.className=cls.join(' ');
      el.style.left=p.cx+'px';
      el.style.top=p.cy+'px';
      el.style.setProperty('--size',2*p.radius+'px');
      el.setAttribute('aria-pressed',String(p.selected));
      el.setAttribute('aria-label',`${r.time} ET · ${r.expiry} ${strike(r.strike)} ${r.type} · ${sideText} · ${money(r.premium)} · ${r.bubbleBasis} ${fmt(r.bubblePrice)}`);
      el.textContent=r.type[0];
      keep.add(p.key);
    }
    while(layer.children.length>points.length)layer.lastElementChild.remove();
    if(!keep.has(hovered))hovered=null;
    if(focused){
      const index=points.findIndex(p=>p.key===focused);
      (layer.children[index]||toggle).focus({preventScroll:true});
    }
    describe();
  }
  return {draw,close};
}
