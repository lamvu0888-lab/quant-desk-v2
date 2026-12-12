// Annotate recorded samples without changing chart coordinates or intercepting chart gestures.
(() => {
  const signed=new Intl.NumberFormat("en-US",{signDisplay:"exceptZero",maximumFractionDigits:0});
  const clock=new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:true});
  function near(points,x){
    let lo=0,hi=points.length;
    while(lo<hi){
      const mid=(lo+hi)>>>1;
      if(points[mid].x<x)lo=mid+1;else hi=mid;
    }
    const left=points[lo-1],right=points[lo];
    const p=left&&(!right||x-left.x<right.x-x)?left:right;
    return p&&Math.abs(x-p.x)<=8?p:null;
  }
  function create(){
    const label=document.createElement("span"),dot=document.createElement("span");
    label.style.cssText="position:absolute;pointer-events:none;background:#173444f2;border:1px solid #85afba;color:white;border-radius:3px;padding:0 4px;white-space:nowrap;font:600 11px/14px system-ui;font-variant-numeric:tabular-nums";
    dot.style.cssText="position:absolute;pointer-events:none;width:5px;height:5px;border-radius:50%;border:1px solid #132a38";
    let plot=null,cursor=null,lastPoint=null,lastHover=false;
    function update(){
      if(!plot)return;
      const {points,r,top,h,y,fresh}=plot;
      const hover=cursor&&cursor.y>=top&&cursor.y<top+h&&cursor.x>=r.left&&cursor.x<r.left+r.width?near(points,cursor.x-r.left):null;
      const p=hover||points.at(-1);
      if(p===lastPoint&&!!hover===lastHover)return;
      lastPoint=p;lastHover=!!hover;
      const number=signed.format(p.value),stamp=clock.format((p.as_of??p.t)*1000)+" ET";
      label.textContent=hover?number+" · "+stamp:number;
      label.setAttribute("aria-label", "Recorded "+(plot.source||"ES")+" CVD "+number+" "+(plot.units||"contracts")+" at "+stamp);
      const py=y(p.value),width=label.offsetWidth;
      const x=p.x+7+width<=r.width?p.x+7:p.x-7-width;
      label.style.left=Math.max(0,x)+"px";
      label.style.bottom=Math.max(1,Math.min(h-16,h-py-8))+"px";
      dot.style.left=(p.x-2.5)+"px";dot.style.bottom=(h-py-2.5)+"px";
      dot.style.background=fresh?"#6fe1ec":"#aab5c3";
    }
    function bind(container,data){
      plot=data;lastPoint=null;
      if(!plot){label.remove();dot.remove();return;}
      container.append(dot,label);update();
    }
    function move(x,y){
      cursor=Number.isFinite(x)&&Number.isFinite(y)?{x,y}:null;
      update();
    }
    return {bind,move};
  }
  globalThis.QDeskCVDLabels={create};
})();
