"""Actual local socket and framed stdio checks. Requires exclusive use of port 8775."""
import json, subprocess, time, os
from pathlib import Path
from http.client import HTTPConnection
import pytest
from playwright.sync_api import sync_playwright
from bench import Client, page_for, read, exercise
from core import demo
from host import ORIGIN

@pytest.fixture(scope='module')
def chrome():
    with sync_playwright() as pw:
        br=pw.chromium.launch(executable_path=os.environ.get("QD_CHROMIUM_PATH"),
            args=['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'])
        yield br
        br.close()

@pytest.fixture
def c():
    client=Client("C")
    yield client
    client.close()


def post(path,key=None,headers=None,body='{}'):
    conn=HTTPConnection("127.0.0.1",8775,timeout=2)
    try:
        h={'Content-Type':'application/json'}
        if key:h['Authorization']='Bearer '+key
        conn.request("POST",path,body,{**h,**(headers or {})})
        response=conn.getresponse()
        response.read()
        assert response.getheader("Access-Control-Allow-Origin") is None
        return response.status
    finally:conn.close()


def test_auth_boundaries(c):
    web=c.url.split('#')[1]
    assert post('/next')==403 and post('/next',web)==403
    assert post('/web',c.key,{'Origin':ORIGIN})==403
    assert post('/next',c.key,{'Origin':ORIGIN})==403
    assert post('/next',c.key,{'Host':'wrong'})==403
    assert post('/next',c.key,{'Origin':'https://example.invalid'})==403
    assert post('/next',c.key,{'Content-Type':'text/plain'})==403
    assert post('/submit',c.key)==403
    assert post('/next',c.key,body='{"lease":"bad"}')==400
    assert post('/next',c.key)==200
    c.open()
    assert post('/web',web,{'Origin':ORIGIN})==403


def test_mirror_to_companion_and_browser(c,chrome):
    # This terminal setting is chosen independently from the signal.
    p=page_for(chrome,c)
    p.locator("#behavior").select_option("BUY TO OPEN")
    s=json.loads(subprocess.check_output(['node',str(Path(__file__).with_name('paper.cjs')),'--fixture']))
    result=exercise(c,p,s)
    assert result['verified_code']=='SPXW270115P00722000' and result['verified_limit']=='1.20'
    assert not c.cmd('intent',intent=s,sent=None)['accepted']
    assert c.cmd("status")['status']['error']=="DUPLICATE"
    p.close()


def test_wrong_side(c,chrome):
    p=page_for(chrome,c)
    s=demo(side='BUY TO OPEN')
    assert c.cmd('intent',intent=s,sent=None)['accepted']
    c.wait('ready')
    lease=c.pad('next')['lease']
    c.check(lease,'ready')
    p.locator('button[data-target="yes"]').click()
    st=c.wait('reset')
    assert st['error']=='SIDE_MISMATCH' and not st['latest']['ok']
    assert c.pad('check',lease=lease)['stage']=='blocked'
    snap=p.evaluate("terminal.snapshot()")
    assert not any(e['target']=='limit' and e['name']=='input' for e in snap['events'])
    assert snap['submissions']==0
    p.close()


def test_emergency_between_bid_and_edit(c,chrome):
    p=page_for(chrome,c)
    assert c.cmd('intent',intent=demo(),sent=None)['accepted']
    c.wait('ready')
    lease=c.pad('next')['lease']
    c.check(lease,'ready')
    p.locator('button[data-target="yes"]').click()
    c.check(lease,'draft')
    assert c.cmd('stop')['status']['queue']==0
    assert c.pad('check',lease=lease)['stage']=='stopped'
    p.locator('body[data-stage=blocked]').wait_for()
    assert p.locator('#limit').is_disabled()
    assert p.evaluate("terminal.snapshot().submissions")==0
    p.close()
