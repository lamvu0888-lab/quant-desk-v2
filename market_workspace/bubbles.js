/* Filter the original price chart traces in place on a display copy. Each
   customdata row links back to the immutable, time-sorted tape snapshot. */
function createBubbles({$,money,buttons,side,redraw}) {
  const toggle=$('bubbleToggle'), settings=$('bubbleSettings'), menu=$('bubbleMenu');
  let density='auto', previous='auto';
  function close(){
    menu.hidden=true;
    settings.setAttribute('aria-expanded','false');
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
  });
  menu.addEventListener('click',e=>{
    const target=e.target.closest('button');
    if(target?.dataset.density)mode(target.dataset.density);
    if(target?.dataset.kind)close();
  });
  document.addEventListener('pointerdown',e=>{
    if(!menu.hidden && !e.target.closest('#bubbleMenu,.bubbleControls'))close();
  });
  document.addEventListener('keydown',e=>{if(e.key==='Escape')close();});

  function filter(traces,data,x,selected,width,height,y) {
    const allowed=data.ordersEnabled!==false && data.interval!=='1D';
    buttons('kind',side());
    buttons('density',density);
    const matched=[];
    for(const t of traces){
      if(t.meta!=='large-orders'||t.visible===false||t.visible==='legendonly')continue;
      for(const [i,details] of t.customdata.entries()){
        const index=details[11],row=data.prints[index];
        if(row && (side()==='All'||row.type===side()) && t.x[i]>=x[0] && t.x[i]<=x[1]){
          matched.push({index,premium:row.premium,px:(t.x[i]-x[0])*width/(x[1]-x[0]),
            py:y?(t.y[i]-y[0])*height/(y[1]-y[0]):0});
        }
      }
    }
    const limit=data.orderLabels?14:32;
    const on=allowed && density!=='off';
    matched.sort((a,b)=>Number(b.index===selected)-Number(a.index===selected)||b.premium-a.premium);
    const peak=Math.max(1,...matched.map(p=>p.premium));
    const size=premium=>Math.max(12,(width<460?20:26)*Math.sqrt(premium/peak));
    // Leave each order at its actual time and price. Favor the active pin,
    // then larger prints where multiple bubbles would obscure one another.
    const visible=[];
    if(on)for(const p of matched){
      if(density==='auto'){
        if(visible.length>=limit)break;
        if(visible.some(q=>Math.hypot(p.px-q.px,p.py-q.py)<.46*(size(p.premium)+size(q.premium))))continue;
      }
      visible.push(p);
    }
    const chosen=new Set(visible.map(p=>p.index));
    for(const t of traces){
      if(t.meta!=='large-orders')continue;
      const keep=t.customdata.map((d,i)=>chosen.has(d[11])?i:-1).filter(i=>i!==-1);
      for(const key of ['x','y','text','customdata'])t[key]=keep.map(i=>t[key][i]);
      t.marker.opacity=keep.map(i=>t.marker.opacity[i]);
      t.marker.size=t.customdata.map(d=>size(d[2]));
      t.hoverlabel={font:{size:11}};
    }
    toggle.disabled=!allowed;
    toggle.setAttribute('aria-pressed',String(on));
    $('bubbleCount').textContent=!on?'Off':chosen.size===matched.length?String(chosen.size):chosen.size+'/'+matched.length;
    const summary=data.interval==='1D'?'Choose an intraday interval for large orders.':
      !allowed?'Open the arrow next to Price & large orders and enable Large order markers.':
      !data.priceFigure?'Waiting for completed candles.':
      !data.prints.length?(data.health.prints.detail==='No verified tape'?'No verified tape. Check Data sources.':
        'No trades match the selected premium and expiry.'):
      !matched.length?'No visible orders match the current candles and filters. Check the trade table or reset zoom.':
      chosen.size+' of '+matched.length+' in view · '+money(data.premium,false,0)+'+ · '+data.scope;
    $('bubbleScope').textContent=summary+(matched.length && density==='auto'?' · Auto favors larger orders where bubbles overlap.':'');
    toggle.title=summary;
    toggle.setAttribute('aria-label','Trade bubbles. '+summary);
  }
  return {filter,close};
}
