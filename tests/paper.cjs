// Replay the genuine ledger and normalization with synthetic authenticated-frame shapes only.
const test = require('node:test'), assert = require('node:assert/strict'), fs = require("node:fs"),vm=require('node:vm');
globalThis.crypto??=require('node:crypto').webcrypto;
require('../executor-extension/flow.js');require('../executor-extension/pad-intent.js');
const ledger=vm.runInThisContext(fs.readFileSync(__dirname+'/../executor-extension/ledger.js','utf8')+'\nQDLedger;');
function fixture(root="SPY",option_type="CALL"){
  const t=Date.now(),contract={root,expiration:"2027-01-15",strike:722,option_type,
    settlement:root==='SPX'?'AM':root==='SPXW'?'PM':'PHYSICAL',multiplier:100};
  const instrument_id=root+"270115"+option_type[0]+"00722000";
  const underlying=root==='SPXW'?'SPX':root;
  const raw={schema_version:'1.0',instrument_id,contract,underlying,environment:"MOCK",execution_mode:"MOCK",
    signal_id:'paper-test-0',strategy:"EMA",action:"ENTER_"+option_type,order_type:"LIMIT",limit:1.20,quantity:1,
    permissions:["MOCK_LONG"],seq:1,created:t-10,market_time:t-50,_sent:t-3,signal_validity_seconds:5,
    reference_bid:1.23,reference_ask:1.26,maximum_entry_price:1.26,underlying_price:722,score:70,
    accounts:["MOCK-001"],source:"Paper snapshot",regime:"trend",stop:option_type==='CALL'?721:723,target:option_type==='CALL'?724:720};
  const state={seq:1,source_ok:true,paper:true,connected:true,halt:false,mode:'Observer',wall:t,now:t,
    targets:raw.accounts,policy:{age:2500,ttl:5000,rr:1,adverse:.1,spread:.35,liquidity:1,fee:.65,score:60,contracts:2},
    accounts:{"MOCK-001":{id:"MOCK-001",status:"ACTIVE",cash:50000,room:2000,positions:{},symbols:[underlying],types:["LIMIT"],limits:{}}},
    book:{[instrument_id]:{instrument_id,contract:{...contract},underlying,at:t-50,eligible:true,bid_size:2,ask_size:3,
      spot:722,regime:"trend",bid:1.23,ask:1.26}},paused:[],orders:[],seen:[raw],events:[],plans:["Paper"],sizes:[50000]};
  return {state,raw,t};
}
async function project(root,right){
  const {state,raw,t}=fixture(root,right);
  const journal=ledger.create({get:async()=>({}),set:async()=>{},setAccessLevel:async()=>{}});
  const frame=journal.stream();
  await frame({...state,seq:0,seen:[]},t-1);
  const accepted=await frame(state,t);
  assert.ok(accepted.has(raw.signal_id));
  const cmd={channel:"qd-ledger",v:1,op:"reserve",id:raw.signal_id,data:{kind:"paper",platform:"local",start:t}};
  const r=await journal.dispatch(cmd);
  assert.equal(r.fresh,true);
  assert.equal((await journal.dispatch(cmd)).error,"duplicate");
  return QDPadIntent.paper(raw,state,r.rows[0].arrival);
}
if(process.argv[2]==='--fixture'){
  project("SPXW","PUT").then(x=>console.log(JSON.stringify(x)));
}else{
  for(const root of ['SPY','SPX','SPXW','QQQ'])for(const right of ['CALL','PUT']){
    test('Observer '+root+' '+right,async()=>{
      const p=await project(root,right);
      assert.equal(p.code,root+'270115'+right[0]+'00722000');
      assert.equal(p.limit_price,1.2);
      assert.equal(p.order_side,'BUY TO OPEN');
      assert.equal(p.environment,'MOCK');
      assert.equal(p.source,'Paper snapshot');
      assert.doesNotMatch(JSON.stringify(p),/MOCK-001|account|token|permission|position|rationale/);
    });
  }
  for (const [label,edit] of Object.entries({
    halt:(r,s)=>s.halt=true,live:r=>r.environment='LIVE',badid:r=>r.instrument_id='SPXW270115C00722000',
    stale:r=>r.market_time-=2600,contract:r=>r.contract.option_type='PUT',right:r=>r.action="ENTER_PUT",
    qty:r=>r.quantity=3,ask:r=>r.limit=2,account:(r,s)=>s.targets=['MOCK-002'],market:r=>r.order_type='MARKET',
    lowScore:r=>r.score=20,strategy:(r,s)=>s.strategies={EMA:{score:75}},paused:(r,s)=>s.paused=['EMA'],
    funding:(r,s)=>s.accounts['MOCK-001'].room=1,blocked:(r,s)=>s.accounts['MOCK-001'].limits={debit:50},
    bad_book:(r,s)=>s.book[r.instrument_id].bid_size=0,conflict:r=>r.destination='test',
    qtyrisk:(r,s)=>s.policy.contracts=0,no_position:r=>r.action='SELL_TO_CLOSE',
    invalid_sent:r=>delete r._sent,unpaired:(r,s)=>s.connected=false,wrongsource:r=>r.source='Other',
  })){
    test('reject '+label,()=>{const {raw,state,t}=fixture();edit(raw,state);assert.throws(()=>QDPadIntent.paper(raw,state,t));});
  }
}
