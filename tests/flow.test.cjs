'use strict';
// Pure domain tests. No Chrome, accounts, network or wall-clock market access.
const test = require('node:test');
const assert = require('node:assert/strict');
const flow = require('../executor-extension/flow.js');
const T = Date.UTC(2026, 11, 18, 15);
const ctx = { now:T, platform:'local', demo:true };
const demo = (props={}) => ({
  id:'demo-local-1', strategy:'Demo', demo:true, created:T-10, expires:T+120000,
  symbol:'SPY', kind:'option', expiration:'2026-12-21', option_type:'CALL', strike:726,
  order_side:'BUY TO OPEN', quantity:1, order_type:'LIMIT', limit_price:1.23, time_in_force:'DAY',
  ...props
});
const fromDemo = props => flow.validate(demo(props), ctx).signal;
const paperCtx = {now:T, demo:false, platform:'vanquish'};
const paper = (props={})=>({
  schema_version:'1.0',environment:'MOCK',execution_mode:'MOCK',source:'Paper snapshot',
  seq:1,signal_id:'paper-a-0',position_id:'a',strategy:'Pullback',instrument_id:'SPY261218C00726000',
  contract:{root:'SPY',expiration:'2026-12-18',strike:726,option_type:'CALL',multiplier:100,settlement:'PHYSICAL'},
  underlying:'SPY',permissions:['MOCK_LONG'],accounts:['MOCK-001'],action:'ENTER_CALL',quantity:2,
  order_type:'LIMIT',limit:1.25,trigger:null,created:T,market_time:T-100,
  signal_validity_seconds:5,reference_bid:1.20,reference_ask:1.25,maximum_entry_price:1.25,
  ...props
});
const run = (steps,perform,options={}) =>
  flow.run(steps,fromDemo(),{now:()=>T,perform,...options});
const echo = async (step,expected) => ({ok:true,value:expected});

for (const symbol of ['SPY','QQQ','SPX','SPXW','AAPL']) {
  for (const option_type of ['CALL','PUT']) {
    test('exact OCC and full demo readback '+symbol+' '+option_type, async()=>{
      const s=fromDemo({symbol,option_type,strike:728.125});
      assert.equal(s.code,symbol+'261221'+option_type[0]+'00728125');
      const sim=flow.local(s,{now:()=>T});
      assert.equal(sim.complete().ok,false);
      const result=await flow.run(flow.plan(s),s,{perform:sim.perform,now:()=>T});
      assert.equal(result.ok,true,result.error);
      const {ticket,verified,quote}=sim.snapshot();
      assert.equal(verified,true);
      assert.equal(ticket.code,s.code);
      assert.equal(quote.code,s.code);
      for(const field of ['symbol','expiration','strike','option_type','order_side','order_type','limit_price','quantity','time_in_force'])
        assert.equal(ticket[field],s[field]);
      assert.equal(sim.complete().ok,true);
      assert.equal(sim.complete().ok,false);
    });
  }
}

for (const symbol of ['MES','MNQ']) {
  for (const order_side of ['LONG','SHORT']) {
    test('local futures '+symbol+' '+order_side,async()=>{
      const raw=demo({symbol,kind:'future',order_side,expiration:'2027-03-19',
        strike:null,option_type:null,limit_price:5045.25});
      const {signal:s}=flow.validate(raw,ctx);
      assert.equal(s.code,symbol+'20270319');
      assert.equal(flow.validate(raw,{...ctx,platform:'tradovate'}).ok,false);
      assert.equal(flow.validate(raw,{...ctx,platform:'vanquish'}).ok,false);
      assert.equal(flow.validate({...raw,limit_price:5045.22},ctx).ok,false);
      const sim=flow.local(s,{now:()=>T});
      const result=await flow.run(flow.plan(s),s,{perform:sim.perform,now:()=>T});
      assert.equal(result.ok,true,result.error);
      assert.equal(sim.snapshot().ticket.order_side,order_side);
      assert.equal(sim.complete().ok,true);
    });
  }
}

