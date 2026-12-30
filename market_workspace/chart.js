/* The full Price & large orders figure is the only price renderer. Keep pan,
   zoom and legend interactions local and preserve the visible trading slots. */
function createChart({$,buttons,bubbles,tradeKey,pick}) {
  const chart=$('chart'), viewer=$('plot'), notice=$('notice'), legend=$('legendMenu');
  const profile=createProfileLayer($);
  const tool=a=>document.querySelector('.primary [data-action="'+a+'"]');
  const follow=tool('follow');
  let data,scope,view,active,current,rendered,updating=false,dirty=false;
  const pair=v=>Array.isArray(v)&&v.length===2&&v.every(Number.isFinite)&&v[1]>v[0];
  const defaults=()=>current.priceFigure.layout.meta.initial_x.slice();
  const latest=()=>defaults()[1];
  const tail=width=>[latest()-width,latest()];
  function readState(id){
    let saved;
    try { saved=JSON.parse(sessionStorage.getItem('qd:orders:'+id)); } catch {}
    return {x:pair(saved?.x)?saved.x:null,y:pair(saved?.y)?saved.y:null,
      last:Number.isFinite(saved?.last)?saved.last:null,follow:saved?.follow!==false,
      series:saved?.series && typeof saved.series==='object'?saved.series:{}};
  }
  function persist(){
    follow.setAttribute('aria-pressed',String(view.follow));
    try { sessionStorage.setItem('qd:orders:'+scope,JSON.stringify(view)); } catch {}
  }
  function autoscale(traces,x,pin){
    let low=Infinity,high=-Infinity;
    for(const t of traces){
      if(t!==traces[0] && !t.name?.endsWith(' quote') && t.meta!=='large-orders')continue;
      const lows=t.low||t.y,highs=t.high||t.y;
      for(let i=0;i<t.x.length;i++)if(t.x[i]>=x[0] && t.x[i]<=x[1]){
        low=Math.min(low,lows[i]);high=Math.max(high,highs[i]);
      }
    }
    if(Number.isFinite(pin?.price)){
      low=Math.min(low,pin.price);high=Math.max(high,pin.price);
    }
    if(!Number.isFinite(low)||!Number.isFinite(high))return null;
    const pad=Math.max((high-low)*.09,Math.abs(high)*.00015,.001);
    return [low-pad,high+pad];
  }
  function ticks(meta,x,width){
    const visible=meta.bars.map((v,i)=>v>=x[0]&&v<=x[1]?i:-1).filter(i=>i>=0);
    // Leave enough room for the day and time at the left edge.
    const skip=Math.floor(visible.length*Math.min(.19,40/Math.max(1,width-60)));
    visible.splice(0,skip);
    const count=Math.min(visible.length,Math.max(2,Math.min(8,Math.floor((width-58)/96))));
    const indices=Array.from({length:count},(_,i)=>visible[Math.round(i*(visible.length-1)/Math.max(1,count-1))]);
    return {tickvals:indices.map(i=>meta.bars[i]),ticktext:indices.map(i=>meta.labels[i])};
  }
  function shiftLabels(layout,y,height){
    if(!y)return;
    const labels=(layout.annotations||[]).filter(a=>a.name==='price-level' && a.y>=y[0] && a.y<=y[1]).sort((a,b)=>a.y-b.y);
    const pixels=(height-layout.margin.t-layout.margin.b)*(layout.yaxis.domain[1]-layout.yaxis.domain[0]);
    const at=a=>(a.y-y[0])/(y[1]-y[0])*pixels;
    const points=[];
    for(const a of labels)points.push(Math.max(at(a),points.length?points.at(-1)+13:7));
    let ceiling=pixels-7;
    for(let i=labels.length-1;i>=0;i--){
      points[i]=Math.min(points[i],ceiling);
      labels[i].yshift=points[i]-at(labels[i]);
      ceiling=points[i]-13;
    }
  }
  function renderLegend(traces){
    legend.replaceChildren();
    for(const t of traces){
      if(!t.name||t.showlegend===false)continue;
      const b=document.createElement('button'), i=document.createElement('i');
      b.dataset.series=t.name;
      b.setAttribute('aria-pressed',String(t.visible!==false));
      const color=t.marker?.color||t.line?.color||t.increasing?.line.color||'#aabbd1';
      i.style.color=color;
      if(!t.marker?.symbol?.endsWith('open'))i.style.backgroundColor=color;
      b.append(i,document.createTextNode(t.name));legend.append(b);
    }
  }
  function hideLegend(){
    legend.hidden=true;tool('legend').setAttribute('aria-expanded','false');
  }
  document.addEventListener('pointerdown',e=>{
    if(!e.target.closest('#legendMenu,[data-action="legend"]'))hideLegend();
  });
  document.addEventListener('keydown',e=>{if(e.key==='Escape')hideLegend();});
  function pinLines(layout,row){
    const v=row?.printX,price=active?.price;
    const guide={color:'#f4bf63',dash:'dot',width:1.4};
    if(Number.isFinite(v)){
      layout.shapes.push({type:'line',x0:v,x1:v,y0:0,y1:1,xref:'x',yref:'paper',line:guide});
    }
    if(Number.isFinite(price) && (!active.time||Number.isFinite(v))){
      layout.shapes.push({type:'line',x0:0,x1:1,y0:price,y1:price,xref:'paper',yref:'y',line:guide});
    }
  }
  let lastPaint=null;
  async function paint(){
    const width=viewer.clientWidth,height=viewer.clientHeight;
    if(!data||!width||!height)return;
    const next=data.priceFigure;
    const empty=!next?.layout?.meta?.bars?.length||!window.Plotly;
    $('noBars').hidden=!empty;
    for(const a of ['in','out','reset','legend','follow'])tool(a).disabled=empty;
    if(empty){
      profile.update(data,0);
      $('hedgeReadout').hidden=true;
      if(chart.data)window.Plotly.purge(chart);
      current=rendered=lastPaint=null;
      legend.replaceChildren();hideLegend();notice.hidden=true;
      bubbles.filter([],data,[0,0],-1,width);
      $('noBars').textContent= !window.Plotly?'Loading price chart…':
        next===undefined?'Chart update pending. Refresh the dashboard.':
        'Waiting for completed '+data.interval+' candles';
      return;
    }
    const parked=current && !view.follow && view.x &&
      next.layout.meta.bars[0]>Math.max(view.x[0],current.priceFigure.layout.meta.bars[0]) &&
      view.x[1]>=current.priceFigure.layout.meta.bars[0] && view.x[0]<current.priceFigure.layout.meta.bars.at(-1);
    if(!parked)current=data;
    const snapshot=current;
    const profileWidth=profile.update(snapshot,width);
    const {layout,data:traces}=structuredClone(snapshot.priceFigure);
    const hedge=hedgeContext(snapshot,layout.meta);
    $('hedgeReadout').hidden=!hedge.visible;
    $('hedgeReadout').textContent=hedge.message||'';
    traces.push(...hedge.traces);
    let x=view.x||defaults();
    if(view.follow&&view.last!==null&&latest()!==view.last)x=tail(x[1]-x[0]);
    view.x=x;view.last=latest();persist();
    const index=active?.time?snapshot.prints.findIndex(r=>tradeKey(r)===active.key):-1;
    const row=snapshot.prints[index];
    const outside=x[1]<layout.meta.bars[0]||x[0]>latest();
    const info=outside?'Outside the available history. Reset zoom to return.':
      parked?'Retained history · use Follow latest to return.':
      active?.time&&!Number.isFinite(row?.printX)?'No matching candle in this interval.':'';
    notice.hidden=!info;notice.textContent=info;
    for(const t of traces)if(Object.hasOwn(view.series,t.name))t.visible=view.series[t.name];
    renderLegend(traces);
    const pin=active?.time&&!Number.isFinite(row?.printX)?null:active;
    const y=view.y||autoscale(traces,x,pin);
    const domain=layout.yaxis.domain;
    bubbles.filter(traces,snapshot,x,index,width-(width<450?64:77)-profileWidth,
      (height-29)*(domain[1]-domain[0]),y);
    const xt=ticks(layout.meta,x,width-profileWidth);
    Object.assign(layout,{width,height,showlegend:false,autosize:false,dragmode:'pan',uirevision:scope,
      plot_bgcolor:'#060f1a',paper_bgcolor:'#081422',margin:{l:12,r:(width<450?52:65)+profileWidth,t:8,b:21,pad:0}});
    layout.font.size=width<460?10:11;
    for(const [key,axis] of Object.entries(layout)){
      if(/^xaxis\d*$/.test(key))Object.assign(axis,xt,{range:x,autorange:false,automargin:false});
      if(/^yaxis\d*$/.test(key)){
        Object.assign(axis,{gridcolor:'#16293c',automargin:false,nticks:key==='yaxis'?(height<240?4:6):3});
        if(key!=='yaxis')Object.assign(axis,{title:null,side:'right',nticks:height<210?2:3});
      }
    }
    Object.assign(layout.yaxis,y?{range:y,autorange:false}:{autorange:true});
    const baseLabelX=width<480 ? .155 : .12;
    const priceWidth=Math.max(1,width-layout.margin.l-layout.margin.r);
    const minLabelX=Math.min(.35,(snapshot.ticker==='SPX'?52:45)/priceWidth);
    const labelX=$('profileReadout').hidden?baseLabelX:Math.max(baseLabelX,minLabelX);
    for(const label of layout.annotations||[]){
      if(label.name==='price-level'){
        // Reserve the latest bars for order markers. Only shift the text.
        label.xanchor='left';label.x=labelX;
        label.text=label.text.replace(/(Dark pool [0-9]+) /,'$1 · ');
      }
      if(label.name==='latest-price')label.visible=x[0]<=layout.meta.bars.at(-1)&&x[1]>=layout.meta.bars.at(-1);
    }
    shiftLabels(layout,y,height);
    layout.shapes||=[];pinLines(layout,row);
    const bind=!chart.data;
    // Compare complete display inputs after filtering. Never reuse the
    // mutable objects owned by Plotly or suppress changed candles/markers.
    const signature=JSON.stringify([layout,traces]);
    if(bind||signature!==lastPaint){
      lastPaint=null;
      await Plotly.react(chart,traces,layout,{responsive:false,displaylogo:false,displayModeBar:false,
        scrollZoom:true,doubleClick:false,showTips:false});
      lastPaint=signature;
    }
    rendered=snapshot;
    profile.draw(chart,profileWidth);
    if(bind){
      chart.on('plotly_relayout',changed);
      chart.on('plotly_relayouting',profile.suspend);
      chart.on('plotly_click',ev=>{
        const point=ev.points.find(p=>p.data?.meta==='large-orders');
        const row=rendered?.prints[point?.customdata?.[11]];
        if(row && !updating)pick(row);
      });
    }
  }
  // A quote refresh and a resize can arrive in the same frame. Only paint
  // the latest snapshot once the previous Plotly transaction completes.
  async function draw(){
    dirty=true;
    if(updating)return;
    updating=true;
    try {while(dirty){dirty=false;await paint();}}
    catch(error){
      console.error('Price chart render failed',error);
      notice.hidden=false;notice.textContent='Chart refresh failed. Reset zoom or reopen the workspace.';
    } finally {updating=false;}
  }
  function changed(ev){
    if(updating||!current||!chart._fullLayout)return;
    lastPaint=null;
    const keys=Object.keys(ev);
    const xChanged=keys.some(k=>/^xaxis\d*\.(range|autorange)/.test(k));
    const yChanged=keys.some(k=>/^yaxis\.(range|autorange)/.test(k));
    if(!xChanged&&!yChanged){profile.resume();return;}
    if(xChanged){
      view.x=chart._fullLayout.xaxis.range.slice();
      if(latest()-view.x[1]>Math.max(2,(view.x[1]-view.x[0])*.08))view.follow=false;
    }
    if(yChanged)view.y=ev['yaxis.autorange']?null:chart._fullLayout.yaxis.range.slice();
    draw();
  }
  function action(a){
    if(!current)return;
    if(a==='legend'){
      legend.hidden=!legend.hidden;tool('legend').setAttribute('aria-expanded',String(!legend.hidden));return;
    }
    const x=view.x||defaults(),width=x[1]-x[0];
    if(a==='reset'){current=data;view.x=defaults();view.y=null;view.follow=true;}
    else if(a==='follow'){view.follow=!view.follow;if(view.follow){current=data;view.x=tail(width);view.y=null;}}
    else if(a==='in'||a==='out'){
      const n=Math.max(3,Math.min((latest()-current.priceFigure.layout.meta.bars[0]+1)*1.4,width*(a==='in'?.65:1/.65)));
      const mid=(x[0]+x[1])/2;
      view.x=view.follow?tail(n):[mid-n/2,mid+n/2];
    }else return;
    draw();
  }
  function selection(pin){
    active=pin;
    if(pin && current){
      view.y=null;
      const x=current.prints.find(r=>tradeKey(r)===pin.key)?.printX;
      if(Number.isFinite(x)&&view.x&&(x<view.x[0]||x>view.x[1])){
        const width=view.x[1]-view.x[0];
        const end=Math.min(latest(),x+width*.5);
        view.x=[end-width,end];view.follow=false;
      }
    }
    draw();
  }
  function setData(d,reset,pin){
    const id=[d.mode,d.provider,d.ticker,d.session,d.interval,d.scope].join('|');
    if(reset||id!==scope){
      current=null;scope=id;view=readState(id);hideLegend();bubbles.close();
    }
    data=d;active=pin;
    buttons('period',d.interval);
    draw();
  }
  viewer.addEventListener('keydown',e=>{
    const a={'+':'in','=':'in','-':'out',Home:'reset'}[e.key];
    if(a){e.preventDefault();action(a);}
  });
  legend.addEventListener('click',e=>{
    const b=e.target.closest('[data-series]');
    if(!b)return;
    view.series[b.dataset.series]=b.getAttribute('aria-pressed')!=='true';
    draw();
  });
  new ResizeObserver(draw).observe(viewer);
  return {setData,selection,action,draw};
}

