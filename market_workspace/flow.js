/* The server validates each print and supplies the side-filtered rolling sums. */
function createFlowPanel({$,num,fmt,money,esc,set,strike,date,sign,buttons}) {
  const hint=document.createElement('div');
  hint.id='flowScopeHint';
  hint.hidden=true;
  hint.innerHTML='One expiry can omit stocks. Select <b>All DTE</b> in the sidebar for all expirations.';
  $('flowWindows').after(hint);
  const basis=document.createElement('div');
  basis.id='flowBasis';
  basis.hidden=true;
  hint.before(basis);
  const midpointOnly=row=>!num(row.price) && num(row.midPrice);
  const dollars=price=>'$'+fmt(price,Math.abs(price*100-Math.round(price*100))>1e-8?3:2);
  function windows(flow, side) {
    const available=flow.ready.length>0;
    $('flowWindows').innerHTML=flow.windows[side].map(w=>{
      const total=w.bull+w.bear, has=available && total>0;
      const value=x=>has?money(x,false,x>=1e8 || x===0?0:1):'—';
      const note=available?`Unclassified ${money(w.unknown)}`:'No fresh sample';
      const label=`${w.minutes}m · Bullish ${value(w.bull)} · Bearish ${value(w.bear)} · ${note}`;
      return `<div title="${label}" aria-label="${label}" role="img">
        <strong>${w.minutes}m</strong><span class="up">${value(w.bull)}</span><span class="down">${value(w.bear)}</span>
        <span class="flowRail${has?' active':''}"><i style="width:${has?w.bull*100/total:0}%"></i></span></div>`;
    }).join('');
  }
  function update(data, side, offline) {
    const f=data.smartFlow;
    hint.hidden=!f.watch || !data.ordersEnabled || data.mode==='Paused' || data.scope==='All DTE';
    buttons('scope',f.watch?'focus':'ticker');
    set('flowTicker',data.ticker.length>5?'Current':data.ticker);
    $('flowTicker').title=`Only ${data.ticker}`;
    document.querySelector('[data-scope="focus"]').disabled=offline || data.mode==='Paused' || !data.ordersEnabled;
    const coverage=`${f.ready.length}/${f.names.length} tapes`;
    const stamp=data.mode==='Preview'?'Preview':data.status==='OPEN'?'ET':date(data.session);
    const scope=f.watch?coverage:money(data.premium,false,0)+'+';
    const note=!data.ordersEnabled?'Markers off':data.mode==='Paused'?'Paused':f.late.length?'Delayed':f.waiting.length?'Loading':f.missing.length?'Partial':'';
    set('tapeSource',[scope,stamp,note||data.scope].join(' · '));
    const all=f.names.map(name=>{
      const state=f.ready.includes(name)?'Ready':f.waiting.includes(name)?'Loading':f.late.includes(name)?'Delayed':'Unavailable';
      return `<span>${esc(name)} · ${money(f.floors[name],false,0)}+ · ${state}</span>`;
    }).join('');
    const heading=f.watch?`Top 10 companies by SPY weight as of ${f.asOf} · SPX, QQQ, SPY`:esc(data.ticker);
    const notes=f.windows[side].map(w=>`${w.minutes}m ${money(w.unknown)}`).join(' · ');
    $('flowCoverage').innerHTML=`<p>${heading}<br>${esc(data.scope)} · ${esc(data.orderType)} · through ${esc(f.clock)} ET</p>
      <div class="flowList">${all}</div>
      <p>${f.ready.length?'Unclassified premium · '+notes:'No fresh sample for totals.'}
      ${f.clipped?'Showing the latest 250 additional prints.':''}</p>`;
    windows(f, side);
    const rows=[...(f.names.includes(data.ticker) && (!f.watch || f.ready.includes(data.ticker)) ? data.prints:[]),...f.others];
    const hasMid=rows.some(row=>midpointOnly(row) && (side==='All' || row.type===side));
    const estimates=f.summaryCount>0;
    basis.hidden=!hasMid && !estimates;
    basis.textContent=[
      hasMid?'Mid = contract midpoint. Execution price unavailable.':'',
      estimates?'Aggregate totals estimate direction using Tradytics’ checked side and aggression.':''
    ].filter(Boolean).join(' ');
    return rows;
  }
  function trade(row,i,key,delayed) {
    const call=row.type==='Call', side=row.side==='Unknown'?'Side unverified':row.side;
    const size=num(row.size)?fmt(row.size,0)+' contracts':'Size unavailable';
    const mid=midpointOnly(row);
    const price=mid?'Mid '+dollars(row.midPrice):num(row.price)?'@ '+dollars(row.price):'Price unavailable';
    const hit=num(row.price) && row.hit!=='—'?row.hit:'';
    const priceDetail=mid?'Contract midpoint '+dollars(row.midPrice)+' · Execution price unavailable':
      num(row.price)?'Execution price '+dollars(row.price):'Execution price unavailable';
    const quote=[num(row.bid)?'Bid '+dollars(row.bid):'',num(row.ask)?'Ask '+dollars(row.ask):''].filter(Boolean).join(' / ');
    const streak=delayed?'':row.repeat5>1?`×${row.repeat5} / 5m`:row.repeat15>1?`×${row.repeat15} / 15m`:'';
    const tag=row.flag?(row.unusual?'★ ':'')+row.flag:'';
    const execution=[row.side==='Unknown'?'':side,num(row.size)?fmt(row.size,0):''].filter(Boolean).join(' · ');
    const detail=[row.time+' ET',row.symbol,row.expiry+' '+strike(row.strike)+' '+row.type,
      size,priceDetail,(mid?'Estimated premium ':'Premium ')+money(row.premium,false,2),side,quote,
      row.classification,delayed?'Delayed sample':row.reading,
      row.repeat15>1?`Same direction · ${row.repeat5} in 5m · ${row.repeat15} in 15m`:''].filter(Boolean).join(' · ');
    const tone=delayed?'muted':sign(row.bias)||'muted';
    return `<button class="tradeRow" data-trade="${i}" data-key="${esc(key)}" title="${esc(detail)}" aria-label="${esc(detail)}">
      <span class="flowAmount ${tone}"><b>${money(row.premium)}</b><time>${esc(row.time)}</time></span>
      <span class="flowTrade"><span><b>${esc(row.symbol)}</b> ${strike(row.strike)}<b class="right">${call?'C':'P'}</b>
        <span class="flowExpiry">${esc(date(row.expiry))}</span> <span class="${mid?'flowMid':''}">${price}</span> <b class="flowHit">${esc(hit)}</b></span>
        <span class="flowRead"><strong class="${tone}">${esc(delayed?'Delayed':row.reading)}</strong>
        ${tag?`<em class="${row.unusual?'gold':''}">${esc(tag)}</em>`:''}${streak?`<em class="repeat">${esc(streak)}</em>`:''}
        <small>${esc(execution)}</small></span></span></button>`;
  }
  return {update,trade};
}