test('sell to close is exit-only, a local example seeds its own position', async()=>{
  const s=fromDemo({order_side:'SELL TO CLOSE',quantity:2});
  const sim=flow.local(s,{now:()=>T});
  assert.equal(s.intent,'EXIT');
  assert.equal(sim.snapshot().position,2);
  const r=await flow.run(flow.plan(s),s,{perform:sim.perform,now:()=>T});
  assert.equal(r.ok,true);
  assert.equal(sim.complete().ok,true);
  assert.equal(sim.snapshot().position,0);
});

test('demo cannot cross platform, permission, price or expiry boundaries',()=>{
  const nv={...ctx,platform:'vanquish'};
  for (const change of [{created:T+5},{expires:T},{expires:T+300001},{id:'paper-real-1'},
    {strike:0},{strike:726.0123},{expiration:'2027-02-29'},{symbol:'SPXW',code:'SPX261221C00726000'},
    {symbol:'SPXW',option_type:'C'},{limit_price:1.002},{limit_price:0},{quantity:0},{quantity:2.2},
    {order_type:'STOP'},{order_side:'SELL TO OPEN'},{direction:'SHORT'},{demo:false},
    {strategy:'<script>'},{url:'other'},{legs:[]},{intent:'EXIT'},{destination:'live'}])
    assert.equal(flow.validate(demo(change),nv).ok,false,JSON.stringify(change));
  assert.equal(flow.validate(demo(),paperCtx).ok,false);
  assert.equal(flow.validate(demo({symbol:'NVDA'}),nv).ok,false);
  assert.equal(flow.validate(demo(),{...ctx,platform:'mystery'}).ok,false);
  assert.equal(flow.validate(demo({expiration:'2026-12-17'}),nv).signal.historical,true);
});

test('validate paper with exact terms, settlement and tightest deadlines',()=>{
  const raw=paper({stop:721.2});
  const result=flow.validate(raw,paperCtx);
  assert.equal(result.ok,true,result.error);
  assert.equal(result.signal.expires,T+2400);
  assert.equal(result.signal.stop,721.2);
  assert.equal(result.signal.order_side,'BUY TO OPEN');
  assert.equal(result.signal.code,raw.instrument_id);
  assert.equal(JSON.stringify(result).includes('MOCK-001'),false);
  assert.equal(Object.isFrozen(result.signal),true);
  const state={paper:true,connected:true,mode:'Observer',source_ok:true,book:{[raw.instrument_id]:{...raw,eligible:true}},policy:{ttl:1000,age:650}};
  assert.equal(flow.validate(raw,{...paperCtx,state}).signal.expires,T+550);
  state.book[raw.instrument_id].eligible=false;
  assert.equal(flow.validate(raw,{...paperCtx,state}).ok,false);
  const exit=flow.validate(paper({action:'SELL_TO_CLOSE',order_type:'MARKET'}),paperCtx);
  assert.equal(exit.signal.limit_price,null);
  assert.equal(exit.signal.intent,'EXIT');
  assert.throws(()=>flow.local(result.signal));
  for(const change of [{limit:2.12},{action:'ENTER_PUT'},{trigger:2},{market_time:T-2500},
    {market_time:T+3},{created:T+200},{signal_validity_seconds:0},{order_type:'STOP'},
    {action:'SELL_TO_CLOSE',order_type:'MARKET',limit:9.99},{permissions:['MOCK_LONG','OTHER']},
    {accounts:['MOCK-001','MOCK-002']},{reference_bid:2.2},{quantity:3},{execution_mode:'LIVE'},
    {environment:'LIVE'},{underlying:'SPX'},{demo:true},{adapter:'site'},{signal_id:''},
    {contract:{...raw.contract,settlement:'PM'}},{instrument_id:'SPY261218P00726000'},
    {instrument_id:'SPY261218C00727000'}, {instrument_id:'SPY261221C00726000'}])
    assert.equal(flow.validate(paper(change),paperCtx).ok,false,JSON.stringify(change));
});

