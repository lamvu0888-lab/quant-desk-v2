"""Timing rig for localhost protocol and Chromium. No Windows or PAD calls."""
import tempfile, subprocess, sys, json, time, os, argparse, random, csv, pathlib, threading
from http.client import HTTPConnection
from playwright.sync_api import sync_playwright
from session import host
from core import demo, now, steady
from pathlib import Path
try: import psutil
except ImportError: psutil=None

class Client:
    def __init__(self,mode):
        self.tmp=tempfile.TemporaryDirectory()
        self.proc=subprocess.Popen([sys.executable,'-u',str(Path(__file__).with_name('session.py')),self.tmp.name,mode],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE)
        self.seq=self.requests=0
        self.open()
        self.key=Path(self.tmp.name,'pad.key').read_text()
        self.pad('next')
    def open(self):
        self.url=host.ORIGIN+'/#'+self.cmd('open')['fragment']
    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=5)
        self.tmp.cleanup()
    def cmd(self,op,**kwargs):
        self.seq+=1
        self.proc.stdin.write(host.packet(dict(v=1,request=self.seq,op=op,**kwargs)))
        self.proc.stdin.flush()
        result=host.recv(self.proc.stdout)
        assert result and result['request']==self.seq
        return result
    def pad(self,op,**kwargs):
        self.requests+=1
        con=HTTPConnection('127.0.0.1',8775,timeout=2)
        try:
            con.request('POST','/'+op,json.dumps(kwargs),{'Content-Type':'application/json','Authorization':'Bearer '+self.key})
            res=con.getresponse()
            assert res.status==200,res.status
            return json.loads(res.read())
        finally:con.close()
    def wait(self,stage,timeout=2):
        until=steady()+timeout*1000
        while steady()<until:
            st=self.cmd('status')['status']
            if st['stage']==stage and (stage!='idle' or st['terminal']):return st
            time.sleep(.01)
        raise AssertionError(st)
    def check(self,lease,stage):
        for i in range(30):
            reply=self.pad('check',lease=lease)
            if reply['stage']==stage:return reply
            if reply['stage']=='blocked':break
            time.sleep(.012)
        raise AssertionError((stage,reply,self.cmd('status')['status']))

def page_for(browser,c):
    p=browser.new_page(viewport={'width':1280,'height':850},service_workers='block')
    p.set_default_timeout(2400)
    p.on('pageerror',lambda err:print('DOM ERROR',str(err),flush=True))
    p.on('request',lambda req: assert_local(req))
    p.goto(c.url,wait_until='load')
    c.wait('idle')
    return p

def assert_local(req):
    assert req.url.startswith(host.ORIGIN+'/')

def read(p):
    return p.evaluate("""() => Object.fromEntries(['account','code','symbol','expiration','strike','option_type','order_side','quantity','order_type','limit'].map(k=>[k==='limit'?'limit_price':k,document.getElementById(k).value]))""")

