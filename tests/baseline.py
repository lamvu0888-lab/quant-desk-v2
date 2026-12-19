"""Reproduce isolated Mode A benchmark without running a broker, server or gateway.

Inputs in --inputs: Quant_Desk_Executor_2.3.3{,_Tests}.zip and
Executor_2.3.3_Bid_Rehearsal_Tests.zip. Every archive is pinned by SHA256.
Requires Python 3.10+, psutil and Playwright. Use QD_CHROMIUM_PATH to supply a local browser.
"""
import argparse, csv, hashlib, json, math, os, platform, re, statistics, tempfile, time, zipfile
from collections import Counter
from itertools import product
from pathlib import Path
import psutil
from playwright.sync_api import sync_playwright

PINS = {
    'Quant_Desk_Executor_2.3.3.zip': '18a31ec32a7d10eda6d426ccec078e2cb2996ee40da2ae2778b5f92967dd2cfd',
    'Quant_Desk_Executor_2.3.3_Tests.zip': '0003974b45c9a66c0dcf8b06b4bb2f650abcffbbd7ced7bd1321feaacef6a247',
    'Executor_2.3.3_Bid_Rehearsal_Tests.zip': '9918f5c00d111f48bf979e55092626138f7926bfd352a07975efac0103de2020',
}
CASES = list(product(('SPY','QQQ','SPX','SPXW'),('2027-01-15','2027-01-22'),('CALL','PUT')))
# The original parser checks for this exact origin. Only intercepted offline fixture documents are allowed.
ORIGIN = 'https://trade.vanquishtrader.com/'
URL = ORIGIN+'__intercepted_panel'
STUDY = ('local-panel','split-reader','bid-rehearsal')

def load_archive(parent, name):
    path = parent/name
    if hashlib.sha256(path.read_bytes()).hexdigest()!=PINS[name]:
        raise ValueError('Expected an unchanged '+name)
    with zipfile.ZipFile(path) as z:
        return {entry.rsplit('/',1)[-1]:z.read(entry) for entry in z.namelist() if not entry.endswith('/')}

def code(root,expiry,right,strike):
    return root+expiry[2:].replace('-','')+right[0]+f'{strike*1000:08d}'

def chain(root, expiry, strike, right):
    """Three synchronized panes with detached headers. Other expirations are separate pages."""
    ticker = 'SPX' if root=='SPXW' else root
    tabs=''
    for symbol in ['SPY','SPX','QQQ']:
        outer=' widget-tab__container_active' if ticker==symbol else ''
        inner=' tab-component__tab_active___third-party-legacy-react-kit-components-tabs-theme-' if ticker==symbol else ''
        tabs+=f'<div class="widget-tab__container{outer}"><div class="tab-component__tab___third-party-legacy-react-kit-components-tabs-theme-{inner}"><span>Option Chain {symbol}</span></div></div>'
    html=f'''<style>
    body{{margin:0}}table{{border-collapse:collapse}}th,td{{position:absolute;width:70px;padding:0;height:25px;text-align:center;transform:translateX(-50%)}}
    .optionChainNew__upperHeader,.tabs{{display:flex;justify-content:space-around}}
    .optionChainNew__headers{{height:56px;background:white;position:relative;z-index:10}}
    .viewport{{overflow:auto;height:655px}}li{{list-style:none}}.optionChainNewHeadline__datesValue{{height:25px}}
    .optionChainNew__gridsContainer,.headerline{{position:relative;display:flex;width:1080px}}
    .optionChainNew__grid_head,.scrollable--content,.optionChainNew__gridsContainer>.optionChainNew__grid_strike{{position:relative;width:360px}}
    table{{width:100%}}tr{{height:25px}}button{{padding:0;border:none}}.optionChainNew__buttons{{display:inline-flex;align-items:center}}.optionChainNew__spreadButton{{width:10px;height:15px}}</style>
    <div class="widgetNew__container"><div class="tabs">{tabs}</div>
    <div class="adaptive-toolbar__widget-header"><div class="multiasset-suggest__container"><input type="text" placeholder="Add Symbol..." value="{ticker}"></div></div>
    <div class="optionChainNew__upperTable"><div class="optionChainNew__grid-header">Underlying</div>
    <table class="table--main" style="width:auto"><tr><td style="position:static;transform:none"><span class="aggregationBlock__symbol">{ticker}</span></td></tr></table></div>
    <div class="optionChainNew__wrapper"><div class="optionChainNew__headers">
    <div class="optionChainNew__upperHeader"><span class="optionChainNew__callsCol">Calls</span><span class="optionChainNew__putsCol">Puts</span></div><div class="headerline">'''
    bodies=''
    for pane, labels in [('calls',['Theo price','IV','Delta','Bid','Ask']),('strike',['Strike']),('puts',['Bid','Ask','Delta','IV','Theo price'])]:
        cls='optionChainNew__grid_'+pane
        def x(n): return 180 if pane=='strike' else 36+72*n
        headers=''.join(f'<th style="left:{x(j)}px"><span class="table--columnTitle" aria-hidden="true">{v}</span></th>' for j,v in enumerate(labels))
        html+=f'<div class="optionChainNew__grid_head {cls}"><table><tr>{headers}</tr></table></div>'
        rows=''
        for offset in range(-8,10):
            bid=(123 if pane.upper()==right+'S' else 207)+offset
            vals={'Theo price':'3.00','IV':'19%','Delta':'0.5','Strike':str(strike+offset),
                  'Bid':f'<span class="table--cell"><span class="optionChainNew__buttons"><button class="button-value" type="button">{bid/100:.2f}</button><button class="optionChainNew__spreadButton"></button></span></span>',
                  'Ask':f'<span class="table--cell"><span class="optionChainNew__buttons"><button class="button-value" type="button">{(bid+3)/100:.2f}</button><button class="optionChainNew__spreadButton"></button></span></span>'}
            cells=''.join(f'<td style="left:{x(j)}px">{vals[k]}</td>' for j,k in enumerate(labels))
            rows+=f'<tr data-row-id="{strike+offset}">{cells}</tr>'
        extra='' if pane=='strike' else 'scrollable--content '
        bodies+=f'<div class="{extra}{cls}"><table class="table--main">{rows}</table></div>'
    return html+f'''</div></div><div class="viewport"><li data-option-root="{root}" class="list--itemGroup list--itemGroup-level0 list--itemGroup-opened">
       <div class="optionChainNewHeadline__datesValue">Jan {expiry[-2:]}, 27</div><div class="optionChainNew__gridsContainer">{bodies}</div></li></div></div></div>
       <div class="widgetNew__container"><div>Order Entry</div><div class="multiasset-suggest__container"><input type="text" placeholder="Add Symbol..." value=""></div></div>'''

