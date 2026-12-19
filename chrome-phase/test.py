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
 p.route('**/*',route)
 p.goto('http://127.0.0.1:8776/#'+'a'*32)
 p.locator('#batch').click()
 p.wait_for_function("()=>document.querySelector('#status').textContent.match(/300 verified|STOPPED/)!==null",timeout=190000)
 print(p.locator('#status').text_content(),flush=True)
 assert '300 verified' in p.locator('#status').text_content()
 with p.expect_download() as d:p.locator('#export').click()
 d.value.save_as('browser-only.csv')
 b.close()
