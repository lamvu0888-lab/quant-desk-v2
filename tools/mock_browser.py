"""Local E2E smoke. Run inside a disposable test database, never production."""
import asyncio,os,secrets,base64,tempfile,sys,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.async_api import async_playwright,expect
from execution_lab.gateway import Host,serve
from execution_lab.terminal import start,ROOT
from research_journal import Journal

async def exercise(page,key):
 errors=[]
 page.on("pageerror",lambda err:errors.append(str(err)))
 await page.locator("#key").fill(base64.b64encode(key).decode())
 await page.locator("#connect").click()
 await expect(page.locator("#banner")).to_contain_text("Connected")
 async def click(name):await page.get_by_role("button",name=name,exact=True).first.click(timeout=5000)
 await page.locator("#mode").select_option("Mock Automatic")
 await click("Execution")
 await expect(page.locator("#live")).to_contain_text("Option chain")
 await click("Prepare mock entry")
 await expect(page.locator("#notice")).to_contain_text("FILLED")
 await click("Positions")
 await expect(page.locator("#live")).to_contain_text("SPXW")
 await click("Exit all")
 await click("History")
 await expect(page.locator("#live")).to_contain_text("CLOSED")
 await click("Accounts")
 await click("Create")
 await expect(page.locator("#live")).to_contain_text("MOCK-005")
 await page.locator("#mode").select_option("Mock Manual")
 await click("Execution")
 await page.locator("#symbol").select_option("QQQ")
 await click("Prepare mock entry")
 await click("Execute mock order")
 await click("Positions")
 await expect(page.locator("#live")).to_contain_text("QQQ")
 await click("Emergency stop")
 await expect(page.locator("#banner")).to_contain_text("HALTED")
 await expect(page.locator("#live")).to_contain_text("No records")
 assert not errors,errors

async def test(extensions=False):
 key=secrets.token_bytes(32)
 with tempfile.TemporaryDirectory() as f:
  j=Journal(path=Path(f)/"sandbox.sqlite",dsn=os.getenv("QUANT_DESK_TEST_PG_DSN",""),initialize=False)
  h=Host(key,j=j)
  async with serve(h.handler,"127.0.0.1",8769,max_size=16384,compression=None):
   task=asyncio.create_task(h.run())
   http=start()
   try:
    async with async_playwright() as p:
     flags=["--disable-dev-shm-usage","--disable-gpu"]
     if extensions:
      dirs=str(ROOT)+","+str(ROOT.parent/"tradingview_extension")
      flags+=["--disable-extensions-except="+dirs,"--load-extension="+dirs]
     ctx=await p.chromium.launch_persistent_context(f+"/chrome",channel="chromium",headless=True,executable_path=os.getenv("QD_CHROME"),args=flags)
     page=await ctx.new_page()
     if extensions:
      for _ in range(80):
       if len(ctx.service_workers)>=2:break
       await asyncio.sleep(.1)
      workers=ctx.service_workers
      assert len(workers)==2,[w.url for w in workers]
      tv=await ctx.new_page()
      await tv.goto(next(w.url for w in workers if w.url.endswith("/background.js")).replace("background.js","popup.html"))
      await expect(tv.locator("h1")).to_contain_text("Quant Desk")
      await page.goto(next(w.url for w in workers if w.url.endswith("/worker.js")).replace("worker.js","index.html"))
      await tv.close()
     else:await page.goto("http://127.0.0.1:8770/")
     await exercise(page,key)
     await ctx.close()
     await asyncio.sleep(.4)
     history=h.log.tail()
     assert len([x for x in history if x["event"]=="CLOSED"])==2
     assert not h.log.read()["accounts"]["MOCK-001"]["positions"]
     print(json.dumps([x for x in history if x["event"] in ("RECEIPT","OPENED","CLOSED","DISCONNECTED")]))
   finally:
    http.shutdown()
    if task.done():task.result()
    task.cancel()
if __name__=="__main__":asyncio.run(test("--extensions" in sys.argv))
