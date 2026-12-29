const assert=require('node:assert/strict');
const {test}=require('node:test');
const ctx=require('../market_workspace/hedge_context.js');
const time=Date.parse('2026-12-28T14:31:00Z');
function setup(){
  const e={scope:'All DTE',cashSource:'Schwab',seen:time+2000,price:7000,cashChange:.1,gex:-100,model:'2.8.6',relationship:'Co-move',peer:{contract:'/MESH27',change:.2,source:'Schwab saved book midpoint'}};
  return [{mode:'Live',interval:'1m',ticker:'SPX',scope:e.scope,provider:e.cashSource,session:'2026-12-28',chartControls:{values:{price_hedge_context:true}},archive:{dates:['2026-12-28'],asof:time+3000,hedge:[e]}},{times:[time],bars:[1]}];
}
test('matches a saved decision to actual candle and labels inference',()=>{
  const [d,m]=setup(); const r=ctx(d,m);
  assert.equal(r.traces.length,1);assert.equal(r.traces[0].y[0],7000);
  assert.match(r.traces[0].hovertemplate,/Not an observed dealer hedge/);
  assert.match(r.message,/MESH27/);
});
test('no lookahead, wrong provider/scope, gaps or preview markers',()=>{
  for(const patch of [{seen:time+4000},{cashSource:'Other'},{scope:'wrong'},{seen:time-1}]){
    const [d,m]=setup();Object.assign(d.archive.hedge[0],patch);assert.equal(ctx(d,m).traces.length,0);
  }
  const [d,m]=setup();d.mode='Preview';assert.equal(ctx(d,m).visible,false);
});
