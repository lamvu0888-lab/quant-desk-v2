// Test-only DOM on the existing local Executor terminal. No external tab, form
// action, gateway command or broker-facing control is used.
({s,now,flags})=>{
  if(location.origin!=="http://127.0.0.1:8770") throw Error("loopback test only");
  const mock=document.createElement("section");
  mock.id="test-terminal";
  mock.innerHTML=`<h2>Isolated ticket fixture</h2>
    <select id="test-account"><option>MOCK-001</option><option>MOCK-002</option></select>
    <input id="test-contract"><button type="button">Bid</button><button type="button">Ask</button>
    <form><input name="id"><input name="side"><input name="quantity"><input name="type">
    <input name="limit"><button type="submit">Confirm and Send</button></form>`;
  document.body.append(mock);
  const account=mock.querySelector("select"),contract=mock.querySelector("#test-contract");
  const fields=mock.querySelector("form").elements;
  contract.value=s.instrument_id;
  const stats=window.stats={writes:0,submits:0,clicks:0,commands:0,reads:0};
  mock.addEventListener("click",()=>stats.clicks++,true);
  document.addEventListener("submit",e=>{stats.submits++;e.preventDefault()},true);
  send=()=>stats.commands++;
  const opts=window.opts={layoutVerified:true,draftOnly:true,oneClick:false,bid:1.21,ask:1.25,...flags};
  if(opts.occupied) fields.id.value="existing";
  if(opts.account) account.value=opts.account;
  if(opts.contract) contract.value=opts.contract;
  const local={
    inspect(){
      stats.reads++;
      const empty=["id","side","quantity","type","limit"].every(k=>fields[k].value==="");
      return {account:account.value,contract:contract.value,empty,oneClick:opts.oneClick,
        layoutVerified:opts.layoutVerified,draftOnly:opts.draftOnly,bid:opts.bid,ask:opts.ask,
        draft:empty?null:{account:account.value,id:fields.id.value,side:fields.side.value,
          type:fields.type.value,quantity:Number(fields.quantity.value),
          limit:fields.limit.value===""?null:Number(fields.limit.value)}};
    },
    writeDraft(data){
      stats.writes++;
      if(Object.keys(data).sort().join()!=="id,limit,quantity,side,type") throw Error("unsafe field");
      for(const [k,v] of Object.entries(data)) fields[k].value=v??"";
      if(opts.after==="account") account.selectedIndex=1;
      else if(opts.after==="oneClick") opts.oneClick=true;
      else if(opts.after) fields[opts.after].value=opts.incorrect;
      if(opts.fail) throw Error("no confirmation");
    }
  };
  window.inspectMock=local.inspect;
  window.tick=now;
  Date.now=()=>window.tick;
  const pinned={id:7,url:location.href,active:true,documentId:"local",continuity:"mock"};
  const picker=document.getElementById("dx-picker");
  picker.replaceChildren(new Option("Choose",""),new Option(s.instrument_id,s.instrument_id));
  picker.hidden=false;
  picker.disabled=false;
  window.chrome??={};
  window.chrome.tabs={get:async()=>pinned};
  const scan=async()=>[{documentId:"local",result:{continuity:"mock",status:"observed",
    code:s.instrument_id,bid:1.21,ask:1.25,capturedAt:Date.now()}}];
  const view=bindOrderPreview(scan,location.origin,local);
  window.emitSignals=(seen,changes={})=>view.update({
    seen,seq:seen.at(-1)?.seq||0,book:{[s.instrument_id]:{instrument_id:s.instrument_id,underlying:s.underlying,
      eligible:true,contract:s.contract}},targets:["MOCK-001"],connected:true,source_ok:true,paper:true,mode:"Observer",wall:now,...changes
  },pinned,"");
  emitSignals([]);
  window.signal=s;
}
