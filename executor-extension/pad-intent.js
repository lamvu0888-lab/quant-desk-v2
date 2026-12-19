"use strict";
// Mapping only. The mock companion never receives account labels, gateway
// frames, strategy notes, permissions or the pair secret.
(() => {
  const number=Number.isFinite;
  const known=new Set(["SPY","QQQ","SPX","SPXW"]);
  const check=(ok,reason)=>{if(!ok)throw Error(reason);};
  function observer(f){
    const a=f?.accounts?.[f?.targets?.[0]];
    return f?.mode==="Observer" && f.paper===true && f.connected===true && f.source_ok===true &&
      f.halt===false && f.targets?.length===1 && a?.status==="ACTIVE" && Number.isSafeInteger(f.seq);
  }
  function map(s,bid,ask,received,validated){
    check(!s.historical && known.has(s.symbol) && s.order_type==="LIMIT","UNSUPPORTED");
    check([bid,ask].every(v=>number(v)&&v>0&&Math.round(v*100)/100===v)&&bid<=ask,"QUOTE");
    check(s.created<=received&&received<=validated&&validated<s.expires,"EXPIRED");
    return Object.freeze({
      id:s.id,created:s.created,expires:s.expires,strategy:s.strategy,symbol:s.symbol,code:s.code,
      expiration:s.expiration,strike:s.strike,option_type:s.option_type,order_side:s.order_side,
      quantity:s.quantity,order_type:s.order_type,limit_price:s.limit_price,
      reference_bid:bid,reference_ask:ask,environment:"MOCK",source:s.demo?"Demo":"Paper snapshot",
      zone:"America/New_York",evidence:"OCC+terms",received,validated
    });
  }
  function demo(fields){
    check(Object.keys(fields).sort().join(",")==="expiration,limit_price,option_type,order_side,quantity,strike,symbol","SCHEMA");
    const created=Date.now();
    const raw={...fields,id:"demo-"+crypto.randomUUID(),kind:"option",strategy:"Bid rehearsal",
      demo:true,created,expires:created+30000,order_type:"LIMIT"};
    const v=QDFlow.validate(raw,{demo:true,platform:"local"});
    check(v.ok,v.code);
    return map(v.signal,1.23,1.26,created,Date.now());
  }
  function paper(raw,state,arrival){
    check(observer(state)&&raw.accounts?.[0]===state.targets[0] && !raw._handled,"OBSERVER");
    check(typeof raw.strategy==="string" && raw.strategy.trim() && Number.isSafeInteger(raw._sent),"SCHEMA");
    const now=Date.now(),a=state.accounts[state.targets[0]],q=state.book[raw.instrument_id];
    const v=QDFlow.validate(raw,{demo:false,platform:"local",state,now});
    check(v.ok,v.code);
    check(raw.order_type==="LIMIT" && a.types.includes("LIMIT") && a.symbols.includes(raw.underlying) &&
      !state.paused.includes(raw.strategy) && !state.orders.some(o=>o.status==="UNKNOWN" || o.left>0&&!["CANCELLED","REJECTED"].includes(o.status)),"RESTRICTED");
    const p={...state.policy};
    for (const policy of [a.limits,state.strategies?.[raw.strategy]??{}]){
      check(policy && typeof policy==="object"&&!Array.isArray(policy),"POLICY");
      for(const [k,val] of Object.entries(policy)){
        if(val==null && ["daily","debit"].includes(k))continue;
        check(number(val)&&val>=0,"POLICY");
        const tighter=["score","liquidity","rr","fee"].includes(k)?Math.max:Math.min;
        p[k]=p[k]==null?val:tighter(p[k],val);
      }
    }
    check(["ttl","age","spread","liquidity","score","contracts","fee"].every(k=>number(p[k])&&p[k]>=0),"POLICY");
    check(q.bid===raw.reference_bid && q.ask===raw.reference_ask && q.at===raw.market_time &&
      q.ask-q.bid<=p.spread+1e-8 && Math.min(q.bid_size,q.ask_size)>=Math.max(1,p.liquidity),"QUOTE");
    const expires=Math.min(v.signal.expires,raw.created+p.ttl,raw.market_time+p.age);
    check(now<expires && Math.abs(state.wall-now)<3500,"EXPIRED");
    if (v.signal.order_side==="BUY TO OPEN"){
      const cost=raw.quantity*(raw.limit*100+2*p.fee);
      const room=p.daily==null?a.room:Math.min(a.room,p.daily+Math.min(0,a.today));
      const dir=raw.contract.option_type==="CALL"?1:-1,risk=dir*(q.spot-raw.stop);
      check(!Object.keys(a.positions).length && raw.quantity<=p.contracts && raw.score>=p.score &&
        number(a.cash)&&cost<=a.cash && number(room)&&cost<room && (p.debit==null||cost<=p.debit) &&
        (raw.risk_budget==null||cost<=raw.risk_budget) && q.ask<=raw.maximum_entry_price &&
        raw.limit<=raw.reference_ask && q.regime && q.regime!=="UNKNOWN" && q.regime===raw.regime &&
        [raw.stop,raw.target,raw.underlying_price,q.spot].every(number)&&risk>0&&
        dir*(raw.target-q.spot)>=risk*p.rr && dir*(raw.underlying_price-q.spot)<=raw.underlying_price*p.adverse/100,
        "RISK");
    } else {
      const pos=Object.values(a.positions).filter(r=>r.code===raw.instrument_id);
      check(pos.length===1&&pos[0].qty>=raw.quantity,"POSITION");
    }
    return map({...v.signal,expires},q.bid,q.ask,arrival,Date.now());
  }
  globalThis.QDPadIntent=Object.freeze({demo,paper,observer});
})();
