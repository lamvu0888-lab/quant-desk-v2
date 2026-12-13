// The chart keeps a local draft until Apply. Live price updates must not reset a field being edited.
function createPriceFilters({$,post}){
  const toggle=$('filterToggle'), form=$('priceFilters'), fields=form.elements;
  let current, context, readOnly;
  function close(restore=false){
    form.hidden=true;
    toggle.setAttribute('aria-expanded','false');
    if(restore)toggle.focus({preventScroll:true});
  }
  function update(data,offline){
    const key=[data.mode,data.ticker,data.session,data.scope,data.interval].join('|');
    if(context!==key)close();
    context=key;
    current=data;
    readOnly=offline;
    toggle.disabled=!data.chartControls;
    if(!form.hidden && $('filterSources').open)showSources();
  }
  function showSources(){
    const {notes,csv}=current.chartControls;
    $('filterNotes').replaceChildren(...notes.map(text=>{
      const p=document.createElement('p');
      p.textContent=text;
      return p;
    }));
    $('filterCsv').hidden=!csv;
  }
  function count(){
    const n=$('studyList').querySelectorAll(':checked').length;
    $('studyCount').textContent=n?String(n):'Off';
    const m=$('profilePicker').querySelectorAll(':checked').length;
    $('profileCount').textContent=m?String(m):'Off';
  }
  function fill(values){
    for(const [key,value] of Object.entries(values)){
      if(key==='studies'){
        for(const input of $('studyList').querySelectorAll('input'))input.checked=value.includes(input.value);
      }else if(typeof value==='boolean')fields[key].checked=value;
      else fields[key].value=value;
    }
    count();
  }
  function open(){
    const {choices,values,premiumBounds}=current.chartControls;
    $('filterContext').textContent=current.ticker+' · '+current.interval+' · ET';
    $('filterFields').disabled=readOnly;
    $('readOnlyHint').hidden=!readOnly;
    $('applyFilters').hidden=$('resetFilters').hidden=readOnly;
    $('proxyField').hidden=!choices.proxy;
    form.querySelectorAll('[data-intraday]').forEach(label=>label.hidden=current.interval==='1D');
    $('profilePicker').hidden=current.interval==='1D'||!Object.hasOwn(values,'profile_histogram')||
      !['SPY','SPX','QQQ'].includes(current.ticker);
    Object.assign(fields.premium,premiumBounds);
    for(const [name,options] of Object.entries(choices)){
      if(name==='studies'){
        $('studyList').replaceChildren(...options.map(text=>{
          const label=document.createElement('label'), box=document.createElement('input');
          box.type='checkbox';box.name='studies';box.value=text;
          label.append(box,text);
          return label;
        }));
      }else{
        fields[name].replaceChildren(...options.map(text=>
          new Option(name==='proxy' && ['ES','MES'].includes(text)?text+' · Webull':text,text)));
      }
    }
    fill(values);
    $('profilePicker').open=$('studyPicker').open=$('filterSources').open=false;
    form.hidden=false;
    toggle.setAttribute('aria-expanded','true');
    form.querySelector('.filterBody').scrollTop=0;
    $('closeFilters').focus({preventScroll:true});
  }
  toggle.addEventListener('click',()=>form.hidden?open():close());
  $('closeFilters').addEventListener('click',()=>close(true));
  $('resetFilters').addEventListener('click',()=>fill(current.chartControls.defaults));
  $('studyList').addEventListener('change',count);
  $('profilePicker').addEventListener('change',count);
  $('filterSources').addEventListener('toggle',()=>{if($('filterSources').open)showSources();});
  $('filterCsv').addEventListener('click',()=>{
    const {csv,fileName}=current.chartControls;
    if(!csv)return;
    const link=document.createElement('a');
    link.download=fileName;
    link.href=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}));
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  });
  form.addEventListener('submit',event=>{
    event.preventDefault();
    if(readOnly || form.hidden)return;
    const filters={};
    for(const [key,value] of Object.entries(current.chartControls.values)){
      if(key==='studies')filters[key]=new FormData(form).getAll('studies');
      else if(typeof value==='boolean')filters[key]=fields[key].checked;
      else filters[key]=key==='premium'?fields[key].valueAsNumber:fields[key].value;
    }
    close(true);
    post('setComponentValue',{dataType:'json',value:{
      ticker:current.ticker,interval:current.interval,filters,request:Date.now()
    }});
  });
  function dismiss(e){
    if(!form.hidden && !form.contains(e.target) && !toggle.contains(e.target))close();
  }
  document.addEventListener('pointerdown',dismiss);
  document.addEventListener('focusin',dismiss);
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape' && !form.hidden){e.preventDefault();close(true);}
  });
  return {update};
}
