/* Additional panels use only the evidence already loaded by Market Overview.
   Scope for the ladder can differ from the independently selected expiry. */
function createStudies({$,num,fmt,money,pct,sign,esc,set,strike,date}) {
  const minute=s=>Number(s.slice(0,2))*60+Number(s.slice(3,5));
  const short=s=>s?.slice(0,5) || '';
  const small=n=>num(n)?money(n,true).replace('$',''):'—';
  let nearRows=[],normalInfo='',chartHTML='';
  const empty=reason=>`<div class="empty">${esc(reason)}</div>`;

  function highlight(key){
    const row=nearRows.find(r=>r.key===key);
    if(row) {
      $('nearInfo').innerHTML=`<b class="gold">${strike(row.strike)}</b> <span>Net GEX</span> <b class="${sign(row.net)}">${money(row.net,true)}</b>`;
    } else $('nearInfo').innerHTML=normalInfo;
  }

  function gamma(d){
    const g=d.nearestGamma, plot=$('nearChart');
    const usable=g?.rows?.filter(r=>num(r.net)&&num(r.strike))||[];
    set('nearExpiry',usable.length?`${g.dte}DTE`:'—');
    $('nearExpiry').title=usable.length?`Nearest valid expiry · ${g.expiry} · ${g.time||'Time unknown'} ET`:'';
    const radius=Math.max(5,d.spot*.006);
    let rows=num(d.spot)?usable.filter(r=>Math.abs(r.strike-d.spot)<=radius):usable;
    if(rows.length<6 && num(d.spot)) {
      rows=[...usable].sort((a,b)=>Math.abs(a.strike-d.spot)-Math.abs(b.strike-d.spot)).slice(0,6).sort((a,b)=>a.strike-b.strike);
    }
    nearRows=rows.map(r=>({...r,key:`near/${g.expiry}/${r.strike}`}));
    if(!nearRows.length) {
      chartHTML='';
      plot.title='';
      plot.innerHTML=empty('No verified near-expiry gamma');
      normalInfo='';
      return;
    }
    const cap=Math.max(...rows.map(r=>Math.abs(r.net)));
    const lo=rows[0].strike,hi=rows.at(-1).strike;
    // Interpolate markers between neighboring listed strikes, including uneven spacing.
    function marker(price,kind) {
      if(!num(price)||price<lo||price>hi)return '';
      const right=rows.findIndex(r=>r.strike>=price);
      const gap=right>0?rows[right].strike-rows[right-1].strike:0;
      const pos=right+.5-(gap?(rows[right].strike-price)/gap:0);
      return `<i class="ref ${kind}" style="left:${100*pos/rows.length}%"></i>`;
    }
    const bars=nearRows.map(row=>{
      const tip=`${strike(row.strike)} · Net GEX ${money(row.net,true)} · ${date(g.expiry)}`;
      const height=Math.abs(row.net)*48/(cap||1);
      return `<button type="button" data-near="${row.strike}" data-key="${esc(row.key)}" aria-label="${esc(tip)}" title="${esc(tip)}"><i class="${sign(row.net)}" style="height:${height}%"></i></button>`;
    }).join('');
    const mid=Math.floor(rows.length/2);
    const ticks=rows.map((r,i)=>{
      if(i!==0 && i!==rows.length-1 && !(rows.length>3 && i===mid))return '';
      const at=(i+.5)/rows.length*100;
      return `<span style="left:clamp(18px,${at}%,calc(100% - 18px))">${strike(r.strike)}</span>`;
    }).join('');
    const html=`<div class="histogram">${bars}${marker(g.flip,'flip')}${marker(d.spot,'spot')}</div>
      <div class="axis">${ticks}</div>`;
    if(chartHTML!==html){
      const focus=plot.contains(document.activeElement)?document.activeElement.dataset.key:null;
      plot.innerHTML=html;
      chartHTML=html;
      if(focus)Array.from(plot.querySelectorAll('button')).find(b=>b.dataset.key===focus)?.focus({preventScroll:true});
    }
    normalInfo=`<span class="gold">Flip ${strike(g.flip)}</span><span>Spot ${strike(d.spot)}</span>`;
    plot.title=`Net GEX per 1% move · ${date(g.expiry)} · Largest magnitude ${money(cap)}`;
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