test('same strike SPXW is distinct from SPX, including same-day paper expiry',()=>{
  const weekly=paper({instrument_id:'SPXW261218C07000000',underlying:'SPX',
    contract:{...paper().contract,root:'SPXW',strike:7000,settlement:'PM'}});
  assert.equal(flow.validate(weekly,paperCtx).ok,true);
  assert.equal(flow.validate({...weekly,instrument_id:'SPX261218C07000000'},paperCtx).ok,false);
  assert.equal(flow.validate({...weekly,instrument_id:'SPX261218C07000000',
    contract:{...weekly.contract,root:'SPX',settlement:'AM'}},paperCtx).ok,false);
});

test('perform never receives unvalidated inputs, static substitutions or arbitrary commands',async()=>{
  let calls=0;
  const perform=()=>{calls++;return {ok:true,value:'SPY'};};
  for(const steps of [[],[{action:'evaluate',field:'symbol'}],[{action:'enter',field:'symbol',expected:'SPX'}],
    [{action:'verify',field:'symbol'},{action:'submit',field:'quantity'}],
    [{action:'branch',field:'symbol',ifTrue:0,ifFalse:1}],[{action:'read',field:'account'}],
    [{action:'verify',field:'strike',retries:100}],[{action:'enter',field:'quantity',retries:1}]])
    assert.equal((await run(steps,perform)).ok,false);
  const step=[{action:'read',field:'symbol'}];
  assert.equal((await flow.run(step,{...fromDemo()},{now:()=>T,perform})).ok,false);
  assert.equal(calls,0);
});

test('check exact quote and retain original limit comparison without repricing',async()=>{
  const s=fromDemo();
  const read=async value=>run([{action:'read',field:'quote'}],async()=>({ok:true,value}));
  const good={code:s.code,bid:1.25,ask:1.35,capturedAt:T};
  const ok=await read(good);
  assert.equal(ok.ok,true);
  assert.equal(ok.results[0].value.outsideLimit,true);
  assert.equal(s.limit_price,1.23);
  for(const change of [{bid:1.4},{ask:null},{bid:0},{capturedAt:T-3000},{code:s.code.replace('SPY','QQQ')}])
    assert.equal((await read({...good,...change})).ok,false);
});

test('bounded retries for read failures, verified postconditions, no retry of mismatches',async()=>{
  let n=0;
  const steps=[{action:'verify',field:'symbol',retries:1}];
  const r=await run(steps,async()=> ++n===1?{ok:false,code:'MISSING'}:{ok:true,value:'SPY',recovered:true,confidence:0.92});
  assert.equal(r.ok,true);
  assert.equal(r.results[0].attempts,2);
  assert.equal(r.results[0].recovered,true);
  let m=0;
  const wrong=await run(steps,async()=>{m++;return {ok:true,value:'SPX'};});
  assert.equal(wrong.ok,false);
  assert.equal(m,1);
  assert.equal(wrong.results[0].code,'MISMATCH');
  assert.equal((await run([{action:'enter',field:'symbol'}],async()=>({ok:true}))).ok,false);
});

test('branch can select a safe forward path, no replay of skipped actions',async()=>{
  const steps=[{action:'branch',field:'symbol',ifTrue:2,ifFalse:1},
    {action:'manual',field:'chain'},{action:'compare',field:'symbol'}];
  const r=await run(steps,echo);
  assert.equal(r.ok,true);
  assert.deepEqual(r.results.map(x=>x.index),[0,2]);
  const bad=await run(steps,async()=>({ok:true,value:'QQQ'}));
  assert.equal(bad.ok,false);
  assert.equal(bad.results[1].code,'MANUAL');
  const stop=await run([{action:'stop',field:'chain'}],echo);
  assert.equal(stop.ok,false);
});