def prepare_panel(panel, archive, tests):
    # API stand-ins and origin guards come from the original 2.3.3 test rig.
    src=tests['test_vanquish_demo.py'].decode()
    mock=src.split('panel.evaluate("""',1)[1].split('"""+scripts+',1)[0]
    scripts='\n'.join(archive[k+'.js'].decode() for k in ('tradovate','dxtrade','link','ui','ledger','flow','inspect','studio'))
    panel.goto(URL)
    with panel.expect_popup() as pop:
        panel.evaluate('url=>{window.testSite=window.open(url)}',ORIGIN)
    site=pop.value
    site.wait_for_load_state()
    html=re.sub('<link[^>]*>','',archive['index.html'].decode().split('<script')[0])
    panel.set_content(html+'</body></html>')
    for name in ['style.css','studio.css']:
        panel.add_style_tag(content=archive[name].decode())
    panel.evaluate('window.useStudio=true')
    panel.evaluate(mock+scripts+'\n}')
    panel.wait_for_function('!document.querySelector("#qd-mode").disabled')
    return site

def attach_timing(p, method):
    p.evaluate("""method=>{
      const rehearsal=method==='bid-rehearsal';
      const target=rehearsal?'#go':'#qd-test-bid';
      const out=document.querySelector(rehearsal?'#status':'#qd-demo-result');
      window.trial=null;
      document.addEventListener('click',e=>{
        if(e.target.closest(target) && e.isTrusted){
          const start=performance.now();
          window.trial={start,started_utc_ms:performance.timeOrigin+start,lag:0};
          let trial=window.trial;trial.last=start;
          const timer=setInterval(()=>{
            const n=performance.now();
            trial.lag=Math.max(trial.lag,n-trial.last-5);
            trial.last=n;
            if(trial.done || window.trial!==trial) clearInterval(timer);
          },5);
        }
      },true);
      const tap=(e)=>{
        const t=window.trial;
        if(!t||t.done) return;
        const now=performance.now();
        if(e.target.closest('#book')) {
          t.clicked=e.target.dataset.test;
          t.click_ms=now-t.start;
          t.bid=Number(e.target.textContent);
          t.click_trusted=e.isTrusted;
          t.draft_ms=performance.now()-t.start;
          t.initial=document.querySelector('#ticket [name=limit]').value;
        }
        if(e.target.closest('#ticket') && e.type==='input')t.edit_ms=now-t.start;
        if(e.type==='submit')t.submission=true;
      };
      for(const name of ['click','input','submit'])document.addEventListener(name,tap);
      new MutationObserver(()=>{
        const t=window.trial;
        if(!t||t.done)return;
        const text=out.textContent;
        if(rehearsal ? !['pass','stop'].includes(out.dataset.tone) :
                !/Local ticket prepared|Read only. No website click.|Stopped/.test(text))return;
        t.elapsed_ms=performance.now()-t.start;
        t.lag=Math.max(t.lag,performance.now()-t.last-5);
        t.done=true;
        t.result=text.slice(0,800);
        if(rehearsal)t.fields=Object.fromEntries([...document.querySelectorAll('#ticket input')].map(v=>[v.name,v.value]));
        else t.ledger=mem['qd-journal-v1']?.rows[0];
      }).observe(out,{subtree:true,childList:true,attributes:true});
    }""",method)

