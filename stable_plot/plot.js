/* Plot updates have no network, trading or Python interaction capabilities. */
(() => {
  "use strict";
  const surface=document.getElementById('surface'), chart=document.getElementById('chart');
  const error=document.getElementById('error');
  let packet, scope, axes={}, visibility=new Map(), painting=false, dirty=false, bound=false;
  let lastSignature='', lastHeight=0;
  const post=(type,values={})=>parent.postMessage({isStreamlitMessage:true,type:'streamlit:'+type,...values},'*');
  const axisKey=/^[xyz]axis\d*$/;
  const traceKey=(trace,index)=>trace.uid || JSON.stringify([trace.type,trace.name,index]);

  function changed(event){
    if(painting)return;
    for(const [key,value] of Object.entries(event)){
      const match=/^([xyz]axis\d*)\.(range(?:\[(0|1)\])?|autorange)$/.exec(key);
      if(!match)continue;
      const [,axis,field,slot]=match;
      axes[axis]||={};
      if(field==='autorange'){
        axes[axis].autorange=value;
        if(value)delete axes[axis].range;
      }else{
        if(slot===undefined)axes[axis].range=structuredClone(value);
        else{
          axes[axis].range||=chart._fullLayout[axis].range.slice();
          axes[axis].range[Number(slot)]=value;
        }
        axes[axis].autorange=false;
      }
    }
  }

  async function paint(){
    if(!packet?.spec || !surface.clientWidth)return;
    const snapshot=packet, spec=snapshot.spec;
    const revision=JSON.stringify(spec.layout?.uirevision??null);
    if(revision!==scope){scope=revision;axes={};visibility.clear();lastSignature='';}
    const width=surface.clientWidth, height=snapshot.height||450;
    const signature=JSON.stringify([spec,snapshot.config,width,height]);
    if(signature===lastSignature)return;
    const layout={...structuredClone(spec.layout||{}),autosize:false,width,height};
    for(const [name,state] of Object.entries(axes)){
      if(!axisKey.test(name) || !layout[name])continue;
      Object.assign(layout[name],state);
      if(state.autorange)delete layout[name].range;
    }
    const traces=structuredClone(spec.data||[]);
    traces.forEach((trace,index)=>{
      const value=visibility.get(traceKey(trace,index));
      if(value!==undefined)trace.visible=value;
    });
    await Plotly.react(chart,traces,layout,{displaylogo:false,responsive:false,...snapshot.config});
    error.hidden=true;
    lastSignature=signature;
    if(!bound){
      chart.on('plotly_relayout',changed);
      chart.on('plotly_restyle',([update,indices])=>{
        if(painting || update.visible===undefined)return;
        indices.forEach((index,n)=>visibility.set(traceKey(chart.data[index],index),
          Array.isArray(update.visible)?update.visible[n%update.visible.length]:update.visible));
      });
      bound=true;
    }
  }

  async function draw(){
    dirty=true;
    if(painting)return;
    painting=true;
    try{while(dirty){dirty=false;await paint();}}
    catch{error.hidden=false;}
    finally{painting=false;}
  }

  window.addEventListener('message',event=>{
    if(event.source!==parent || event.data?.type!=='streamlit:render')return;
    const args=event.data.args;
    if(!args?.spec || !Array.isArray(args.spec.data))return;
    packet=args;
    surface.setAttribute('aria-label',args.label||'Quant Desk chart');
    const height=args.height||450;
    document.body.style.height=height+'px';
    if(lastHeight!==height){lastHeight=height;post('setFrameHeight',{height});}
    draw();
  });
  new ResizeObserver(draw).observe(surface);
  post('componentReady',{apiVersion:1});
})();