test('timeout, lock and expiry prevent late or queued steps',async()=>{
  let calls=0,child;
  const r=await run([{action:'read',field:'symbol',timeout:40},{action:'navigate',field:'chain'}],
    async (step,expected,signal)=>{child=signal;calls++;return new Promise(()=>{});});
  assert.equal(r.results[0].code,'TIMEOUT');
  assert.equal(child.aborted,true);
  const lock=new AbortController();
  const promise=run([{action:'read',field:'symbol'}],async()=>{calls++;return new Promise(()=>{});},{signal:lock.signal});
  setTimeout(()=>lock.abort(),10);
  assert.equal((await promise).results[0].code,'CANCELLED');
  assert.equal(calls,2);
  let now=T;
  const expired=await run([{action:'read',field:'symbol'}],async()=>{now+=125000;return {ok:true,value:'SPY'};},{now:()=>now});
  assert.equal(expired.ok,false);
  assert.equal(expired.results[0].code,'EXPIRED');
});

test('unexpected failure produces a bounded diagnostic without exposing private text',async()=>{
  for(const perform of [async()=>{throw Error('private-label');},
      async()=>({ok:false,error:'private-label'}),async()=>({ok:true,value:'private-label'})]){
    const r=await run([{action:'verify',field:'symbol'}],perform);
    assert.equal(r.ok,false);
    assert.equal(JSON.stringify(r).includes('private-label'),false);
  }
});

test('duplicate receipt and a second account can never validate as current',()=>{
  const raw=paper();
  assert.equal(flow.validate(raw,{...paperCtx,seen:new Set([raw.signal_id])}).code,'DUPLICATE');
  const state={paper:true,connected:true,mode:'Observer',source_ok:true,targets:['MOCK-001'],
    book:{[raw.instrument_id]:{...raw,eligible:true}},seen:[raw,raw]};
  assert.equal(flow.validate(raw,{...paperCtx,state}).code,'DUPLICATE');
  state.seen=[raw];
  state.targets.push('MOCK-002');
  assert.equal(flow.validate(raw,{...paperCtx,state}).ok,false);
});

test('untrusted website ticket writes cannot reach an adapter, even if misconfigured',async()=>{
  let calls=0;
  const s=flow.validate(demo(),{...ctx,platform:'vanquish'}).signal;
  const options={now:()=>T,perform:async(step,value)=>{calls++;return {ok:true,value};}};
  for(const field of ['quantity','order_side','limit_price','time_in_force','order_type']){
    const r=await flow.run([{action:'enter',field}],s,options);
    assert.equal(r.ok,false);
  }
  const ticket={field:'symbol',scope:'ticket'};
  assert.equal((await flow.run([{action:'enter',field:'symbol',element:ticket}],s,options)).ok,false);
  assert.equal(calls,0);
});

test('only high confidence non-ticket navigation can recover',async()=>{
  for(const [field,confidence] of [['symbol',0.89],['quantity',1],['strike',1],['symbol',undefined]]){
    const r=await run([{action:'verify',field}],async(step,value)=>({ok:true,value,recovered:true,confidence}));
    assert.equal(r.ok,false);
  }
});

test('simulation completion cannot outlive expiry, cancellation or a failed workflow',async()=>{
  const s=fromDemo();
  let t=T;
  for(const why of ['expired','aborted','manual']){
    const sim=flow.local(s,{now:()=>t});
    const steps=flow.plan(s);
    if (why==='manual') steps.push({action:'manual'});
    const controller=new AbortController();
    const r=await flow.run(steps,s,{signal:controller.signal,perform:sim.perform,now:()=>t});
    assert.equal(r.ok,why!=='manual');
    if (why==='expired') t=s.expires;
    if (why==='aborted') controller.abort();
    assert.equal(sim.complete().ok,false,why);
    t=T;
  }
});

test('a wait cannot extend a signal lifetime and clear/select use pinned variables',async()=>{
  const steps=['locate','wait','state','scroll','clear','select','enter','compare','read','verify']
    .map(action=>({action,field:'symbol',expected:'$symbol'}));
  const seen=[];
  const r=await run(steps,async(step,expected)=>{
    seen.push([step.action,expected]);
    return {ok:true,value:expected};
  });
  assert.equal(r.ok,true);
  assert.deepEqual(seen,steps.map(step=>[step.action,step.action==='clear'?'':'SPY']));
});
