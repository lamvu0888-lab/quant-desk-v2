// Chart-local overlay. It reads visible price-axis tick pixels only; never uses TradingView market data.
// If the tick mapping cannot be validated, drawings are hidden to prevent false placement.
(() => {
  const FONT = "12px -apple-system, BlinkMacSystemFont, Trebuchet MS, Roboto, sans-serif";
  const CHARS = "0123456789.,";
  function priceNumber(value){
    const text=value?.trim().replace(/(?<=\d)[\u00a0\u202f ](?=\d)/g,"") ?? "";
    if(/^\d{1,3}(?:,\d{3})+(?:\.\d{1,4})?$/.test(text))return Number(text.replaceAll(",",""));
    if(/^\d{1,3}(?:\.\d{3})+,\d{1,4}$/.test(text))return Number(text.replaceAll(".","").replace(",","."));
    if(/^\d{1,9}(?:[.,]\d{1,4})?$/.test(text))return Number(text.replace(",","."));
    return NaN;
  }
  function paintedTicks(canvas){
    let labels=[];
    canvas.addEventListener("quant-desk-axis-result",event=>{
      if(typeof event.detail!=="string"||event.detail.length>9000)return;
      try {
        const rows=JSON.parse(event.detail);
        if(Array.isArray(rows))labels=rows.slice(0,100);
      }catch{}
    },{once:true,signal:AbortSignal.timeout(100)});
    canvas.dispatchEvent(new CustomEvent("quant-desk-axis-read",{bubbles:true}));
    return labels.filter(row=>typeof row?.text==="string"&&Number.isFinite(row.y)&&row.y>=0&&row.y<=canvas.height)
      .map(row=>({price:priceNumber(row.text),y:row.y})).filter(row=>row.price>0);
  }
  const norm = (pixels,w,h) => {
    const out=[];
    for(let y=0;y<16;y++)for(let x=0;x<12;x++){
      const px=Math.min(w-1,Math.floor((x+.5)*w/12));
      const py=Math.min(h-1,Math.floor((y+.5)*h/16));
      out.push(pixels[py*w+px]?1:0);
    }
    return out;
  };
  const templates=[];
  for(const ch of CHARS){
    const c=document.createElement("canvas");c.width=24;c.height=24;
    const ctx=c.getContext("2d",{willReadFrequently:true});ctx.font=FONT;ctx.fillStyle="#000";ctx.fillText(ch,2,16);
    const img=ctx.getImageData(0,0,24,24).data;
    let minX=24,minY=24,maxX=-1,maxY=-1;
    for(let y=0;y<24;y++)for(let x=0;x<24;x++)if(img[(y*24+x)*4+3]>100){
      minX=Math.min(minX,x);minY=Math.min(minY,y);maxX=Math.max(maxX,x);maxY=Math.max(maxY,y);
    }
    if(maxX<0)continue;
    const w=maxX-minX+1,h=maxY-minY+1, bits=[];
    for(let y=minY;y<=maxY;y++)for(let x=minX;x<=maxX;x++)bits.push(img[(y*24+x)*4+3]>100);
    templates.push({ch,shape:norm(bits,w,h),ratio:w/h});
  }
  const recognize=(bits,w,h) => {
    const shape=norm(bits,w,h);let best=null;
    for(const t of templates){
      const ratio=w/h;
      let mismatch=Math.abs(ratio-t.ratio)*.18;
      for(let i=0;i<shape.length;i++)if(shape[i]!==t.shape[i])mismatch++;
      if(!best||mismatch<best.score)best={ch:t.ch,score:mismatch};
    }
    return best&&best.score<60?best.ch:null;
  };
  function ticks(canvas){
    const ctx=canvas.getContext("2d",{willReadFrequently:true}),w=canvas.width,h=canvas.height;
    if(!ctx||w<30||h<100||w>400||h>4000)return [];
    let img;try{img=ctx.getImageData(0,0,w,h).data;}catch{return [];}
    const bgIndex=(Math.min(h-1,5)*w+Math.min(w-1,5))*4;
    const background=(img[bgIndex]+img[bgIndex+1]+img[bgIndex+2])/3;
    const darkBackground=background<130;
    const ink=new Uint8Array(w*h),rows=new Uint16Array(h);
    for(let y=0;y<h;y++)for(let x=3;x<w-2;x++){
      const i=(y*w+x)*4,r=img[i],g=img[i+1],b=img[i+2],a=img[i+3];
      const gray=(r+g+b)/3;
      if((a>100&&(darkBackground?gray>background+28:gray<background-28)||
         img[bgIndex+3]<20&&a>100)&&
         Math.max(r,g,b)-Math.min(r,g,b)<25){ink[y*w+x]=1;rows[y]++;}
    }
    const bands=[];let start=-1;
    for(let y=0;y<=h;y++){
      if(y<h&&rows[y]>=2){if(start<0)start=y;}
      else if(start>=0){if(y-start>=5&&y-start<=35)bands.push([start,y-1]);start=-1;}
    }
    const found=[];
    for(const [top,bottom] of bands){
      const cols=new Uint16Array(w);
      for(let x=0;x<w;x++)for(let y=top;y<=bottom;y++)cols[x]+=ink[y*w+x];
      const parts=[];let left=-1;
      for(let x=0;x<=w;x++){
        if(x<w&&cols[x]>0){if(left<0)left=x;}
        else if(left>=0){parts.push([left,x-1]);left=-1;}
      }
      if(parts.length<3||parts.length>12)continue;
      let word="",valid=true;
      for(const [x0,x1] of parts){
        let y0=bottom,y1=top;
        for(let y=top;y<=bottom;y++)for(let x=x0;x<=x1;x++)if(ink[y*w+x]){y0=Math.min(y0,y);y1=Math.max(y1,y);}
        const bw=x1-x0+1,bh=y1-y0+1,pixels=[];
        for(let y=y0;y<=y1;y++)for(let x=x0;x<=x1;x++)pixels.push(ink[y*w+x]);
        const ch=recognize(pixels,bw,bh);
        if(!ch){valid=false;break;}word+=ch;
      }
      if(!valid)continue;
      const value=priceNumber(word),y=(top+bottom)/2;
      if(Number.isFinite(value))found.push({price:value,y});
    }
    return found;
  }
  function fit(points,axis,chart){
    // Require at least three consistent ticks and near-perfect linearity. Log/percent scales fail closed.
    if(points.length<4)return null;
    const tolerance=Math.max(1.5,axis.height/axis.getBoundingClientRect().height*1.5);
    let best=null;
    for(let i=0;i<points.length;i++)for(let j=i+1;j<points.length;j++){
      const a=points[i],b=points[j],slope=(b.y-a.y)/(b.price-a.price);
      if(!Number.isFinite(slope)||Math.abs(slope)<.01||Math.abs(slope)>1000)continue;
      const intercept=a.y-slope*a.price;
      const inliers=points.filter(p=>Math.abs(p.y-(slope*p.price+intercept))<tolerance);
      if(!best||inliers.length>best.length)best=inliers;
    }
    if(!best||best.length<4||best.length<Math.ceil(points.length*.6))return null;
    if(Math.max(...best.map(p=>p.y))-Math.min(...best.map(p=>p.y))<axis.height*.25)return null;
    const meanP=best.reduce((s,p)=>s+p.price,0)/best.length;
    const meanY=best.reduce((s,p)=>s+p.y,0)/best.length;
    const numerator=best.reduce((s,p)=>s+(p.price-meanP)*(p.y-meanY),0);
    const denominator=best.reduce((s,p)=>s+(p.price-meanP)**2,0);
    const slope=numerator/denominator,intercept=meanY-slope*meanP;
    if(!Number.isFinite(slope)||best.some(p=>Math.abs(p.y-(slope*p.price+intercept))>tolerance))return null;
    const axisRect=axis.getBoundingClientRect(),chartRect=chart.getBoundingClientRect();
    const factor=axisRect.height/axis.height;
    return {chartRect, at:price=>axisRect.top+(slope*price+intercept)*factor-chartRect.top};
  }
  function locate(){
    const chart=document.querySelector(".chart-gui-wrapper");
    if(!chart)return null;
    const c=chart.getBoundingClientRect();
    if(c.width<150||c.height<120)return null;
    const axes=[...document.querySelectorAll(".price-axis canvas")].filter(axis=>{
      const a=axis.getBoundingClientRect();
      return a.width>=24&&Math.abs(a.top-c.top)<=5&&Math.abs(a.height-c.height)<=5&&
        (Math.abs(a.left-c.right)<=6||Math.abs(a.right-c.left)<=6);
    });
    for(const read of [paintedTicks,ticks])for(const axis of axes){
      const result=fit(read(axis),axis,chart);
      if(result)return result;
    }
    return null;
  }
  globalThis.quantDeskPriceOverlay={locate};
})();
