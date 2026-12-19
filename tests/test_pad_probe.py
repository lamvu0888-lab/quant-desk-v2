"""Browser-side checks only. No PAD, login, active trading tab or generated signal."""
from pathlib import Path
import os
import sys
import tempfile
import unittest

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1] / "companion"
sys.path.insert(0, str(ROOT))
import host
PROBE = (ROOT/"templates"/"QD_Mock_ReadOnly.js").read_text(encoding="utf-8")


class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.session = host.Session(tmp.name)
        cls.addClassCleanup(cls.session.close)
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(executable_path=os.getenv("QD_CHROMIUM_PATH"),
            args=["--disable-background-networking","--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
        cls.addClassCleanup(cls.browser.close)
        print("Chromium", cls.browser.version)

    def setUp(self):
        self.ctx = self.browser.new_context(viewport={"width":1280,"height":900},service_workers="block")
        self.addCleanup(self.ctx.close)
        self.page = self.ctx.new_page()
        self.requests = set()
        def restrict(route):
            path = route.request.url.split("#",1)[0]
            if path not in {host.ORIGIN + s for s in ("/","/terminal.css","/terminal.js","/bridge.js","/web")}:
                self.requests.add("unexpected")
                route.abort()
            else:
                self.requests.add(path[len(host.ORIGIN):])
                route.continue_()
        self.ctx.route("**/*", restrict)

    def start(self):
        self.page.goto(host.ORIGIN+"/#"+self.session.webkey)
        self.page.locator("#status",has_text="Local session").wait_for(timeout=3000)
        self.assertEqual(self.page.url,host.ORIGIN+'/')

    def read(self,expected):
        before = self.page.evaluate("""() => {
            window.edits=[];
            for (const t of ['click','pointerdown','keydown','input','change','submit']) {
                document.addEventListener(t,()=>window.edits.push(t),{once:true,capture:true});
            }
            return JSON.stringify(terminal.snapshot());
        }""")
        self.assertEqual(self.page.evaluate("("+PROBE+")()"),expected)
        self.assertEqual(self.page.evaluate("JSON.stringify(terminal.snapshot())"),before)
        self.assertEqual(self.page.evaluate("window.edits"),[])
        self.assertNotIn("unexpected",self.requests)
        with self.session.lab.lock:
            self.assertEqual(self.session.lab.status()['queue'],0)
            self.assertFalse(self.session.lab.status()['pad'])
            self.assertEqual(self.session.lab.rows,[])

    def test_idle(self):
        self.start()
        self.read("MOCK_IDLE_READ_OK")

    def test_wrong_origin(self):
        self.assertEqual(self.page.evaluate("("+PROBE+")()"), "STOP_TARGET")
        self.assertFalse(self.requests)

    def test_unauthenticated(self):
        self.page.goto(host.ORIGIN+"/")
        self.read("STOP_CONTEXT")

    def test_mutated_mock(self):
        self.start()
        # Inject faults only in the private fixture. Never replay UI input.
        self.page.evaluate("document.querySelector('#switch').checked=true")
        self.read("STOP_GUARDS")
        self.page.evaluate("document.querySelector('#switch').checked=false;document.querySelector('#symbol').value='TEST'")
        self.read("STOP_TICKET")
        self.page.evaluate("document.querySelector('#symbol').value='';document.body.dataset.stage='draft'")
        self.read("STOP_CONTEXT")
        self.page.evaluate("document.body.dataset.stage='idle';document.querySelector('table').dataset.root='QQQ'")
        self.read("STOP_FIXTURE")

    def test_duplicate_or_hidden(self):
        self.start()
        self.page.evaluate("""() => {
            const b=document.querySelector('button[data-code=SPY270115C00722000][data-column=bid]');
            const d=b.cloneNode(true);
            d.id="duplicate";
            b.parentElement.append(d);
        }""")
        self.read("STOP_FIXTURE")
        self.page.evaluate("document.querySelector('#duplicate').remove();document.querySelector('button[data-code=SPY270115P00722000][data-column=bid]').hidden=true")
        self.read("STOP_FIXTURE")


if __name__=='__main__':
    unittest.main(verbosity=2)
