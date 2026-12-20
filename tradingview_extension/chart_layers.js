(() => {
  const {glyph} = QDeskSpreads;
  const ns = "http://www.w3.org/2000/svg";
  const lineColors = {dealer:"#dfa038",gex_pos:"#289b80",gex_neg:"#d55c75",dark:"#8773cb"};
  const colors = {flow:[127,48,181]};
  const heatColors=[[42,40,108],[76,65,168],[48,111,197],[34,189,222],[135,237,235],[255,222,111]];
  function chartTime() {
    const pane = document.querySelector(".chart-gui-wrapper");
    if (!pane) return null;
    let axis = null;
    const receive = event => {
      if (typeof event.detail !== "string" || event.detail.length > 500000) return;
      try {
        const data = JSON.parse(event.detail);
        if (Number.isFinite(data.seconds) && data.seconds > 0 && Array.isArray(data.bars) && data.bars.length &&
            data.bars.every((b,i)=>Array.isArray(b) && b.length===3 && b.every(Number.isFinite) &&
              b[2]>=b[1] && (!i || b[0]>data.bars[i-1][0]))) axis=data;
      } catch {}
    };
    pane.addEventListener("quant-desk-time-result",receive);
    try { pane.dispatchEvent(new CustomEvent("quant-desk-time-read",{bubbles:true})); }
    finally {pane.removeEventListener("quant-desk-time-result",receive);}
    return axis;
  }

  function barAt(axis, stamp) {
    if (!axis || !Number.isFinite(stamp)) return null;
    const bars=axis.bars;
    let lo=0,hi=bars.length;
    while(lo<hi) {
      const mid=(lo+hi)>>>1;
      if(bars[mid][0]<=stamp) lo=mid+1;
      else hi=mid;
    }
    const bar=bars[lo-1];
    return bar && stamp<bar[0]+axis.seconds ? bar : null;
  }
  function percentile(values, fraction=.90) {
    if(!values.length)return 1;
    const sorted=values.sort((a,b)=>a-b);
    return sorted[Math.floor((sorted.length-1)*fraction)] || 1;
  }
  function shade(ctx,side,value,ref) {
    const strength=Math.min(1,Math.sqrt(value/ref));
    const [r,g,b]=colors[side];
    ctx.fillStyle="rgba("+[r,g,b,(0.27+strength*0.50).toFixed(2)].join(",")+")";
  }
  function flowLayer(ctx, prints, height) {
    const cells=new Map(), totals=new Map();
    for (const p of prints) {
      const y=Math.floor(p.y/9)*9;
      const key=p.bar[0]+"/"+y;
      const cell=cells.get(key) ?? {bar:p.bar,y,value:0};
      cell.value+=p.item.premium_usd;
      totals.set(p.bar,(totals.get(p.bar)??0)+p.item.premium_usd);
      cells.set(key,cell);
    }
    const ref=percentile([...cells.values()].map(c=>c.value));
    for(const {bar,y,value} of cells.values()){
      shade(ctx,"flow",value,ref);
      ctx.fillRect(bar[1],y,Math.max(1,bar[2]-bar[1]+1),9);
    }
    // The thin time histogram stays readable when bubbles cover a price cell.
    const timeRef=percentile([...totals.values()]);
    for(const [bar,value] of totals){
      const h=2+10*Math.min(1,Math.sqrt(value/timeRef));
      shade(ctx,"flow",value,timeRef);
      ctx.fillRect(bar[1],height-h,Math.max(1,bar[2]-bar[1]),h);
    }
    return cells.size;
  }
  function timeX(axis,stamp,width,end=false){
    const bars=axis.bars;
    if(stamp<=bars[0][0])return 0;
    if(stamp>=bars.at(-1)[0]+axis.seconds)return width;
    const bar=barAt(axis,stamp);
    if(bar)return bar[1]+(stamp-bar[0])/axis.seconds*(bar[2]-bar[1]+1);
    // Session gaps have no synthetic bars.
    const next=bars.findIndex(b=>b[0]>stamp);
    return next<0?width:end?(bars[next-1]?.[2]??0)+1:bars[next][1];
  }
  function heatColor(value,reference,alpha){
    const fraction=Math.min(1,Math.sqrt(value/reference));
    const stops=heatColors;
    const position=fraction*(stops.length-1),i=Math.min(stops.length-2,Math.floor(position));
    const f=position-i;
    const rgb=stops[i].map((v,j)=>Math.round(v+(stops[i+1][j]-v)*f));
    return "rgba("+rgb.join(",")+","+alpha+")";
  }
  function depthLayer(ctx,depth,axis,map,opacity){
    if(!axis)return 0;
    const {width,height}=map.chartRect;
    const first=axis.bars[0][0],last=axis.bars.at(-1)[0]+axis.seconds;
    const visible=(depth.segments??[]).filter(segment=>{
      const end=segment.end??(depth.fresh?Infinity:segment.last);
      const y=map.at(segment.price);
      return y>=0 && y<=height && segment.start<last&&end>=first&&Number.isFinite(segment.quantity)&&segment.quantity>0;
    });
    const reference=percentile(visible.map(s=>s.quantity),.95),alpha=opacity/100;
    let cells=0;
    for(const segment of visible){
      const y=map.at(segment.price);
      if(!Number.isFinite(y)||y<0||y>height)continue;
      const left=timeX(axis,segment.start,width);
      const observedEnd=segment.end??segment.last;
      const right=timeX(axis,observedEnd,width,true);
      const thickness=Math.min(5,Math.max(2,Math.abs(map.at(segment.price+(QDesk.isES(depth.symbol)?.25:.01))-y)));
      ctx.fillStyle=heatColor(segment.quantity,reference,.83*alpha);
      if(right>=left)ctx.fillRect(left,y-thickness/2,Math.max(1,right-left),thickness);
      if(segment.end===null&&depth.fresh){
        // This portion is a projection of the current resting level into the chart's right margin.
        ctx.fillStyle=heatColor(segment.quantity,reference,.62*alpha);
        ctx.fillRect(Math.max(left,right),y-thickness/2,Math.max(0,width-Math.max(left,right)),thickness);
      }
      cells++;
    }
    return cells;
  }
  function svg(parent,tag,attrs) {
    const n=document.createElementNS(ns,tag);
    for(const [key,value] of Object.entries(attrs))n.setAttribute(key,String(value));
    parent.append(n);return n;
  }
  // Keep direction/side semantics independent: color indicates inferred market
  // direction, solid/hollow indicates buy/sell (or debit/credit for a spread).
  function markerStyle(g) {
    const attrs={fill:g.fill?g.color:"none","fill-opacity":g.fill?1:0,stroke:g.color,
      "stroke-width":g.fill?1.4:2.2};
    if(g.dotted)attrs["stroke-dasharray"]="2 2";
    return attrs;
  }
  function futureGlyph(side) {
    return {color:side==="buy"?"#00864f":side==="sell"?"#c73145":"#717c89",
      fill:side==="buy",dotted:!["buy","sell"].includes(side)};
  }
  // Offset only visually colliding opposite fills, by at most 25 pixels.
  // The actual timestamp/price are unchanged; a leader points to the exact
  // anchor. Same-style prints keep their current density/hit cycling.
  function separateMarkers(markers,width,height) {
    const placed=[], grid=new Map(), cell=32;
    const shape=m=>m.glyph.fill?"solid":"hollow";
    const bucket=(x,y)=>Math.floor(x/cell)+"/"+Math.floor(y/cell);
    function collision(m,x,y) {
      const ix=Math.floor(x/cell),iy=Math.floor(y/cell);
      for(let i=ix-1;i<=ix+1;i++)for(let j=iy-1;j<=iy+1;j++){
        for(const p of grid.get(i+"/"+j)||[]){
          if(shape(p)!==shape(m)&&Math.hypot(x-p.x,y-p.y)<m.radius+p.radius+2)return true;
        }
      }
      return false;
    }
    // Draw solid markers first so a hollow ring is never unintentionally
    // covered by a later solid marker. Maintain premium priority within shape.
    for(const marker of [...markers].sort((a,b)=>Number(b.glyph.fill)-Number(a.glyph.fill)||b.radius-a.radius)){
      const ax=marker.x,ay=marker.y,laneHeight=marker.timeOnly?Math.min(30,height):height;
      let x=ax,y=ay;
      if(collision(marker,x,y)){
        outer:for(const distance of [12,18,25]){
          for(const [dx,dy] of [[1,0],[-1,0],[0,1],[0,-1],[.707,.707],[-.707,.707],[.707,-.707],[-.707,-.707]]){
            const nx=ax+distance*dx,ny=ay+distance*dy,rad=marker.radius+2;
            if(nx<rad||nx>width-rad||ny<rad||ny>laneHeight-rad||collision(marker,nx,ny))continue;
            x=nx;y=ny;break outer;
          }
        }
      }
      const p={...marker,x,y,anchorX:ax,anchorY:ay,offset:x!==ax||y!==ay};
      placed.push(p);
      const key=bucket(x,y);if(!grid.has(key))grid.set(key,[]);grid.get(key).push(p);
    }
    return placed;
  }
  function drawMarkers(layer,markers,r,hits) {
    for(const p of separateMarkers(markers,r.width,r.height)){
      if(p.offset){
        svg(layer,"line",{x1:p.anchorX,y1:p.anchorY,x2:p.x,y2:p.y,stroke:p.glyph.color,
          "stroke-width":1,"stroke-dasharray":"2 2","data-qd-bubble-leader":""});
        svg(layer,"circle",{cx:p.anchorX,cy:p.anchorY,r:1.4,fill:p.glyph.color,"data-qd-anchor":""});
      }
      svg(layer,"circle",{cx:p.x,cy:p.y,r:p.radius,...markerStyle(p.glyph),
        "data-qd-bubble-shape":p.glyph.fill?"solid":p.glyph.dotted?"unclear-or-spread":"hollow",
        "data-qd-bubble-side":p.item.side??"unknown", "data-qd-bubble-id":p.item.id});
      hits.push({item:p.item,x:r.left+p.x,y:r.top+p.y,r:p.radius,
        anchorX:r.left+p.anchorX,anchorY:r.top+p.anchorY,offset:p.offset});
    }
  }
  function drawLevels(layer, levels, map) {
    const r=map.chartRect, entries=new Map();
    for(const item of levels) {
      const y=map.at(item.price);
      if(!Number.isFinite(y)||y<5||y>r.height-5)continue;
      const old=entries.get(item.price);
      if(old){old.names.push(item.label);if(item.rank){old.gex=item;old.color=lineColors[item.kind];}continue;}
      entries.set(item.price,{y,gex:item.rank?item:null,color:lineColors[item.kind]??"#667c94",price:item.price,names:[item.label]});
    }
    const sorted=[...entries.values()].sort((a,b)=>a.y-b.y);
    let previous=-9;
    for(const [i,e] of sorted.entries()){
      svg(layer,"line",{x1:0,y1:e.y,x2:r.width,y2:e.y,stroke:e.color,"stroke-width":e.gex?1+2*e.gex.weight:1.35,"stroke-dasharray":e.gex?.rank===1?"none":"6 4"});
      const y=Math.max(previous+17,Math.min(e.y,r.height-9-17*(sorted.length-i-1)));
      previous=y;
      if(Math.abs(y-e.y)>2)svg(layer,"line",{x1:r.width-4,x2:r.width-4,y1:y,y2:e.y,stroke:e.color});
      const group=svg(layer,"g",{});
      const label=svg(group,"text",{x:r.width-11,y,fill:"#14283c","text-anchor":"end","dominant-baseline":"central",
        "font-size":11,"font-weight":700,"font-family":"system-ui"});
      label.textContent=e.names.join(" / ")+" · "+e.price.toFixed(2);
      const w=Math.min(r.width-6,label.getComputedTextLength()+14);
      const bg=svg(group,"rect",{x:r.width-w-4,y:y-8,width:w,height:16,rx:4,fill:"#f2f6fa","fill-opacity":0.80,stroke:e.color,"stroke-opacity":0.75});
      group.prepend(bg);
      if(e.gex)svg(group,"rect",{x:r.width-w-3,y:y+5,width:Math.max(2,(w-2)*e.gex.weight),height:2,fill:e.color});
    }
    return sorted.length;
  }

  function create() {
    const canvas=document.createElement("canvas"), layer=document.createElementNS(ns,"svg");
    layer.id="qd-live-overlay"; canvas.id="qd-heat-layer";
    for(const n of [canvas,layer]){
      n.style.cssText="position:fixed;pointer-events:none;z-index:2147483644;overflow:hidden;display:none";
      n.setAttribute("aria-hidden","true");document.documentElement.append(n);
    }
    layer.style.zIndex="2147483645";
    let hits=[], previousKey=null, lastResult=null, bubbleLayers=[];
    function clear() {
      canvas.style.display=layer.style.display="none";hits=[];previousKey=null;
    }
    function setBubbleOpacity(percent) {
      for(const layer of bubbleLayers)layer.style.setProperty("opacity",String(percent/100),"important");
    }
    function draw(map,axis,snapshot,mode,depth,depthVersion,showBubbles,bubbleOpacity,heatOpacity,profile) {
      const r=map.chartRect, dpr=Math.min(window.devicePixelRatio||1,3);
      // Price transform plus visible bars detect both panning and zooming, even if no data changed.
      const bars=axis?.bars ?? [];
      const basis=depth?.basis;
      const mapped=Number.isFinite(basis?.points)&&basis.asOf<=Date.now()/1000&&Date.now()/1000-basis.asOf<=45;
      const hideDealer=snapshot?.fast && !(Date.now()<=snapshot.dealer?.validUntil);
      const key=[mapped,hideDealer,r.left,r.top,r.width,r.height,dpr,map.at(0),map.at(1),axis?.seconds,
        bars.length,...(bars[0]??[]),...(bars[Math.floor(bars.length/2)]??[]),...(bars.at(-1)??[]),
        snapshot,mode,depthVersion,depth?.fresh,showBubbles,heatOpacity,profile];
      if(previousKey && key.every((v,i)=>v===previousKey[i]))return lastResult;
      previousKey=key;
      for(const n of [canvas,layer])Object.assign(n.style,{display:"block",left:r.left+"px",top:r.top+"px",width:r.width+"px",height:r.height+"px"});
      const w=Math.round(r.width*dpr),h=Math.round(r.height*dpr);
      if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;}
      layer.setAttribute("viewBox","0 0 "+r.width+" "+r.height);
      const ctx=canvas.getContext("2d");
      ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,r.width,r.height);
      layer.replaceChildren();hits=[];bubbleLayers=[];
      const visible=[], timeLane=[];
      for(const item of snapshot?.orders??[]) {
        const stamp=Date.parse(item.time)/1000;
        const bar=barAt(axis,stamp);
        if(!bar)continue;
        const x=bar[1]+(stamp-bar[0])/axis.seconds*(bar[2]-bar[1]);
        if(!item.spot){timeLane.push({item,x,y:15,bar,timeOnly:true});continue;}
        const y=map.at(item.spot);
        if(Number.isFinite(y)&&y>=0&&y<=r.height)visible.push({item,x,y,bar});
      }
      let cells=0;
      if(mode==="flow")cells=flowLayer(ctx,visible,r.height);
      if(mode==="depth"&&depth)cells=depthLayer(ctx,depth,axis,map,heatOpacity);
      let prices=hideDealer ? [] : snapshot?.levels??[];
      if(QDesk.isES(snapshot?.symbol))prices=mapped?prices.map(p=>({...p,label:"SPX "+p.label,price:Math.round((p.price+basis.points)*4)/4})):[];
      if(profile){
        const observations=[["POC",profile.poc],["VAH",profile.vah],["VAL",profile.val],
          ...(profile.nodes||[]).map(p=>["HVN",p]),...(profile.low_volume_nodes||[]).map(p=>["LVN",p])];
        prices=[...prices,...observations.filter(([,p])=>Number.isFinite(p)).map(([name,price])=>({label:"Observed "+name,price,kind:"profile"}))];
      }
      const levels=drawLevels(layer,prices,map);
      if(showBubbles && (visible.length || timeLane.length)){
        if(timeLane.length){
          svg(layer,"rect",{x:0,y:0,width:r.width,height:30,fill:"#15293c","fill-opacity":.85});
          visible.push(...timeLane);
        }
        // Fade the composited group so overlapping prints cannot build up to full opacity.
        const bubbleLayer=svg(layer,"g",{"data-qd-bubbles":""});
        bubbleLayers.push(bubbleLayer);
        setBubbleOpacity(bubbleOpacity);
        drawMarkers(bubbleLayer,visible.map(p=>({...p,
          radius:Math.min(11,3.5+2*Math.log2(Math.max(1,p.item.premium_usd/100000))),
          glyph:glyph(p.item)})),r,hits);
      }
      if(showBubbles && timeLane.length){
        const label=svg(layer,"text",{x:5,y:11,fill:"#eef7ff",stroke:"#15293c","stroke-width":2.6,
          "paint-order":"stroke","font-size":10,"font-weight":650,"font-family":"system-ui"});
        label.textContent="TIME ONLY · SPOT UNKNOWN";
      }
      if(showBubbles&&QDesk.isES(depth?.symbol)&&axis&&depth.prints?.length){
        const bubbleLayer=svg(layer,"g",{"data-qd-bubbles":"futures"});
        bubbleLayers.push(bubbleLayer);setBubbleOpacity(bubbleOpacity);
        const markers=[];
        for(const trade of depth.prints){
          const bar=barAt(axis,trade.t),y=map.at(trade.price);
          if(!bar||!Number.isFinite(y)||y<0||y>r.height)continue;
          const x=timeX(axis,trade.t,r.width),radius=Math.min(10,2+Math.log2(1+trade.size));
          const item={...trade,id:"es/"+trade.t,label:"Observed ES trade",kind:"future",time:trade.t*1000};
          markers.push({item,x,y,radius,glyph:futureGlyph(trade.side)});
        }
        drawMarkers(bubbleLayer,markers,r,hits);
      }
      lastResult={levels,prints:hits.length,cells,timeOnly:showBubbles?timeLane.length:0};return lastResult;
    }
    function near(x,y) {
      return hits.map(p=>({p,d:Math.hypot(p.x-x,p.y-y)})).filter(h=>h.d<=Math.max(8,h.p.r+3))
        .sort((a,b)=>a.d-b.d||a.p.r-b.p.r).map(h=>h.p);
    }
    const byIds=ids=>{const byId=new Map(hits.map(hit=>[hit.item.id,hit]));return ids.map(id=>byId.get(id)).filter(Boolean);};
    return {draw,clear,near,byIds,setBubbleOpacity};
  }
  globalThis.QDeskChart={create,chartTime,barAt,markerStyle,futureGlyph,separateMarkers};
})();
