/* This board has no network or trading capabilities. The parent supplies
   a display snapshot. Python rebuilds the chart on interval and filter changes. */
(() => {
  "use strict";
  const $=id=>document.getElementById(id), num=Number.isFinite, dash='—';
  const esc=s=>String(s??dash).replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const set=(id,value,tone)=>{const e=$(id);e.textContent=value??dash;if(tone!==undefined)e.className=tone;};
  const sign=v=>!num(v)||!v?'':v>0?'up':'down';
  const formats=new Map();
  function fmt(n,digits=2) {
    if(!num(n))return dash;
    if(!formats.has(digits))formats.set(digits,new Intl.NumberFormat('en-US',{maximumFractionDigits:digits,minimumFractionDigits:digits}));
    return formats.get(digits).format(n);
  }
  function money(n,plus=false,precision) {
    if(!num(n))return dash;
    const k=Math.abs(n),[factor,unit]=k>=1e9?[1e9,'B']:k>=1e6?[1e6,'M']:k>=1e3?[1e3,'K']:[1,''];
    const d=precision??(k/factor<10?2:k/factor<100?1:0);
    return (n<0?'−':n&&plus?'+':'')+'$'+fmt(k/factor,d)+unit;
  }
  const pct=(v,d=2)=>num(v)?(v>0?'+':v<0?'−':'')+fmt(Math.abs(v),d)+'%':dash;
  const strike=v=>fmt(v,Number.isInteger(v)?0:2);
  const date=s=>new Date(s+'T12:00:00Z').toLocaleDateString('en-US',{month:'short',day:'numeric',timeZone:'UTC'});
  const paths={
    close:'M6 6l12 12M18 6L6 18',
    candle:'M5 3v4m0 10v4M3 7h4v10H3zM12 2v3m0 9v5M10 5h4v9h-4zM19 7v4m0 8v3M17 11h4v8h-4z',
    histogram:'M3 13h18M5 13v6h2v-6M11 13v3h2v-3M17 13V5h2v8',
    changes:'M4 17l6-6 4 4 6-9M14 6h6v6',
    line:'M3 4v16h18M5 15l5-6 4 3 6-8',
    expand:'M9 4H4v5M15 4h5v5M4 15v5h5M20 15v5h-5',
    shrink:'M4 9h5V4m6 0v5h5M4 15h5v5m6 0v-5h5',
    reset:'M4 5v5h5M4 10a8 8 0 1 1 1 7',minus:'M5 12h14',plus:'M5 12h14M12 5v14',
    arrow:'M12 4v16m-6-6 6 6 6-6',rise:'M12 20V4m-6 6 6-6 6 6',down:'m6 9 6 6 6-6',
    levels:'M3 5h12m4 0h2M3 12h2m4 0h12M3 19h9m4 0h5M15 3v4h4V3zM5 10v4h4v-4zM12 17v4h4v-4z',
    donut:'M10 3a9 9 0 1 0 11 11h-5a4 4 0 1 1-6-5zM14 3v5q2 .5 2 2h5a9 9 0 0 0-7-7z',
    layers:'m2 7 10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
    tape:'M8 5h13M8 12h9M8 19h11M3 5h1m-1 7h1m-1 7h1',
    pulse:'M2 12h5l3-8 4 16 3-8h5',swap:'M3 8h17l-4-4m5 12H4l4 4',
    target:'M12 2v5m0 10v5M2 12h5m10 0h5M4 12a8 8 0 1 1 16 0 8 8 0 1 1-16 0z',
    lab:'M9 3h6M10 3v6l-6 10q-1 2 2 2h12q3 0 2-2L14 9V3M8 14h8'
  };
  const glyph=k=>`<svg aria-hidden="true" viewBox="0 0 24 24"><path d="${paths[k]}"/></svg>`;
  const icon=k=>`<i data-icon="${k}">${glyph(k)}</i>`;
  document.querySelectorAll('i[data-icon]').forEach(i=>i.innerHTML=glyph(i.dataset.icon));
  function buttons(key,selected){
    document.querySelectorAll(`[data-${key}]`).forEach(b=>b.setAttribute('aria-pressed',String(b.dataset[key]===selected)));
  }
  const notify=msg=>set('announce',msg);
  const bubbles=createBubbles({$,money,buttons,side:()=>tapeType,redraw:()=>chart.draw()});
  const chart=createChart({$,buttons,bubbles,tradeKey,pick:row=>selectTrade(row,true)});
  const filters=createPriceFilters({$,post});
  const studies=createStudies({$,num,fmt,money,pct,sign,esc,set,strike,date});
  const flow=createFlowPanel({$,num,fmt,money,esc,set,strike,date,sign,buttons});
  const embedded=window.parent!==window;

  // The Streamlit iframe sizes itself to its contents. Use the available
  // screen height, never the height we just sent to the host.
  function fitBoard(){
    const hosted=embedded&&!$('sampleData');
    let height=window.innerHeight;
    if(hosted) {
      try { height=parent.visualViewport?.height || parent.innerHeight; }
      catch { height=Math.min(screen.availHeight||800,900); }
    }
    const width=document.documentElement.clientWidth;
    // Leave clearance for Streamlit's header and the floating phone toolbar.
    const available=height-(hosted?(width<=680?Math.max(134,Math.min(183,height-562)):139):72);
    const root=document.documentElement;
    const warningBox=$('warnings'), upper=document.querySelector('.upper');
    if(width<=805){if(upper.nextElementSibling!==warningBox)upper.after(warningBox);}
    else if(upper.previousElementSibling!==warningBox)upper.before(warningBox);
    root.style.setProperty('--room',Math.round(available-(width>805?65:0))+'px');
    root.classList.toggle('short',available<680);
    root.classList.toggle('tiny',available<530);
  }
  fitBoard();
  window.addEventListener('resize',fitBoard);
  try {
    if(embedded)parent.visualViewport?.addEventListener('resize',fitBoard);
  } catch { /* Cross-origin hosts use the conservative height above. */ }
  let data, identity, levels=[], ordered=[], pin, gammaView='split', tapeType='All', sort='time', reverse=true;
  let appliedPin=null,offline=null, lastLadder='',lastTape='', lastLevels='';
  const empty=message=>`<div class="empty">${esc(message)}</div>`;
  function replaceRows(id,html){
    // Preserve the user's position and keyboard focus on one-second snapshots.
    const box=$(id),old=box.scrollTop;
    const focus=box.contains(document.activeElement)?document.activeElement.dataset.key:null;
    box.innerHTML=html;
    box.scrollTop=old;
    if(focus)Array.from(box.children).find(b=>b.dataset.key===focus)?.focus({preventScroll:true});
  }
  function stats(){
    const d=data;
    set('symbol',d.ticker);set('name',d.name);
    set('spot',fmt(d.spot));set('change',pct(d.changePct),sign(d.changePct));
    $('spot').title=[d.priceBasis,d.provider,d.quoteTime&&d.quoteTime+' ET'].filter(Boolean).join(' · ');
    const low=Math.min(...d.candles.map(c=>c.low)),high=Math.max(...d.candles.map(c=>c.high));
    set('low',fmt(low));set('high',fmt(high));
    const marker=$('rangeTrack').firstElementChild;
    marker.hidden=!num(d.spot)||!num(low)||low>=high;
    if(!marker.hidden)marker.style.left=Math.max(0,Math.min(100,100*(d.spot-low)/(high-low)))+'%';
    $('rangeBox').title=d.health.bars.detail+' · high and low of available completed minutes';
    const total=d.flow.length?d.flow.reduce((sum,row)=>sum+row.net,0):null;
    set('flowTotal',money(total,true),sign(total));
    $('netBox').title=`Sum of ${d.flow.length} observed, completed 5m net premium intervals · ${d.scope}`;
    const cumul=[];let net=0;
    for(const f of d.flow)cumul.push(net+=f.net);
    const min=Math.min(0,...cumul),range=Math.max(0,...cumul)-min;
    const pts=cumul.map((v,i)=>`${i*68/Math.max(1,cumul.length-1)},${24-22*(v-min)/(range||1)}`).join(' ');
    $('flowMini').innerHTML=cumul.length>1?
      `<path d="M${pts}L68 26H0Z" fill="currentColor" opacity=".09"/><polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>`:'';
    $('flowMini').style.color=total>=0?'var(--green)':'var(--red)';
    set('gex',money(d.gex,true),sign(d.gex));
    $('gammaBox').title=`Modeled net exposure per 1% move · ${d.scope}`;
    const g=d.gamma,scale=Math.max(1,...g.map(r=>Math.abs(r.net))),step=Math.max(1,Math.ceil(g.length/24));
    $('gexMini').innerHTML=g.filter((_,i)=>i%step===0).map((r,i,a)=>{
      const h=Math.max(1,12*Math.abs(r.net)/scale);
      return `<rect x="${i*68/a.length}" y="${r.net>=0?13-h:13}" width="${Math.max(.5,68/a.length-1)}" height="${h}" fill="${r.net>=0?'#45dcac':'#ff7285'}"/>`;
    }).join('');
    set('ivRank',num(d.ivRank)?fmt(d.ivRank*100,0)+'%':dash);
    set('iv30',num(d.iv30)?`IV ${fmt(d.iv30*100,1)}%`:'');
    $('ivBox').title='IV rank and 30-day at-the-money implied volatility';
    const s=d.decision;
    const historical=d.status!=='OPEN'||d.mode==='Paused';
    const badge=d.mode==='Paused'?'PAUSED':historical?'CLOSED':s.status;
    set('signal',badge,badge==='ENTER LONG'?'up':['AVOID','ENTER SHORT','EXIT'].includes(badge)?'down':'');
    set('setup',s.setup);set('reason',s.reason);
    $('reason').title=s.reason;
    set('detailText',`${s.movement} · ${s.regime}`);
    $('contextButton').setAttribute('aria-label','Show setup details');
    $('details').innerHTML=`<b>${esc(s.setup)} · ${esc(s.status)}${num(s.score)?' · Score '+fmt(s.score,0)+'/100':''}</b><p>${esc(s.reason)}</p><p>Movement · ${esc(s.movement)} &nbsp; Volatility regime · ${esc(s.regime)}</p>`;
  }
  function sources(){
    const d=data,h=d.health, time=d.quoteTime || h.bars.time;
    const status=d.mode==='Preview'?'Synthetic preview':d.mode==='Paused'?'Paused':d.status==='OPEN'?d.provider:`${d.provider} · ${date(d.session)} close`;
    const delayed=h.bars.state==='Delayed'||h.quote.state==='Delayed';
    const state=delayed?'Delayed':d.priceBasis==='Last bar close'?'Last bar':d.priceBasis;
    set('chartSource',d.interval==='1D'?status+' · Daily candles · Intraday orders in table':[status,state,time&&time+' ET',h.bars.detail.includes('missing')?h.bars.detail:''].filter(Boolean).join(' · '));
    $('chartSource').className=delayed?'down':'';
    const labels={quote:'Underlying',bars:'Candles',gamma:'Gamma model',prints:'Option trades',flow:'Net premium',vol:'Implied volatility'};
    const late=Object.entries(labels).filter(([key])=>h[key].state==='Delayed').map(([,label])=>label.toLowerCase());
    $('delay').hidden=!late.length;
    set('delay',late.length?'Delayed data · '+late.join(', ')+' · Check Data sources for times.':'');
    const issues=Object.values(h).filter(r=>['Delayed','Unavailable'].includes(r.state)).length;
    set('healthLabel',`Data sources${issues?' · '+issues+' to check':''}`);
    $('healthButton').className=issues?'warn':'';
    $('health').innerHTML=Object.entries(labels).map(([key,name])=>{
      const e=h[key];
      return `<div><b>${name} · ${esc(e.state)}</b>${e.time?esc(e.time)+' ET · ':''}${esc(e.detail)}</div>`;
    }).join('');
    set('tradingDay',`${date(d.session)}, ${d.session.slice(0,4)} · ${d.status==='OPEN'?'Regular session':'Historical session'} · ET`);
    set('levelScope',d.scope);
    $('levelScope').title=d.scope;
    $('chartSource').title=$('chartSource').textContent;
    set('gammaSource',`Model · $ per 1% move${h.gamma.time?' · '+h.gamma.time+' ET':''}`);
    set('tapeSource',`${money(d.premium,false,0)}+ · ${d.orderType||'All types'} · ${d.scope}`);
  }
  function levelsPanel(){
    const d=data;
    const candidates=[['Call wall',d.callWall,'var(--green)'],['Gamma flip',d.flip,'var(--purple)'],
      ['Put wall',d.putWall,'var(--red)'],['Spot',d.spot,'#e9f2ff'],...d.levels.map(l=>[l.name,l.price,l.name.endsWith('high')?'var(--blue)':'var(--gold)'])];
    levels=candidates.filter(l=>num(l[1])).sort((a,b)=>b[1]-a[1]);
    const html=levels.map(([name,value,color],i)=>{
      const diff=d.spot?100*(value/d.spot-1):null,spot=name==='Spot';
      const tag=spot?'div':'button';
      const attrs=spot?'':`data-level="${i}" data-key="${esc(name)}" title="Mark ${fmt(value)} on chart"`;
      return `<${tag} class="levelRow ${spot?'spot':''}" ${attrs}><span class="levelName"><i class="dot" style="color:${color}"></i>${esc(name)}</span><span class="levelPrice">${fmt(value)}</span><span class="distance ${sign(diff)}">${spot?'0.00%':pct(diff)}</span></${tag}>`;
    }).join('')||empty('No verified levels for this session');
    if(lastLevels!==html){replaceRows('levels',html);lastLevels=html;}
  }
  function premium(){
    const tape=data.prints;
    set('printCount',fmt(tape.length,0)+' prints');
    if(!tape.length){$('mix').innerHTML=empty('No matching option trades');return;}
    const gross=t=>tape.reduce((s,row)=>s+(row.type===t?row.premium:0),0);
    const calls=gross('Call'), puts=gross('Put'),total=calls+puts, share=calls/total;
    const legend=(title,n,color)=>`<div><i class="dot ${color}"></i>${title}<b>${money(n)}</b><span class="${color}">${fmt(n*100/total,0)}%</span></div>`;
    $('mix').innerHTML=`<div class="ring" title="Call share of gross premium in the loaded sample">
      <svg viewBox="0 0 104 104" aria-hidden="true"><g fill="none" stroke-width="10" transform="rotate(-90 52 52)">
      <circle cx="52" cy="52" r="44" pathLength="100" stroke="var(--red)" stroke-dasharray="${Math.max(0,(1-share)*100-1)} 101" stroke-dashoffset="${-share*100}"/>
      <circle cx="52" cy="52" r="44" pathLength="100" stroke="var(--green)" stroke-dasharray="${Math.max(0,share*100-1)} 101"/></g></svg>
      <div><b>${fmt(share*100,0)}%</b><small>Calls</small></div></div><div class="mixLegend">
      ${legend('Calls',calls,'up')}${legend('Puts',puts,'down')}<small>Gross premium<b>${money(total)}</b></small></div>`;
    $('mix').title='Gross premium in the loaded sample, including buys and sells. The table filter only changes the rows shown.';
  }
  function center(){
    const at=$('strikes').querySelector('.atm');
    if(at)$('strikes').scrollTop=at.offsetTop-$('strikes').offsetTop-Math.floor($('strikes').clientHeight/at.offsetHeight/2)*at.offsetHeight;
  }
  function warnings(){
    const w=data.warningStrip, box=$('warnings');
    box.hidden=!w;
    if(!w)return;
    box.disabled=Boolean(offline);
    const tag=w.at?w.mode+' · '+w.session+' · '+w.at+' ET':w.reason;
    const meter=(key,title)=>{
      const item=w[key], score=item.score;
      return `<span class="wmeter ${key}"><span><b>${title}</b> <strong>${num(score)?score+'/100':dash}</strong>
        <span>${esc(item.level)}</span></span>
        <span class="wrail"><i style="width:${num(score)?score:0}%"></i></span>
        <span class="wdate">${key==='crash'?'−':'+'}2% timing · ${esc(item.window)}</span></span>`;
    };
    const frame=w.structure;
    const trend=frame?(w.mode?.startsWith('Historical')?'Last session · ':'Session · ')+frame.trend+' since '+frame.since+' ET · '+frame.phase:'';
    const full=frame||w.backdrop?`<span class="wpicture">
        ${frame?`<b>${esc(trend)}</b><span>${esc(frame.spans)}</span>`:''}
        ${w.backdrop?`<span>${esc(w.backdrop)}</span>`:''}
        ${frame?.watch?`<strong>Early watch · ${esc(frame.watch)}</strong>`:''}
        ${w.levels?`<span>${esc(w.levels)}</span>`:''}
        ${frame?`<span>${esc(frame.session)}</span>`:''}
      </span>`:'';
    box.innerHTML=`<span class="wlabel"><b>Market warnings ${offline?'':'↗'}</b><span>Fast pressure · ${esc(tag)}</span></span>
      ${meter('crash','Crash')}${meter('rally','Rally')}
      <span class="wlabel"><b>3-session study · ${esc(w.asof||'No close')}</b><span>${esc(w.horizon)}</span></span>${full}`;
    box.title="Intraday pressure points, not probabilities. Date estimates use a separate close-based study. "+(w.reason||'');
  }

  function gammaGuide(){
    const g=data.gammaGuide, box=$('gammaGuide');
    if(!g || g.issue){
      box.innerHTML='<strong>Gamma interpretation</strong> · '+esc(g?.issue||'Waiting for ladder');
      return;
    }
    const expanded=box.querySelector('details')?.open;
    const hint={
      Positive:'Watch for a value area reversal or liquidity sweep reversal after a reclaim.',
      Negative:'Watch for a breakout retest or low-volume acceleration with follow-through.',
      Neutral:'Mixed conditions. Wait for price structure to confirm.'
    }[g.regime];
    const metric=(name,k)=>`<div>${esc(name)}<b>${strike(k)}</b>${num(k)?
      fmt(Math.abs(k-g.spot))+' pts · '+pct(100*(k-g.spot)/g.spot):'None in range'}</div>`;
    const p=g.plan, nearest=g.nearest;
    const room=num(p.wall)?'Plan to positive GEX at '+strike(p.wall)+(num(p.room_r)?' · '+fmt(p.room_r)+'R':''):
      num(p.strike)?'Next on plan path '+strike(p.strike)+' · '+fmt(p.gap)+' pts':'';
    box.innerHTML=`<div class="guideHead"><strong>Gamma interpretation · ${esc(g.regime)} GEX</strong>
      <span class="muted">${esc(data.mode==='Preview'?'Preview':data.health.gamma.state)} · ${esc(g.scope)} · ${esc(g.at)} ET</span>
      <span>${esc(hint)}</span></div>
      <div class="guideGrid">${metric('Possible support',g.below)}${metric('Possible resistance',g.above)}
      ${metric('Nearest '+(nearest[1]>0?'+':'−')+'GEX',nearest[0])}${metric('Possible pin',g.pin)}
      ${metric('Acceleration watch',g.accel)}</div>
      ${esc(room)} <span class="caution">${esc(p.note||'')}</span>
      <details ${expanded?'open':''}><summary>How to read these levels</summary>
      Major strikes have at least half the largest absolute net GEX within 2% of spot.
      Positive levels may slow moves. A positive level within 0.1% of spot in positive gamma marks possible pinning.
      Negative levels mark possible acceleration either way. Entry proximity uses 0.1% of spot.
      R measures distance from entry to the next positive level divided by initial stop risk.
      These are estimates. Gamma alone gives no direction or entry signal.</details>`;
  }

  function ladder(reset){
    const split=gammaView==='split';
    buttons('gamma',gammaView);
    const a=data.gamma;
    const peak=key=>Math.max(1,...a.map(row=>Math.abs(row[key]||0)));
    const max=Math.max(peak('call'),peak('put')),maxNet=peak('net');
    const cell=(v,shade,cap,display=true)=>{
      if(!num(v))return '<span class="muted">—</span>';
      const fraction=Math.abs(v)/cap;
      return `<span class="barCell" style="--fill:rgba(${shade},${.036+.29*fraction});--pct:${fraction*100}%;--tint:rgba(${shade},${.14+.19*fraction})"><b>${display?money(v):''}</b></span>`;
    };
    const near=a.length&&num(data.spot) ? a.reduce((m,r)=>Math.abs(r.strike-data.spot)<Math.abs(m-data.spot)?r.strike:m,a[0].strike):null;
    $('center').disabled=near===null;
    $('strikeHead').className=`head strikeRow${split?'':' net'}`;
    const labels=split?['Call GEX','Strike','Put GEX','Net GEX']:['Negative','Strike','Positive','Net GEX'];
    $('strikeHead').innerHTML=labels.map((s,i)=>`<span class="${i===1?'strike':''}">${s}</span>`).join('');
    const html=a.map((r,i)=>{
      const left=split?cell(r.call,'119,104,255',max):cell(Math.min(r.net,0),'246,98,130',maxNet,false);
      const right=split?cell(r.put,'46,151,240',max):cell(Math.max(r.net,0),'40,209,161',maxNet,false);
      return `<button class="strikeRow ${split?'':'net'} ${r.strike===near?'atm':''}" data-strike="${i}" data-key="${r.strike}" title="Mark ${strike(r.strike)} on the chart · Net ${money(r.net,true,2)}">${left}<span class="strike">${strike(r.strike)}</span>${right}<span class="${sign(r.net)}">${money(r.net,true)}</span></button>`;
    }).join('')||empty(data.health.gamma.detail);
    if(html!==lastLadder){const first=!$('strikes').querySelector('button');replaceRows('strikes',html);lastLadder=html;if(first||reset)center();}
  }
  function tradeKey(row){
    return row.flowId;
  }
  function selectTrade(row,fromChart=false){
    if(!row)return;
    if(row.symbol!==data.ticker){
      post('setComponentValue',{dataType:'json',value:{action:'locate',ticker:data.ticker,flowId:row.flowId,request:Date.now()}});
      return;
    }
    const key=tradeKey(row);
    const button=Array.from($('trades').children).find(b=>b.dataset.key===key);
    if(!button && !fromChart)return;
    const title=`${row.time} ET · ${strike(row.strike)} ${row.type} · ${money(row.premium)}`;
    select({key,time:row.time,price:row.spot,detail:button?.title||title,title:title+(num(row.spot)?'':' · time only')});
    if(fromChart && pin && button){
      const list=$('trades');
      list.scrollTop+=button.getBoundingClientRect().top-list.getBoundingClientRect().top-(list.clientHeight-button.offsetHeight)/2;
    }
  }
  function tape(){
    buttons('type',tapeType);
    buttons('sort',sort);
    for(const b of document.querySelectorAll('[data-sort]')) {
      b.querySelector('i').innerHTML=sort===b.dataset.sort?glyph(reverse?'arrow':'rise'):'';
      b.title='Sort by '+b.dataset.sort;
    }
    const rows=flow.update(data,tapeType,Boolean(offline)),f=data.smartFlow;
    ordered=rows.filter(r=>tapeType==='All'||r.type===tapeType).sort((a,b)=>
      (reverse?-1:1)*(sort==='time'?a.epoch-b.epoch:a.premium-b.premium));
    const message=!data.ordersEnabled?'Enable Large order markers in Price chart filters.':
      data.mode==='Paused'?'Flow paused.':!f.ready.length?(f.waiting.length?'Loading option prints…':'No verified tapes. Check coverage below.'):
      'No matching trades. Check premium, expiry and side filters.';
    const html=ordered.map((row,i)=>flow.trade(row,i,tradeKey(row),f.late.includes(row.symbol))).join('')||empty(message);
    if(lastTape!==html){replaceRows('trades',html);lastTape=html;}
    set('shown',ordered.length+' of '+rows.length+' prints');
  }
  function mark(){
    for(const b of document.querySelectorAll('[data-key]'))b.setAttribute('aria-pressed',!!pin&&b.dataset.key===pin.key);
    studies.highlight(pin?.key);
    $('pin').hidden=!pin;
    $('printDetail').hidden=!pin?.time;
    set('printDetail',pin?.detail||'');
    if(pin){set('pin',pin.title+'  ×');$('pin').title=pin.title+' · Click to clear';}
  }
  function select(item){
    pin=(!item||item.key===pin?.key)?null:item;
    mark();chart.selection(pin);notify(pin?.title||'Selection cleared');
  }
  // The hidden archive bridge has no charts. In the visible board, paint
  // quotes and levels immediately and draw the latest snapshot on load.
  let loadingPlot=false;
  function loadPlot(){
    if(window.Plotly||loadingPlot)return;
    loadingPlot=true;
    const script=document.createElement('script');
    script.src='plotly.min.js';
    script.onload=()=>{
      if(!data)return;
      chart.setData(data,false,pin);
      studies.update(data);
    };
    script.onerror=()=>{
      loadingPlot=false;
      $('noBars').hidden=false;
      $('noBars').textContent='Chart library unavailable. Retry with Refresh feeds.';
    };
    document.head.append(script);
  }
  function render(newData) {
    loadPlot();
    const key=[newData.ticker,newData.provider,newData.mode,newData.session,newData.scope,newData.premium,newData.orderType,newData.smartFlow.watch].join('|');
    const reset=key!==identity;
    if(reset){bubbles.close();identity=key;pin=null;tapeType='All';lastLadder='';lastTape='';lastLevels='';$('trades').scrollTop=0;}
    data=newData;
    if(offline)buttons('symbol',data.ticker);
    $('chartMatches').hidden=Boolean(offline)||!['SPX','SPY','QQQ'].includes(data.ticker);
    stats();warnings();gammaGuide();sources();levelsPanel();premium();ladder(reset);tape();
    overview(data,levels,post,Boolean(offline));
    filters.update(data,Boolean(offline));
    studies.update(data);
    if(pin){
      const match=Array.from(document.querySelectorAll('[data-key]')).find(b=>b.dataset.key===pin.key);
      if(!match)pin=null;
      else if(pin.time)pin.detail=match.title;
      else if(match.dataset.near!==undefined)pin.title=match.title;
    }
    if(pin?.level && !levels.some(([n,v])=>n===pin.level && v===pin.price))pin=null;
    mark();chart.setData(data,reset,pin);
    const target=data.smartFlow.pin;
    if(!target)appliedPin=null;
    $('locateStatus').hidden=true;
    if(target && appliedPin!==target){
      const entry=data.prints.find(r=>r.flowId===target);
      if(entry && ordered.includes(entry)){
        appliedPin=target;
        selectTrade(entry,true);
      }else{
        $('locateStatus').hidden=false;
        set('locateStatus','Selected print unavailable in this chart sample.');
      }
    }
  }
  function togglePanel(name){
    const el=$(name),b=$(name==='details'?'contextButton':'healthButton');
    el.hidden=!el.hidden;b.setAttribute('aria-expanded',!el.hidden);
  }
  function focus(on){
    $('desk').classList.toggle('focus',on);
    const b=document.querySelector('[data-action="focus"]');
    b.setAttribute('aria-pressed',on);b.title=on?'Restore panels':'Expand chart';
    b.setAttribute('aria-label',b.title);b.innerHTML=icon(on?'shrink':'expand');
  }
  $('desk').addEventListener('click',async e=>{
    const b=e.target.closest('button');if(!b||!data)return;
    if(b.closest('#gxRange,#rail'))return;
    if(b.closest('#priceFilters,#filterToggle,#profileReadout'))return;
    const attr=b.dataset;
    if(b.id==='chartMatches'){
      if(!offline)post('setComponentValue',{dataType:'json',value:{action:'chart_matches',ticker:data.ticker,request:Date.now()}});
      return;
    }
    if(b.id==='warnings'){
      if(!offline)post('setComponentValue',{dataType:'json',value:{action:'warnings',ticker:data.ticker,request:Date.now()}});
      return;
    }
    if(b.id==='contextButton')return togglePanel('details');
    if(b.id==='healthButton')return togglePanel('health');
    if(attr.scope){
      const watch=attr.scope==='focus';
      if(!offline && watch!==data.smartFlow.watch)
        post('setComponentValue',{dataType:'json',value:{action:'scope',ticker:data.ticker,watch,request:Date.now()}});
      return;
    }
    if(attr.symbol && offline)return render(offline[attr.symbol][data.interval]);
    if(attr.period && attr.period!==data.interval){
      if(offline)return render(offline[data.ticker][attr.period]);
      // The server owns aggregation and daily history. Never relabel the
      // old series with the requested interval before its snapshot arrives.
      post('setComponentValue',{dataType:'json',value:{interval:attr.period,request:Date.now()}});
      return;
    }
    if(attr.guideprice!==undefined)return select({key:attr.key,price:Number(attr.guideprice),title:b.title});
    if(attr.near!==undefined){
      const price=Number(attr.near);
      return select({key:attr.key,price,title:b.title});
    }
    if(attr.level!==undefined){
      const [level,price]=levels[+attr.level];
      return select({key:attr.key,level,price,title:`${level} · ${fmt(price)}`});
    }
    if(attr.trade!==undefined)return selectTrade(ordered[+attr.trade]);
    if(attr.strike!==undefined){
      const price=data.gamma[+attr.strike].strike;
      return select({key:attr.key,price,title:`Strike · ${strike(price)}`});
    }
    if(attr.gamma){gammaView=attr.gamma;ladder(false);mark();return;}
    const filter=attr.type||attr.kind;
    if(filter||attr.sort) {
      if(filter)tapeType=filter;
      if(attr.sort){reverse=attr.sort!==sort||!reverse;sort=attr.sort;}
      if(filter && pin?.time)pin=null;
      tape();$('trades').scrollTop=0;mark();chart.selection(pin);return;
    }
    switch(attr.action){
      case 'focus':return focus(!$('desk').classList.contains('focus'));
      case 'center':return center();
      case 'clear':return select(null);
      case 'full':
        try { if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen(); }
        catch { focus(!$('desk').classList.contains('focus')); }
        return;
      default:chart.action(attr.action);
    }
  });
  document.addEventListener('keydown',e=>{if(!e.defaultPrevented && e.key==='Escape'){select(null);focus(false);}});
  function post(type,payload){
    parent.postMessage({isStreamlitMessage:true,type:'streamlit:'+type,...payload},'*');
  }
  if(embedded && !$('sampleData')) {
    let bus, key, saved, owner, pollTimer, pollCount=0;
    function connect(payload){
      const id=payload.channel||payload.archiveChannel;
      if(key===id)return;
      clearTimeout(pollTimer);pollCount=0;
      bus?.close();bus=null;key=id;saved=null;
      if(!id||!window.BroadcastChannel)return;
      bus=new BroadcastChannel(id);
      bus.onmessage=({data:msg})=>{
        if(owner){
          if(msg==='ready'){if(!owner.history.loading)bus.postMessage(owner.history);}
          else if(Number.isInteger(msg)&&msg>=0&&msg<20)
            post('setComponentValue',{dataType:'json',value:{ticker:owner.ticker,offset:msg}});
        }else if(data&&data.archiveChannel===key&&msg&&typeof msg==='object'){
          saved=msg;data.archive=saved;
          if(!msg.offset)data.peers=msg.peers;
          overview(data,levels,post,false);
          chart.setData(data,false,pin);
        }
      };
      if(!payload.archiveOnly)bus.postMessage('ready');
    }
    window.addEventListener('message',e=>{
      if(e.source!==parent||e.data?.type!=='streamlit:render'||!e.data.args?.data)return;
      const payload=e.data.args.data;
      connect(payload);
      if(payload.archiveOnly){
        owner=payload;
        $('desk').hidden=true;
        clearTimeout(pollTimer);
        if(payload.history.loading){
          if(pollCount<15){
            pollTimer=setTimeout(()=>post('setComponentValue',{dataType:'json',
              value:{ticker:payload.ticker,poll:++pollCount,request:payload.history.request}}),Math.min(3000,600+pollCount*400));
          }else{
            bus?.postMessage({issue:'History unavailable. Refresh to retry.'});
            pollCount=0;
          }
        }else{
          pollCount=0;
          bus?.postMessage(payload.history);
        }
        return;
      }
      if(saved){payload.archive=saved;if(!saved.offset)payload.peers=saved.peers}
      payload.pickDay=index=>bus?.postMessage(index);
      render(payload);
    });
    let last=0;
    new ResizeObserver(()=>{
      const height=Math.ceil($('desk').getBoundingClientRect().height);
      if(last!==height){last=height;post('setFrameHeight',{height});}
    }).observe($('desk'));
    post('componentReady',{apiVersion:1});
  } else if($('sampleData')) {
    offline=JSON.parse($('sampleData').textContent);
    document.documentElement.classList.add('offline');
    $('demoNav').hidden=false;
    $('symbols').innerHTML=Object.keys(offline).map(t=>`<button data-symbol="${esc(t)}">${esc(t)}</button>`).join('');
    render(offline.SPY['5m']);
  }
})();