def record(p, method, case, site, first):
    root,expiry,right=case
    rehearsal=method=='bid-rehearsal'
    strike=722 if rehearsal else dict(SPY=722,QQQ=620,SPX=7000,SPXW=7000)[root]
    exact=code(root,expiry,right,strike)
    if first:
        attach_timing(p,method)
    if rehearsal:
        if not first:p.locator('#reset').click()
        p.evaluate("""([r,d,o])=>{for(const [k,v] of Object.entries({root:r,expiry:d,right:o}))
            document.getElementById(k).value=v;}""",list(case))
        p.locator('#load').click()
        p.locator('#go:enabled').wait_for()
    else:
        if method=='split-reader':
            site.set_content(chain(root,expiry,strike,right))
            site.evaluate("""()=>{
              if(!window.monitor){
                window.monitor=true;window.touches=0;
                for(const e of ['click','input','change','keydown','focusin','pointerdown','submit'])
                  document.addEventListener(e,()=>window.touches++,true);
              }
              window.original=document.body.innerHTML;
            }""")
            if first:
                p.locator('#dx-check').click()
                p.wait_for_function('!document.querySelector("#dx-check").disabled')
        if first:
            p.select_option('#qd-mode','demo')
            p.locator('[data-view="demo"]').click()
            if method=='split-reader':p.select_option('#qd-env','vanquish')
        p.evaluate("""([symbol,expiry,right,strike])=>{
            for(const [k,v] of Object.entries({symbol,expiry,right,strike,qty:1,limit:"1.20"}))
              document.getElementById('qd-'+k).value=v;
          }""",[root,expiry,right,strike])
    p.evaluate('window.trial=null')
    p.locator('#go' if rehearsal else '#qd-test-bid').click()
    if rehearsal: p.locator('#status[data-tone=pass], #status[data-tone=stop]').wait_for()
    else: p.wait_for_function('window.trial?.done===true')
    measured=p.evaluate('window.trial')
    msg=measured['result']
    if measured.get('submission'):raise RuntimeError('Unexpected form submission')
    if rehearsal:
        expected=dict(account='MOCK-001',code=exact,side='SELL TO CLOSE',qty='1',type='LIMIT',limit='1.20')
        expected_bid=((123 if right=='CALL' else 207)+(9 if expiry.endswith('22') else 0))/100
        ok=(measured['fields']==expected and measured.get('clicked')=='bid' and
            measured.get('click_trusted') is False and measured.get('bid')==expected_bid and
            measured.get('initial')==f'{expected_bid:.2f}' and 'verified at readback' in msg)
    else:
        if not p.evaluate('sent.length===0 && ops.every(x=>x[0]==="readDxtradeContract") && document.querySelector("#qd-simulate").disabled'):
            raise RuntimeError('Unexpected command')
        if method=='split-reader' and not site.evaluate('touches===0 && document.body.innerHTML===original'):
            raise RuntimeError('Synthetic chain changed')
        expected_bid=1.2 if method=='local-panel' else 1.23
        ok=(f'SELL TO CLOSE 1 × {exact} · LIMIT $1.20' in msg and f'Bid ${expected_bid:.2f}' in msg and
            (f'{exact} · SELL TO CLOSE × 1 · LIMIT $1.20' in msg if method=='local-panel'
              else 'Read only. No website click.' in msg) and measured.get('ledger',{}).get('outcome')=='match')
    if not ok:raise ValueError((case,method,msg,measured))
    ledger=measured.get('ledger',{})
    return dict(code=exact,side='SELL TO CLOSE',qty=1,order_type='LIMIT',limit='1.20',bid=expected_bid,
                outcome='quote_only' if method=='split-reader' else 'verified_offline',
                trigger_utc_ms=round(measured['started_utc_ms'],3),elapsed_ms=round(measured['elapsed_ms'],3),
                match_wall_ms=ledger.get('match',''),prepared_wall_ms=ledger.get('prepared',''),
                verified_wall_ms=ledger.get('verified',''),click_ms=measured.get('click_ms',''),
                editable_ms=measured.get('draft_ms',''),edit_ms=measured.get('edit_ms',''),
                max_timer_lag_ms=round(measured['lag'],3),submits=0)

