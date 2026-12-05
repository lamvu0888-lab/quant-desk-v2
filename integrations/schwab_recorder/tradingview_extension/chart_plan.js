(() => {
  async function captureChart({shell,chartCrop}) {
    const crop=chartCrop();
    if(!navigator.mediaDevices?.getDisplayMedia||!globalThis.CropTarget?.fromElement)
      throw Error("Chart preview requires a current desktop Chrome or Edge browser.");
    const stream=await navigator.mediaDevices.getDisplayMedia({
      audio:false,video:{displaySurface:"browser"},preferCurrentTab:true,selfBrowserSurface:"include",
      monitorTypeSurfaces:"exclude",surfaceSwitching:"exclude"
    });
    const target=document.createElement("div"),video=document.createElement("video");
    const previous=shell.style.visibility;
    try{
      const track=stream.getVideoTracks()[0];
      if(!track?.cropTo||track.getSettings().displaySurface!=="browser")
        throw Error("Choose this TradingView tab in the share picker.");
      if(JSON.stringify(crop)!==JSON.stringify(chartCrop()))throw Error("The chart changed. Preview it again.");
      // The capture target defines the region, including candles, chart axes and the CVD strip.
      target.style.cssText="position:fixed;pointer-events:none;background:transparent;box-shadow:inset 0 0 0 1px rgba(100,120,145,.08);z-index:1;";
      Object.assign(target.style,{left:crop.left+"px",top:crop.top+"px",width:crop.width+"px",height:crop.height+"px"});
      document.documentElement.append(target);
      shell.style.visibility="hidden";
      const region=await CropTarget.fromElement(target);
      try{await track.cropTo(region);}catch{throw Error("Select this TradingView tab. The chosen source does not contain this chart.");}
      video.muted=true;video.playsInline=true;
      video.srcObject=stream;
      let timer,callback;
      try{
        await Promise.race([
          Promise.all([new Promise(resolve=>{callback=video.requestVideoFrameCallback(resolve);}),video.play()]),
          new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error("No chart frame received. Preview it again.")),6000);})
        ]);
      }finally{clearTimeout(timer);if(callback!==undefined)video.cancelVideoFrameCallback(callback);}
      if(JSON.stringify(crop)!==JSON.stringify(chartCrop()))throw Error("The chart changed. Preview it again.");
      const w=video.videoWidth,h=video.videoHeight;
      if(!w||!h||Math.abs((w/h)/(crop.width/crop.height)-1)>.04)throw Error("Could not verify the chart crop. Preview it again.");
      const canvas=document.createElement("canvas"),scale=Math.min(1,1600/w,1100/h);
      canvas.width=Math.round(w*scale);canvas.height=Math.round(h*scale);
      canvas.getContext("2d").drawImage(video,0,0,canvas.width,canvas.height);
      return {symbol:crop.symbol,image:canvas.toDataURL("image/jpeg",.86)};
    }finally{
      for(const track of stream.getTracks())track.stop();
      video.srcObject=null;target.remove();shell.style.visibility=previous;
    }
  }

  function create({el,button,shell,chartCrop,chartSymbol}){
    const toggle=button("Plan","Open or close ChatGPT plan"),panel=el("section","","plan");
    toggle.setAttribute("aria-expanded","false");panel.hidden=true;
    const capture=button("Preview chart","Preview current chart"),send=button("Ask ChatGPT","Send preview to OpenAI");
    const preview=el("img");preview.alt="Chart preview to send to OpenAI";preview.hidden=true;
    const label=el("label","Chart question"),question=el("textarea");question.rows=3;question.maxLength=1200;
    const prompt="Describe the visible trend, key GEX levels and ES CVD confirmation or divergence. Give bullish and bearish scenarios with invalidation.";
    question.value=prompt;label.append(question);
    const answer=el("div","","reply");answer.setAttribute("role","status");
    const setup=el("details");setup.append(el("summary","OpenAI setup"),el("div","Recorder .env: set OPENAI_API_KEY and OPENAI_EXTENSION_ID. Restart the recorder. Your extension ID is "+chrome.runtime.id));
    panel.append(capture,preview,label,send,answer,el("div","Choose this TradingView tab to preview. Each send uses your OpenAI API account.","small"),setup);
    panel.addEventListener("keydown",event=>event.stopPropagation());
    panel.addEventListener("keyup",event=>event.stopPropagation());
    let revision=0,snapshot=null,working=false;
    const buttons=()=>{capture.disabled=working;send.disabled=working||!snapshot||!question.value.trim();};
    function reset(){
      revision++;snapshot=null;working=false;preview.hidden=true;preview.removeAttribute("src");
      question.value=prompt;answer.textContent="";buttons();
    }
    question.addEventListener("input",buttons);buttons();
    toggle.onclick=()=>{panel.hidden=!panel.hidden;toggle.setAttribute("aria-expanded",String(!panel.hidden));};
    capture.onclick=async()=>{
      if(working)return;
      const id=++revision;
      working=true;snapshot=null;preview.hidden=true;preview.removeAttribute("src");buttons();
      answer.textContent="Select this TradingView tab.";
      try{
        const result=await captureChart({shell,chartCrop});
        if(id!==revision||result.symbol!==chartSymbol())return;
        snapshot=result;preview.src=result.image;preview.hidden=false;
        answer.textContent=result.symbol+" preview ready. Review it before sending.";
      }catch(e){if(id===revision)answer.textContent=e.name==="NotAllowedError"?"Preview canceled or screen sharing unavailable.":e.message;}
      finally{if(id===revision){working=false;buttons();}}
    };
    async function request(message){
      const response=await chrome.runtime.sendMessage(message);
      if(!response?.ok)throw Error(response?.error||"Reload this chart to reconnect to Quant Desk.");
      return response.data;
    }
    send.onclick=async()=>{
      if(working||!snapshot||!question.value.trim())return;
      if(snapshot.symbol!==chartSymbol()){reset();return;}
      const id=revision;working=true;buttons();answer.textContent="Reading "+snapshot.symbol+" chart…";
      try{
        let result=await request({type:"CHART_PLAN_START",image:snapshot.image,question:question.value.trim()});
        const ticket=result.ticket,deadline=Date.now()+85000;
        while(result.pending&&id===revision&&Date.now()<deadline){
          await new Promise(resolve=>setTimeout(resolve,1000));
          if(id!==revision)return;
          result=await request({type:"CHART_PLAN_RESULT",ticket});
        }
        if(id===revision)answer.textContent=result.answer||"No answer received. Check the recorder before sending again.";
      }catch(e){if(id===revision)answer.textContent=e.message;}
      finally{if(id===revision){working=false;buttons();}}
    };
    return {toggle,panel,reset};
  }
  globalThis.QDeskPlan={create};
})();
