from playwright.sync_api import sync_playwright
from pathlib import Path
import time,statistics,os,sys
from urllib.parse import urlparse
base=Path(__file__).parent/'web'
with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path=os.environ.get('QD_CHROMIUM_PATH'))
 p=b.new_page(viewport={'width':1350,'height':1000})
 p.set_default_timeout(3000)
 p.on("pageerror",lambda e: print(e))
 p.on("console",lambda msg:print(msg.text))
 def route(r):
  u=urlparse(r.request.url)
  assert u.netloc=='127.0.0.1:8776'
  if u.path!='/step':
   r.fulfill(path=base/(u.path[1:] or 'index.html'));return
  seq,op,code,col,value,expires=r.request.post_data.split('|')
  if op=='QUOTE':p.locator('[data-target=yes]').click()
  if op=='FIELD':p.locator('#limit').click()
  if op=='PRICE':p.locator('#limit').press_sequentially(value)
  if op=='BLUR':p.locator('#limit').press('Tab')
  r.fulfill(body="OK")
 from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
 import threading,functools
 http=ThreadingHTTPServer(('127.0.0.1',8776),functools.partial(SimpleHTTPRequestHandler,directory=str(base)))
 threading.Thread(target=http.serve_forever,daemon=True).start()
 p.route('**/step',route)
 p.goto('http://127.0.0.1:8776/#'+'a'*32)
 from fixture import start
 server,key=start()
 p.locator('#key').fill(key)
 p.locator('#observe').click()
 p.wait_for_function("()=>/verified|STOPPED/.test(document.querySelector('#status').textContent)",timeout=7000)
 print(p.locator('#status').text_content())
 assert p.locator('body').get_attribute('data-stage')=='verified'
 assert p.locator('#order_side').input_value()=='BUY TO OPEN'
 assert p.locator('#limit').input_value()=='1.26'
 server.shutdown()
 b.close()
