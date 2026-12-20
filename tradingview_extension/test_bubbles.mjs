import fs from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";

class Node {
  constructor(tag){this.tag=tag;this.children=[];this.attributes={};this.style={setProperty(k,v){this[k]=v;}};}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(){this.children=[];}
  setAttribute(k,v){this.attributes[k]=String(v);}
  getContext(){return {setTransform(){},clearRect(){}};}
}
const root=new Node("html");
const ctx=vm.createContext({Intl,Date,console,document:{documentElement:root,createElement:tag=>new Node(tag),createElementNS:(_,tag)=>new Node(tag)},window:{devicePixelRatio:1}});
for(const file of ["common.js","spreads.js","chart_layers.js"])vm.runInContext(fs.readFileSync(new URL(file,import.meta.url),"utf8"),ctx);
const {markerStyle,futureGlyph,separateMarkers,create}=ctx.QDeskChart;
for(const [type,side,fill,color] of [["call","bought",true,"#00864f"],["put","sold",false,"#00864f"],["put","bought",true,"#c73145"],["call","sold",false,"#c73145"]]){
  const g=ctx.QDesk.glyph(type,side), a=markerStyle(g);
  assert.equal(a.fill,fill?color:"none");assert.equal(a["fill-opacity"],fill?1:0);
  assert.equal(a.stroke,color);
}
assert.equal(markerStyle(futureGlyph("sell")).fill,"none","ES sells must not be filled");
assert.equal(markerStyle(futureGlyph("buy")).fill,"#00864f");
assert.equal(markerStyle(futureGlyph("unknown"))["stroke-dasharray"],"2 2");
assert.equal(markerStyle(ctx.QDesk.glyph("put","mid")).fill,"none");
const m=(id,fill,x,y)=>({item:{id},glyph:{fill,color:"#00864f"},radius:8,x,y});
let out=separateMarkers([m("buy",true,150,100),m("sell",false,150,100)],400,250);
assert.equal(out[0].offset,false);
assert.equal(out[1].offset,true);
assert.equal(out[1].anchorX,150);assert.equal(out[1].anchorY,100);
assert(Math.hypot(out[1].x-out[0].x,out[1].y-out[0].y)>=18);
assert(Math.hypot(out[1].x-150,out[1].y-100)<=25.001);
out=separateMarkers([m("buy",true,150,100),m("buy2",true,150,100)],400,250);
assert(out.every(p=>!p.offset));
const chart=create(),t=1797861600,r={left:10,top:20,width:400,height:250},axis={seconds:60,bars:[[t,100,160]]},map={chartRect:r,at:p=>100-(p-6000)*4};
const item=(id,type,side)=>({id,type,side,premium_usd:1000000,time:new Date((t+5)*1000).toISOString(),spot:6000});
const snapshot={symbol:"SPY",orders:[item("cb","call","bought"),item("ps","put","sold"),item("pb","put","bought"),item("cs","call","sold")]};
const depth={symbol:"ES1!",prints:[{side:"buy",t:t+10,price:6001,size:5},{side:"sell",t:t+11,price:6001,size:5}]};
chart.draw(map,axis,snapshot,"off",depth,1,true,65,55,null);
const layer=root.children.find(x=>x.id==="qd-live-overlay");
const groups=layer.children.filter(x=>Object.hasOwn(x.attributes,"data-qd-bubbles"));
assert.equal(groups.length,2);
const circles=groups.flatMap(g=>g.children.filter(x=>Object.hasOwn(x.attributes,"data-qd-bubble-id")));
for(const marker of circles){
 const a=marker.attributes;
 const buy=["buy","bought"].includes(a["data-qd-bubble-side"]);
 assert.equal(a["fill-opacity"],buy?"1":"0");
 assert.equal(a.fill==="none",!buy);
}
assert(groups[0].children.some(x=>Object.hasOwn(x.attributes,"data-qd-bubble-leader")));
const hit=chart.byIds(["ps"])[0];
assert.equal(hit.item.spot,6000);assert.equal(hit.anchorY,120);assert(hit.offset);
chart.setBubbleOpacity(35);
assert(groups.every(g=>g.style.opacity==="0.35"),"slider updates both layers");
console.log("Passed exact option/futures buy-sell styling, overlap leader anchors, hit-test mapping and both opacity groups.");
