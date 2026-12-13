/* Additional panels use only the evidence already loaded by Market Overview.
   Scope for the ladder can differ from the independently selected expiry. */
function createStudies({$,num,fmt,money,pct,sign,esc,set,strike,date}) {
  const minute=s=>Number(s.slice(0,2))*60+Number(s.slice(3,5));
  const short=s=>s?.slice(0,5) || '';
  const small=n=>num(n)?money(n,true).replace('$',''):'—';
  const plot=$('nearPlot'), targets=$('nearTargets'), panel=$('nearChart');
  let nearRows=[], normalInfo='', figure, lastPlot='';
  const empty=reason=>`<div class="empty">${esc(reason)}</div>`;

  function highlight(key){
    const row=nearRows.find(r=>r.key===key);
    $('nearInfo').innerHTML=row?
      `<b class="gold">${strike(row.strike)}</b><span>Net GEX</span><b class="${sign(row.net)}">${money(row.net,true)}</b>`:
      normalInfo;
  }

  function unavailable(message){
    figure=null;
    nearRows=[];
    lastPlot=normalInfo=panel.title=$('nearExpiry').title='';
    targets.replaceChildren();
    if(plot.data)window.Plotly?.purge(plot);
    plot.hidden=$('nearNote').hidden=$('nearInfo').hidden=true;
    $('nearEmpty').hidden=false;
    set('nearEmpty',message);
    set('nearTitle','0DTE gamma');
    set('nearExpiry','');
  }

  // Preserve the detailed chart's strikes and reference lines. Move annotation
  // labels into the footer and use the full vertical range on small screens.
  async function drawGamma(){
    const width=panel.clientWidth, height=panel.clientHeight;
    if(!figure || !width || !height)return;
    const signature=JSON.stringify([figure,width,height]);
    if(lastPlot===signature)return;
    lastPlot=signature;
    const margin={l:width<200?40:46,r:16,t:5,b:17,pad:0,autoexpand:false};
    const x=figure.data[0].x, middle=Math.floor(x.length/2);
    const step=x.length>1?Math.min(...x.slice(1).map((v,i)=>v-x[i])):1;
    const range=[x[0]-step/2,x.at(-1)+step/2];
    const ticks=x.length===1?x:width>=185 && x.length>=4?[x[0],x[middle],x.at(-1)]:[x[0],x.at(-1)];
    const axis={fixedrange:true,automargin:false,tickfont:{size:width<200?9:10,color:'#a5b5c8'},
      ticks:'',gridcolor:'#263242',showline:false};
    const layout={...structuredClone(figure.layout),width,height,margin,autosize:false,
      paper_bgcolor:'transparent',plot_bgcolor:'transparent',annotations:[],bargap:.19,
      xaxis:{...axis,range,tickmode:'array',tickvals:ticks,ticktext:ticks.map(strike),showgrid:false},
      yaxis:{...axis,tickformat:'$~s',nticks:height<105?3:4,rangemode:'tozero',showticklabels:height>=48,
        zeroline:true,zerolinecolor:'#506077'}};
    Object.assign(targets.style,{left:margin.l+'px',right:margin.r+'px',top:margin.t+'px',bottom:margin.b+'px'});
    // Keyboard and touch controls span the full height of each strike, even
    // if its bar is zero. Use real distances between unevenly listed strikes.
    const boundaries=[range[0],...x.slice(1).map((v,i)=>(v+x[i])/2),range[1]];
    const percent=v=>(v-range[0])/(range[1]-range[0])*100;
    for(const [i,button] of Array.from(targets.children).entries()){
      button.style.left=percent(boundaries[i])+'%';
      button.style.right=(100-percent(boundaries[i+1]))+'%';
    }
    try{
      await window.Plotly.react(plot,structuredClone(figure.data),layout,{staticPlot:true,displayModeBar:false});
    }catch{
      if(lastPlot===signature)unavailable('Gamma chart unavailable');
    }
  }
  new ResizeObserver(drawGamma).observe(panel);

  function gamma(d){
    const g=d.nearestGamma, trace=d.gammaFigure?.data?.[0];
    if(!g?.rows?.length || !Number.isInteger(g.dte) || g.dte<0 ||
       Date.parse(g.expiry)-Date.parse(d.session)!==g.dte*86400000){
      unavailable(d.mode==='Paused'?'Gamma feed paused':'No verified 0DTE or later expiry');
      return;
    }
    if(!window.Plotly || !Array.isArray(trace?.x) || !trace.x.length || !Array.isArray(trace.y) ||
       trace.x.length!==trace.y.length ||
       !trace.x.every((v,i)=>num(v) && v>0 && (!i || v>trace.x[i-1]) && num(trace.y[i]))){
      unavailable('Gamma chart unavailable');
      return;
    }
    figure=d.gammaFigure;
    const title=`${g.dte}DTE gamma`;
    set('nearTitle',title);
    set('nearExpiry',date(g.expiry));
    $('nearExpiry').title=`Expiration ${g.expiry} · Session ${d.session} · ${g.time||'—'} ET`;
    $('nearNote').hidden=g.dte===0;
    set('nearNote',g.dte?'0DTE unavailable':'');
    $('nearEmpty').hidden=true;
    plot.hidden=$('nearInfo').hidden=false;
    panel.title=`${title} · ${g.expiry} · Estimated net exposure per 1% move`;
    nearRows=trace.x.map((v,i)=>({key:`near/${g.expiry}/${v}`,strike:v,net:trace.y[i]}));
    // Keep buttons mounted across identical updates so keyboard focus survives.
    for(const [i,row] of nearRows.entries()){
      const button=targets.children[i]||targets.appendChild(document.createElement('button'));
      button.dataset.near=row.strike;
      button.dataset.key=row.key;
      button.title=`${strike(row.strike)} · Net GEX ${money(row.net,true)} · ${date(g.expiry)}`;
      button.setAttribute('aria-label',button.title);
    }
    while(targets.children.length>nearRows.length)targets.lastElementChild.remove();
    normalInfo=`<span class="gold">Flip ${strike(g.flip)}</span><span>Spot ${strike(d.spot)}</span>`;
    drawGamma();
  }

  function delta(d){
    const series=d.delta||{}, points=series.points?.filter(p=>num(p.value)&&p.time)||[];
    const el=$('deltaChart'),last=points.at(-1);
    const unit=series.unit||'', symbol=series.symbol||d.ticker;
    const isProxy=symbol!==d.ticker;
    set('deltaSymbol',isProxy?symbol+' proxy':symbol);
    $('deltaSymbol').title=[symbol,isProxy?'Comparison':'',series.source].filter(Boolean).join(' · ');
    $('deltaRead').hidden=!last;
    $('deltaFoot').hidden=!last;
    if(!last){
      el.title='';
      set('deltaValue','');set('deltaUnit','');set('deltaFoot','');
      el.innerHTML=empty(series.note||'Waiting for volume data');
      el.setAttribute('aria-label',series.note||'No volume delta');
      return;
    }
    set('deltaValue',small(last.value),sign(last.value));
    set('deltaUnit',unit);
    const label=[symbol,series.source,series.note,`${short(last.time)} ET`].filter(Boolean).join(' · ');
    el.title=label;
    el.setAttribute('aria-label',`${label} · ${fmt(last.value,0)} ${unit}`);
    const values=points.map(p=>p.value);
    const low=Math.min(0,...values),high=Math.max(0,...values);
    const start=minute(d.opened),end=Math.max(start+1,minute(last.time),...d.candles.map(c=>minute(c.time)+1));
    const x=p=>(2+296*(minute(p.time)-start)/(end-start)).toFixed(2);
    const y=v=>(5+54*(high-v)/(high-low||1)).toFixed(2);
    const zero=y(0),color=last.value<0?'var(--red)':'var(--green)';
    const segments=[];
    for(const p of points){
      const section=segments.at(-1);
      if(!section || minute(p.time)-minute(section.at(-1).time)!==1)segments.push([p]);
      else section.push(p);
    }
    const paths=segments.map(seg=>{
      const line='M'+seg.map(p=>`${x(p)},${y(p.value)}`).join('L');
      if(seg.length===1)return `<circle cx="${x(seg[0])}" cy="${y(seg[0].value)}" r="2" fill="${color}"/>`;
      return `<path fill="url(#deltaFill)" d="${line}L${x(seg.at(-1))},${zero}L${x(seg[0])},${zero}Z"/>
        <path d="${line}" fill="none" stroke="${color}" stroke-width="1.6" vector-effect="non-scaling-stroke"/>`;
    });
    el.innerHTML=`<svg viewBox="0 0 300 64" preserveAspectRatio="none" aria-hidden="true">
      <defs><linearGradient id="deltaFill" x2="0" y2="1"><stop stop-color="${color}" stop-opacity=".31"/><stop offset="1" stop-color="${color}" stop-opacity=".02"/></linearGradient></defs>
      <path d="M0,${zero}H300" stroke="#64748b" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/>
      ${paths.join('')}<circle cx="${x(last)}" cy="${y(last.value)}" r="2.8" fill="${color}"/></svg>`;
    const source=unit.toLowerCase().includes('share')?'Candle estimate':series.source;
    $('deltaFoot').innerHTML=`<span>${esc(source)}${segments.length>1?' · gaps':''}</span><span>${esc(short(last.time))} ET</span>`;
    $('deltaFoot').title=label;
  }

  function changes(d) {
    const rows=d.candles,first=rows[0],last=rows.at(-1);
    const open=first?.time===d.opened?first.open:null;
    const change=base=>last&&base>0?100*(last.close/base-1):null;
    function lookback(n){
      const start=rows.at(-1-n);
      return start && minute(last.time)-minute(start.time)===n?change(start.close):null;
    }
    const flow=d.flow.at(-1);
    const line=(label,value,formatted)=>`<div><span>${label}</span><b class="${sign(value)}">${esc(formatted)}</b></div>`;
    const moves=[['From open',change(open)],['15m price',lookback(15)],['5m price',lookback(5)]];
    set('changeTime',short(d.health.bars.time));
    $('changes').innerHTML=moves.map(([label,v])=>line(label,v,pct(v))).join('')+
      line('5m flow',flow?.net,money(flow?.net,true));
    $('changes').title=`Changes in completed prices · latest completed 5m net premium ${flow?short(flow.time)+' ET':'unavailable'}`;
    const notes=d.changes||[];
    $('recent').hidden=!notes.length;
    const text=notes.map(s=>`<div>${esc(s)}</div>`).join('');
    if($('recent').innerHTML!==text)$('recent').innerHTML=text;
    $('recent').title=notes.join(' · ');
  }

  return {
    update(d){gamma(d);delta(d);changes(d);},
    highlight
  };
}
