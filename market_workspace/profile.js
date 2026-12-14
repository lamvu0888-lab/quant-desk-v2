// A read-only layer. Use the final Plotly price axes after every resize/zoom.
// Keep session snapshots separate from structure events known at individual closes.
function createProfileLayer($){
  const overlay=$('profileOverlay'), button=$('profileReadout'), detail=$('profileDetail');
  const num=Number.isFinite, price=v=>num(v)?v.toFixed(2):'—';
  const signed=v=>v>0?'+'+price(v):price(v);
  const et=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  const day=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',month:'short',day:'numeric'});
  const time=v=>num(Date.parse(v))?et.format(new Date(v))+' ET':'—';
  const stamp=v=>num(Date.parse(v))?day.format(new Date(v))+' · '+time(v):'—';
  const side=e=>e.side===1?'↑':'↓';
  const method=p=>p?.method==='volume at price'?'Volume at price':p?.method==='minute-bar approximation'?'1m estimate':p?.method==='Sampled quote estimate'?'Schwab sampled estimate':'Unknown source';
  let study, flags, events, identity, wantProfile, histogramWidth;
  function close(){
    detail.hidden=true;
    button.setAttribute('aria-expanded','false');
  }
  function describe(){
    const nodes=[];
    function row(text,style=''){
      const line=document.createElement('div');
      line.textContent=text;line.className=style;nodes.push(line);
    }
    if(wantProfile){
      const {current,prior,instrument,basis,basis_at,coverage,migration}=study;
      row('Volume profile · '+(instrument||'Unavailable')+(study.preview?' · Preview':''),'profileTitle');
      if(coverage)row(coverage);
      if(study.fallback)row(study.fallback);
      if(instrument && instrument!=='SPY' && instrument!=='QQQ' && num(basis)){
        row('Futures minus SPX '+signed(basis)+' at '+time(basis_at)+' · levels in cash points');
      }
      for(const [name,profile] of [['Session',current],['Prior',prior]]){
        if(!profile){row(name+' profile unavailable');continue;}
        row((profile.start?'Sample window':name)+' · '+method(profile)+' · '+stamp(profile.through),name==='Session'?'profileNow':'profilePrior');
        row(['vah','poc','val'].map(k=>k.toUpperCase()+' '+price(profile[k])).join('   '),'profileNumbers');
      }
      if(current){
        row('High-volume nodes · '+(current.nodes?.map(price).join(' / ')||'None'));
        row('Low-volume zones · '+(current.low_volume_nodes?.map(price).join(' / ')||'None'));
        row('5m POC change · '+(num(migration)?signed(migration)+' · window ends two minutes before the latest 1m close':'Unavailable'));
      }
      row('VAH and VAL bound the 70% value area. POC marks peak volume. P· denotes prior levels. Session levels reflect the latest snapshot only.');
    }
    if(flags.profile_structure||flags.profile_sweeps){
      row('Market structure · 1m closes','profileTitle');
      row([study.regime,study.trend&&'5m '+study.trend,study.structure_3m&&'3m '+study.structure_3m].filter(Boolean).join(' · ')||'Structure unavailable');
      for(const e of events.slice(-5).reverse())row([time(e.at),side(e)+' '+e.kind,price(e.price),e.source].filter(Boolean).join('  '),'profileNumbers');
      if(!events.length)row('No confirmed markers available');
      row('Triangles mark breaks of structure (BOS) and changes of character (CHoCH). Hollow diamonds mark failed breaks (sweeps). Green points up, pink points down. Zoom in to separate nearby markers.');
    }
    const top=detail.scrollTop;
    detail.replaceChildren(...nodes);
    detail.scrollTop=top;
  }
  button.addEventListener('click',()=>{
    if(!detail.hidden){close();return;}
    describe();detail.hidden=false;detail.scrollTop=0;
    button.setAttribute('aria-expanded','true');
    detail.focus({preventScroll:true});
  });
  function dismiss(e){
    if(!detail.hidden && !button.contains(e.target) && !detail.contains(e.target))close();
  }
  document.addEventListener('pointerdown',dismiss);
  document.addEventListener('focusin',dismiss);
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape' && !detail.hidden){e.preventDefault();close();button.focus({preventScroll:true});}
  });
  function update(data,width){
    const scope=[data.mode,data.ticker,data.session,data.interval].join('|');
    if(scope!==identity)close();
    identity=scope;
    flags=data.chartControls?.values||{};
    wantProfile=flags.profile_histogram||flags.profile_prior||flags.profile_current||flags.profile_lvn;
    button.hidden=data.interval==='1D'||!['SPY','SPX','QQQ'].includes(data.ticker)||
      !(wantProfile||flags.profile_structure||flags.profile_sweeps);
    if(button.hidden||!width){overlay.replaceChildren();overlay.setAttribute('hidden','');}
    if(button.hidden){close();return 0;}
    study={preview:data.mode==='Preview',...data.profileStudy};
    events=(study.events||[]).filter(e=>num(e.price) && (e.kind==='Sweep'?flags.profile_sweeps:flags.profile_structure));
    const now=study.current, prior=study.prior, last=events.at(-1);
    const useCurrent=flags.profile_histogram||flags.profile_current||flags.profile_lvn;
    const p=useCurrent?now:prior;
    $('profileSource').textContent=wantProfile && p?[study.instrument,method(p)].filter(Boolean).join(' · '):'';
    const prefix=width>500?'':p?.method==='Sampled quote estimate'?'Schwab est. ':p?.method==='minute-bar approximation'?'Est. ':'';
    $('profilePoint').textContent=wantProfile?
      (p?prefix+(useCurrent?'POC ':'Prior POC ')+price(p.poc):'Profile unavailable'):
      (last?side(last)+' '+last.kind+' · '+time(last.at):'Structure · '+(study.regime||'Unavailable'));
    $('profileMove').textContent=useCurrent&&now&&num(study.migration)?'Δ5m '+signed(study.migration):'';
    button.title='Volume profile & structure · '+button.innerText;
    if(!detail.hidden)describe();
    const levels=flags.profile_prior&&prior || flags.profile_current&&now;
    // Separate lanes keep labels clear of the distribution, even on phones.
    histogramWidth=flags.profile_histogram&&now?.bins?.length?
      Math.max(34,Math.min(106,Math.round(width*(levels ? .105 : .14)))):0;
    return width?histogramWidth+(levels?40:0):0;
  }
  // Numerical geometry comes exclusively from the current price pane. Nothing in
  // this SVG changes the scale, intercepts a trade bubble or extends into volume.
  function draw(chart,gutter){
    if(button.hidden)return;
    const {xaxis:x,yaxis:y,width}=chart._fullLayout;
    const left=x._offset,right=left+x._length, top=y._offset, bottom=top+y._length;
    const X=v=>left+x.l2p(v),Y=v=>top+y.l2p(v);
    const {current:now,prior,startX}=study;
    const first=num(startX)?Math.max(left,X(startX-.5)):right;
    const elements=[];
    function shape(tag,css,attrs,text){
      const el=document.createElementNS('http://www.w3.org/2000/svg',tag);
      el.setAttribute('class',css);
      for(const [k,v] of Object.entries(attrs))el.setAttribute(k,v);
      if(text)el.textContent=text;
      elements.push(el);
    }
    const step=now?.bin_width;
    function band(cls,center,x1,x2,fill){
      const y1=Math.max(top,Y(center+step/2)),y2=Math.min(bottom,Y(center-step/2));
      if(y2>y1 && x2>x1)shape('rect',cls,{x:x1,y:y1,width:x2-x1,height:Math.max(.65,y2-y1-.45),fill});
    }
    if(histogramWidth && step>0 && first<right){
      const peak=Math.max(1,...now.bins.map(b=>b[1]));
      for(const [center,volume] of now.bins){
        if(!num(center)||!num(volume)||volume<=0)continue;
        const color=Math.abs(center-now.poc)<step/2?'#f4bf63':center>=now.val&&center<=now.vah?'#67a8fb':'#516788';
        band('profileBin',center,width-4-(histogramWidth-4)*volume/peak,width-4,color);
      }
    }
    if(flags.profile_lvn && step>0 && first<right){
      for(const value of now.low_volume_nodes||[])band('profileZone',value,Math.max(first,right-x._length*.21),right,'#eeaf6140');
    }
    // Prior levels were available when this session opened. Current levels use
    // short right-edge guides so they cannot be mistaken for historical signals.
    const tags=[];
    function levels(p,previous){
      if(!p||first>=right)return;
      for(const key of ['poc','vah','val']){
        const yy=Y(p[key]);
        if(!num(p[key])||yy<top||yy>bottom)continue;
        const ink=previous?'#bc9dfd':key==='poc'?'#f4bf63':'#86c5ff';
        const begin=previous?first:Math.max(first,right-x._length*.21);
        shape('line','profileLevel',{x1:begin,x2:right,y1:yy,y2:yy,stroke:ink,'stroke-dasharray':previous?'3 5':'5 2'});
        tags.push({y:yy,ink,label:(previous?'P·':'')+key.toUpperCase()});
      }
    }
    if(flags.profile_prior)levels(prior,true);
    if(flags.profile_current)levels(now,false);
    let last=top-7;
    const ordered=tags.sort((a,b)=>a.y-b.y);
    for(const tag of ordered)last=tag.pos=Math.max(tag.y,last+13);
    let ceiling=bottom-6;
    for(const tag of ordered.reverse()){
      const yy=Math.min(ceiling,tag.pos);
      if(yy<top+5)continue;
      const leftTag=width-gutter;
      shape('line','profileLeader',{x1:leftTag,y1:tag.y,x2:leftTag+7,y2:yy,stroke:tag.ink});
      shape('text','profileTag',{x:leftTag+7,y:yy+3,fill:tag.ink},tag.label);
      ceiling=yy-13;
    }
    // The newest confirmed marker wins when multiple events share a small area.
    const marks=[], labels=[];
    const plot=chart.getBoundingClientRect();
    const blocked=events.length?Array.from(chart.querySelectorAll('.infolayer .annotation'),
      n=>n.getBoundingClientRect()):[];
    function overLabel(xx,yy,w,h){
      return blocked.some(b=>plot.left+xx>b.left-w && plot.left+xx<b.right+w &&
        plot.top+yy>b.top-h && plot.top+yy<b.bottom+h);
    }
    for(const e of [...events].reverse()){
      if(!num(e.x))continue;
      const xx=X(e.x),yy=Y(e.price);
      if(xx<left+3||xx>right-3||yy<top+4||yy>bottom-4)continue;
      if(overLabel(xx,yy,4,4) || marks.some(m=>Math.abs(xx-m.x)<8&&Math.abs(yy-m.y)<10))continue;
      if(labels.some(m=>Math.abs(xx-m.x)<21&&Math.abs(yy-m.y)<10))continue;
      marks.push({x:xx,y:yy});
      const ink=e.side>0?'#6af0c6':'#ff8597', sweep=e.kind==='Sweep';
      const d=sweep?'M0 -4L4 0L0 4L-4 0Z':'M0 -4L4 3H-4Z';
      shape('path','profileEvent',{transform:'translate('+xx+','+yy+') scale(1,'+e.side+')',d,
        fill:sweep?'#0a111d':ink,stroke:sweep?ink:'#0a111d','stroke-width':1.3});
      if(labels.length>=Math.max(2,Math.floor(x._length/120)))continue;
      const lx=Math.max(left+19,Math.min(right-19,xx));
      const ly=e.side>0?bottom-6:top+6;
      if(overLabel(lx,ly,19,7) || labels.some(m=>Math.abs(m.x-lx)<41&&m.y===ly) ||
          marks.some(m=>Math.abs(m.x-lx)<21&&Math.abs(m.y-ly)<10))continue;
      labels.push({x:lx,y:ly});
      shape('line','profileGuide',{x1:xx,y1:yy,x2:lx,y2:ly,stroke:ink,'stroke-dasharray':'1 3'});
      shape('text','profileTag',{x:lx,y:ly+3,'text-anchor':'middle',fill:ink},e.kind);
    }
    overlay.replaceChildren(...elements);
    overlay.toggleAttribute('hidden',!elements.length);
    resume();
  }
  function suspend(){overlay.style.visibility='hidden';}
  function resume(){overlay.style.visibility='';}
  return {update,draw,suspend,resume};
}