def open_doc(browser,method,pinned,file,violations):
    ctx=browser.new_context(offline=True,service_workers="block",viewport={'width':1300,'height':1090})
    ctx.set_default_timeout(5000)
    def intercept(r):
        if r.request.url in (ORIGIN,URL) and method!='bid-rehearsal' and r.request.resource_type=='document':
            r.fulfill(status=200,content_type='text/html',body='<body></body>')
        elif r.request.url==file and method=='bid-rehearsal':
            r.continue_()
        else:
            violations.append('unexpected request')
            r.abort()
    ctx.route('**/*',intercept)
    def watch(p):
        p.on('websocket',lambda _:violations.append('websocket'))
        p.on('pageerror',lambda _:violations.append('browser error'))
    ctx.on('page',watch)
    panel=ctx.new_page()
    if method=='bid-rehearsal':
        panel.goto(file)
        site=None
    else:
        site=prepare_panel(panel,*pinned)
    return ctx,panel,site

def metric(series):
    percentiles={f'p{n}':round(sorted(series)[math.ceil(len(series)*n/100)-1],3) for n in (50,90,95,99)}
    return dict(n=len(series),mean=round(statistics.mean(series),3),median=round(statistics.median(series),3),
                **percentiles,maximum=round(max(series),3),sd=round(statistics.pstdev(series),3))

def resources():
    rss=cpu=0
    for process in psutil.Process().children(recursive=True):
        try:
            if 'chrom' not in process.name().lower():continue
            rss+=process.memory_info().rss
            t=process.cpu_times()
            cpu+=t.user+t.system
        except psutil.Error:continue
    return round(rss/2**20,2),cpu

def run(args):
    archive,tests,demo=[load_archive(args.inputs,k) for k in PINS]
    rows=[]
    results={}
    violations=[]
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as pw:
        html=Path(tmp)/'Bid-Rehearsal.html'
        html.write_bytes(demo[html.name])
        browser=pw.chromium.launch(headless=True,executable_path=os.environ.get('QD_CHROMIUM_PATH'),
                               args=['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND'])
        for method in args.methods:
            for regime,count in [('cold',args.cold),('warm',args.warm)]:
                if not count:continue
                group=[]
                context=None
                for n in range(count):
                    first=(regime=='cold' or n==0)
                    if first:
                        t=time.perf_counter_ns()
                        context,p,site=open_doc(browser,method,(archive,tests),html.as_uri(),violations)
                        open_ms=round((time.perf_counter_ns()-t)/1e6,3)
                        if regime=='warm':record(p,method,CASES[-1],site,True)
                    before,cpu=resources()
                    t=time.perf_counter_ns()
                    row=record(p,method,CASES[n%len(CASES)],site,regime=='cold')
                    after,cpu2=resources()
                    if violations:raise RuntimeError(violations)
                    duration=(time.perf_counter_ns()-t)/1e6
                    row.update(method=method,regime=regime,index=n+1,document_ms=open_ms if regime=='cold' else '',
                               aggregate_chromium_rss_mib=after or '',trial_cpu_ms=round((cpu2-cpu)*1000,3) if after and cpu2>=cpu else '',
                               harness_cycle_ms=round(duration,3))
                    rows.append(row)
                    group.append(row)
                    if regime=='cold' or n==count-1:context.close()
                    if (n+1)%50==0:print(method,regime,n+1,flush=True)
                summary={k:metric([x[k] for x in group if x[k]!='']) for k in
                         ['elapsed_ms','harness_cycle_ms','document_ms','max_timer_lag_ms','aggregate_chromium_rss_mib','trial_cpu_ms']
                         if any(x[k]!='' for x in group)}
                results[method+'-'+regime]=summary
                print(method,regime,summary['elapsed_ms'],flush=True)
                if not args.dry: save(rows,results,browser.version,violations)
        browser.close()

def save(rows,results,version,violations):
    payload=dict(study='isolated-2.3.3',browser=version,os=platform.system(),inputs=PINS,groups=results,
                 network_violations=len(violations),outcomes=Counter(r['outcome'] for r in rows))
    for row in rows:
        for key in ['click_ms','editable_ms','edit_ms']:
            if row[key]!='':row[key]=round(row[key],3)
    output=Path(__file__).resolve().parents[1]/'results'
    output.mkdir(exist_ok=True)
    with (output/'baseline.csv').open('w',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (output/'baseline.json').write_text(json.dumps(payload,indent=2)+'\n')

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--inputs',type=Path,default=Path(__file__).resolve().parents[2])
    parser.add_argument('--methods',choices=STUDY,nargs='+',default=STUDY)
    parser.add_argument('--cold',type=int,default=100)
    parser.add_argument('--warm',type=int,default=300)
    parser.add_argument('--dry',action='store_true')
    run(parser.parse_args())
