// Browser test only. Replace the Chrome extension APIs in an isolated script closure.
// The actual crypto, session handling, gateway, UI and event traffic are unchanged.
let onPort, receive, onAlarm, memory={};
self.chrome={
 runtime:{id:"lab-test",onConnect:{addListener:callback=>{onPort=callback}}},
 storage:{session:{
  get:async()=>({...memory}),
  set:async data=>Object.assign(memory,data),
  clear:async()=>{memory={}},
  remove:async keys=>keys.forEach(k=>delete memory[k])
 }},
 sidePanel:{setPanelBehavior:()=>{}},
 alarms:{create:()=>{},onAlarm:{addListener:f=>{onAlarm=f}}}
};
