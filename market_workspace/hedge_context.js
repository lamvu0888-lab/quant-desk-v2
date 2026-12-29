/* Chart-only decision-time markers. Futures co-movement is not evidence of
   dealer identity or actual hedges. No provider requests or execution hooks. */
function hedgeContext(d,meta){
  const enabled=d.mode==='Live'&&d.interval!=='1D'&&d.chartControls?.values?.price_hedge_context;
  const roots={SPX:'ES / MES',SPY:'ES / MES',QQQ:'NQ / MNQ'};
  const root=roots[d.ticker];
  if(!enabled||!root)return {visible:false,traces:[]};
  const a=d.archive||{}, events=a.hedge||[], width={'1m':60000,'3m':180000,'5m':300000,'15m':900000,'1h':3600000}[d.interval];
  const empty=message=>({visible:true,traces:[],message});
  if(!width||!meta?.times?.length||!a.dates||a.dates[a.offset||0]!==d.session)
    return empty(root+' · waiting for matching saved session and intraday candles.');
  const num=Number.isFinite;
  const groups=new Map(),seen=new Set(),accepted=[];
  for(const e of events){
    if(e.scope!==d.scope||e.cashSource!==d.provider||!num(e.seen)||e.seen>a.asof||!num(e.price)
       ||!num(e.cashChange)||!num(e.peer?.change)||!num(e.gex)||seen.has(e.seen))continue;
    const i=meta.times.findLastIndex(t=>t<=e.seen);
    if(i<0||e.seen>=meta.times[i]+width)continue;
    seen.add(e.seen);
    const mark=e.gex<0&&e.relationship==='Co-move'?'Negative GEX · co-move':
      e.gex>0&&e.relationship==='Counter-move'?'Positive GEX · counter-move':null;
    // Show all aligned observations in the readout; markers are only the two
    // descriptive relationships. Keep one marker per chart bar/type.
    accepted.push(e);
    if(!mark)continue;
    const key=mark+'|'+i;
    groups.set(key,{mark,e,x:meta.bars[i]+.8*(e.seen-meta.times[i])/width-.4});
  }
  const kinds=['Negative GEX · co-move','Positive GEX · counter-move'];
  const traces=kinds.flatMap((name,i)=>{
    const g=[...groups.values()].filter(x=>x.mark===name);
    if(!g.length)return [];
    return [{type:'scatter',mode:'markers',name,x:g.map(x=>x.x),y:g.map(x=>x.e.price),meta:'futures-gex-context',
      marker:{symbol:i?'diamond-open':'triangle-up-open',color:i?'#bcb0ff':'#f6cc70',size:9,line:{width:1.8}},
      customdata:g.map(({e})=>[e.peer.contract,e.peer.source,e.peer.change,e.cashChange,e.gex,e.model,
        new Date(e.seen).toLocaleTimeString('en-US',{timeZone:'America/New_York',hour12:false}),
        num(e.peer.delta)?e.peer.delta.toFixed(0)+' sampled contracts':'Unavailable',
        num(e.peer.coverage)?(100*e.peer.coverage).toFixed(1)+'%':'Unavailable']),
      hovertemplate:'%{customdata[6]} ET · %{fullData.name}<br>%{customdata[0]} %{customdata[2]:+.3f}% · %{customdata[1]}<br>Cash %{customdata[3]:+.3f}% · modeled GEX %{customdata[4]:,.0f} · %{customdata[5]}<br>Signed sample %{customdata[7]} · coverage %{customdata[8]}<br>Not an observed dealer hedge<extra></extra>'}];
  });
  const last=accepted.at(-1);
  const fmt=x=>(x>=0?'+':'')+x.toFixed(3)+'%';
  return {visible:true,traces,message:last?
    root+' · '+last.peer.contract+' '+fmt(last.peer.change)+' / cash '+fmt(last.cashChange)+' · '+last.relationship+
    ' · '+accepted.length+' paired minutes · '+last.peer.source+' · modeled GEX, not dealer trades.'+(a.hedgeIssue?' '+a.hedgeIssue:''):
    root+' · No verified same-minute GEX/futures pairs for these candles. '+(a.hedgeIssue||a.issue||'Missing samples are not zero.')};
}
if(typeof module!=='undefined')module.exports=hedgeContext;
