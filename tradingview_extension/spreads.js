(() => {
  const tagged=item=>["spread","complex"].includes(item.condition);
  const neutral=()=>({color:"#717c89",fill:false,dotted:true});
  function glyph(item){
    if(item.legs){
      if(!item.direction)return neutral();
      return {color:item.direction==="bullish"?"#00864f":"#c73145",fill:item.cash_flow==="debit",dotted:true};
    }
    return tagged(item)?neutral():QDesk.glyph(item.type,item.side);
  }
  function root(contract){
    return contract?.match(/^(?:O:)?([A-Z0-9.]+?)\d{6}[CP]\d{8}$/)?.[1]??null;
  }
  function combine(legs){
    const first=legs[0],gross=legs.reduce((sum,l)=>sum+l.premium_usd,0);
    let name="complex",direction=null,cash_flow=null,net=null;
    const bought=legs.find(l=>l.side==="bought"),sold=legs.find(l=>l.side==="sold");
    const vertical=legs.length===2 && bought && sold && bought.side_checked && sold.side_checked &&
      bought.expiry===sold.expiry && bought.type===sold.type && bought.strike!==sold.strike &&
      bought.strike && sold.strike && root(bought.contract) && !/\d$/.test(root(bought.contract)) && root(bought.contract)===root(sold.contract);
    if(vertical){
      const signed=bought.premium_usd-sold.premium_usd;
      const debit=bought.type==="call"?bought.strike<sold.strike:bought.strike>sold.strike;
      const width=Math.abs(bought.strike-sold.strike)*100*bought.size;
      // Inconsistent cash flow, a zero net or a value beyond width cannot identify this vertical.
      if(signed!==0 && Math.abs(signed)<width && (signed>0)===debit){
        name=bought.type+" "+(debit?"debit":"credit");
        cash_flow=debit?"debit":"credit";
        direction=(bought.type==="call")===debit?"bullish":"bearish";
        net=Math.abs(signed);
      }
    }
    return {...first,id:"possible:"+legs.map(l=>l.id).sort().join("+"),kind:"possible spread",
      label:"Possible "+name,legs,direction,cash_flow,net_premium_usd:net,
      premium_usd:gross,side:"unknown",strike:null,price:null,bid:null,ask:null,
      expiry:legs.every(l=>l.expiry===first.expiry)?first.expiry:null,
      dte:legs.every(l=>l.dte===first.dte)?first.dte:null,
      spot:legs.every(l=>l.spot===first.spot) ? first.spot : null};
  }
  function group(orders,enabled,minimum){
    if(!enabled)return orders.filter(l=>l.premium_usd>=minimum);
    const buckets=new Map(), merged=[],used=new Set();
    for(const item of orders){
      if(item.incomplete_sample||!tagged(item)||!Number.isInteger(item.size)||!item.expiry||!root(item.contract))continue;
      const key=[Date.parse(item.time),item.size,root(item.contract)].join("|");
      const bucket=buckets.get(key)??[];
      bucket.push(item);buckets.set(key,bucket);
    }
    for(const legs of buckets.values()){
      if(legs.length<2||legs.length>4 || new Set(legs.map(l=>l.contract)).size!==legs.length)continue;
      const spots=legs.map(l=>l.spot).filter(Number.isFinite);
      if(spots.length && Math.max(...spots)-Math.min(...spots)>Math.max(.02,spots[0]*.0001))continue;
      merged.push(combine(legs));
      for(const leg of legs)used.add(leg.id);
    }
    return [...orders.filter(l=>!used.has(l.id)),...merged].filter(l=>l.premium_usd>=minimum)
      .sort((a,b)=>Date.parse(b.time)-Date.parse(a.time));
  }
  globalThis.QDeskSpreads={group,glyph,tagged};
})();