def exercise(c,p,s,interval=100,delay=0):
    c.pad('next')
    start=steady()
    initial=c.cmd('intent',intent=s,sent=None)
    assert initial['accepted'],initial
    published=steady()
    due=start+delay
    while True:
        time.sleep(max(0,(due-steady())/1000))
        msg=c.pad('next')
        if msg['stage']=='ready':break
        if steady()-start>3000:raise AssertionError(c.cmd('status')['status'])
        due+=interval
    assert msg['intent']==s
    lease=msg['lease']
    code=s['code']
    assert p.title()=='Quant Desk | Isolated Bid Lab' and p.url==host.ORIGIN+'/'
    assert p.locator('#signal-id').inner_text()==s['id']
    sel=p.locator('body[data-stage="ready"] button[data-column="bid"][data-code="'+code+'"][data-target="yes"]')
    assert sel.count()==1
    c.check(lease,'ready')
    sel.click(timeout=1100)
    c.check(lease,'draft')
    initial_t=read(p)
    from core import compare
    compare(initial_t,s,strings=True,before=True)
    field=p.locator('body[data-stage="draft"] #limit[data-code="'+code+'"]')
    field.click()
    p.keyboard.type(msg['price'])
    p.keyboard.press('Tab')
    c.check(lease,'verified')
    ticket=read(p)
    compare(ticket,s,strings=True)
    assert c.pad('finish',lease=lease,ticket=ticket).get('ok')
    st=c.cmd('status')['status']
    end=steady()
    assert st['latest']['ok'] and st['latest']['verified_code']==code
    snap=p.evaluate('terminal.snapshot()')
    assert snap['submissions']==0
    timing=st['latest']['timing']
    return dict(timing,ipc_roundtrip=round(published-start,3),return_to_driver=round(end-start,3),
        dispatch_to_draft=round(timing['T10']-timing['T4'],3),claim_to_draft=round(timing['T10']-timing['T5'],3),
        browser_preflight=round(timing['T6']-timing['T4'],3),queue_to_claim=round(timing['T5']-timing['T4'],3),
        signal_to_draft=round(timing['T10']-s['created'],3),claim_to_bid=round(timing['T7']-timing['T5'],3),
        bid_to_draft=round(timing['T8']-timing['T7'],3),edit=round(timing['T9']-timing['T8'],3),
        verify=round(timing['T10']-timing['T9'],3),observed_bid=initial_t['limit_price'],verified_limit=ticket['limit_price'],
        submissions=snap['submissions'],verified_code=ticket['code'],result='verified')

def run(mode,args,br):
    c=Client(mode)
    proc=psutil.Process(c.proc.pid) if psutil else None
    rng=random.Random(897)
    p=None
    try:
        for setup,n in [('warm',args.warm),('cold',args.cold)]:
            output=Path(args.out)/('proxy-'+mode+'-'+setup+'.csv')
            if not n: continue
            with output.open('w',newline='') as out:
                writer=None
                for index in range(n):
                    if p is None or setup=='cold':
                        if p:
                            p.close()
                            time.sleep(.06)
                            c.open()
                        p=page_for(br,c)
                    else:
                        p.locator('#reset').click()
                        c.wait('idle')
                    j=index%16
                    period=(100,250,500,1000)[(index//4+index)%4]
                    root,k=[('SPY',722),('QQQ',620),('SPX',7000),('SPXW',7000)][j%4]
                    before=c.requests
                    cpu=sum(proc.cpu_times()[:2]) if proc else 0
                    s=demo(root,['2027-01-15','2027-01-22'][j//8],k,['CALL','PUT'][(j//4)%2])
                    row=dict(mode=mode,driver='Playwright protocol proxy',context=setup,trial=index+1,period_ms=period,
                             id=s['id'],code=s['code'],limit=s['limit_price'])
                    row.update(exercise(c,p,s,period,rng.uniform(0,period)))
                    row['driver_http_count']=c.requests-before
                    row['browser_http_count']=p.evaluate("performance.getEntriesByType('resource').filter(r=>r.name.endsWith('/web')).length")
                    p.evaluate("performance.clearResourceTimings()")
                    row['host_cpu_ms']=round((sum(proc.cpu_times()[:2])-cpu)*1000,2) if proc else ''
                    row['host_rss_bytes']=proc.memory_info().rss if proc else ''
                    if writer is None:
                        writer=csv.DictWriter(out,fieldnames=list(row))
                        writer.writeheader()
                    writer.writerow(row)
                    out.flush()
                    if index%25==0:print(mode,setup,index+1,flush=True)
            print(mode,setup,n,'finished',flush=True)
    finally:
        if p:p.close()
        c.close()
if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('--warm',type=int,default=300)
    a.add_argument('--cold',type=int,default=100)
    a.add_argument('--out',default='results')
    a.add_argument('--modes',default='BC')
    args=a.parse_args()
    with sync_playwright() as pw:
        br=pw.chromium.launch(executable_path=os.environ.get('QD_CHROMIUM_PATH'),args=['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'])
        for mode in args.modes:run(mode,args,br)
        br.close()
