"""Browser fixture for the exact-origin, read-only DXtrade observer.
No connection to the real service is made; the network route is intercepted.
Run: python tests/test_dxtrade_observer.py
"""
import json
from pathlib import Path
import os
import unittest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1] / "executor-extension"
SOURCE = (ROOT / "dxtrade.js").read_text()
CODE = "SPXW261218C07000000"
URL = "https://trade.vanquishtrader.com/"
DEMO = "https://demo-xt.dx.trade"
HEADER = "<tr><th>Symbol</th><th>Bid</th><th>Ask</th></tr>"
def row(code=CODE, bid="1.20", ask="1.25"):
    return f"<tr><td>{code}</td><td>{bid}</td><td>{ask}</td></tr>"
def table(rows):
    return "<table>" + HEADER + rows + "</table>"

def scan(page, html, code=CODE, url=URL, expected=URL.rstrip("/")):
    page.goto(url)
    page.set_content(html)
    # Track any attempted click, submission, network call or mutation by the reader.
    page.evaluate("""() => {
      window.actions = 0;
      document.addEventListener('click',()=>window.actions++,true);
      document.addEventListener('submit',()=>window.actions++,true);
      window.original = document.body.innerHTML;
    }""")
    result = page.evaluate("(args) => {" + SOURCE + "\nreturn readDxtradeContract(args[0], args[1]);}", [code, expected])
    assert page.evaluate("window.actions") == 0
    assert page.evaluate("document.body.innerHTML === window.original")
    return result

class ObserverTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = sync_playwright().start()
        cls.browser = cls.p.chromium.launch(executable_path=os.environ.get("QD_CHROMIUM_PATH"),args=["--no-sandbox"])
        cls.page = cls.browser.new_page()
        cls.page.route("**/*",lambda r:r.fulfill(status=200,content_type="text/html",body="<body></body>"))
    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.p.stop()
    def test_login_wall(self):
        self.assertEqual(scan(self.page,'<input type=password><button id=submitLogin>Log In</button>'),{"status":"login_required"})
    def test_exact_quote(self):
        r=scan(self.page,table(row("SPX261218C07000000")+row("SPXW 261218C07000000")))
        self.assertEqual((r["status"],r["bid"],r["ask"],r["quoteTimeVerified"],r["code"]),("observed",1.2,1.25,False,CODE))
    def test_supported_roots(self):
        for code in ["SPY261218P00550000","QQQ261218C00500000","SPX261218C07000000"]:
            with self.subTest(code=code):
                self.assertEqual(scan(self.page,table(row(code)),code)["status"],"observed")
    def test_fail_closed(self):
        for html,status in [
            (table(row()+row()),"ambiguous"),
            (table(row(bid="2",ask="1")),"invalid_quote"),
            (table(row(bid="—")),"invalid_quote"),
            (table(row(ask="0")),"invalid_quote"),
            (table(row("SPX261218C07000000")),"not_found"),
            ("<table><tr><th>Symbol</th><th>Price</th><th>Ask</th></tr>"+row()+"</table>","not_found"),
            ("<div hidden>"+table(row())+"</div>","not_found"),
            (table(row("X"+CODE)),"not_found"),
        ]:
            with self.subTest(status=status,html=html):
                self.assertEqual(scan(self.page,html)["status"],status)
    def test_origin_and_contract(self):
        self.assertEqual(scan(self.page,table(row()),url="https://evil.example/")["status"],"wrong_origin")
        self.assertEqual(scan(self.page,table(row()),code="SPY")["status"],"invalid_contract")
    def test_demo(self):
        self.assertEqual(scan(self.page, table(row()), url=DEMO, expected=DEMO)["status"], "observed")
        self.assertEqual(scan(self.page, '<input type=password>', url=DEMO, expected=DEMO)["status"], "login_required")
        self.assertEqual(scan(self.page, table(row()), url=DEMO)["status"], "wrong_origin")
        self.assertEqual(scan(self.page, table(row()), url=URL, expected=DEMO)["status"], "wrong_origin")
    def test_check_without_code(self):
        self.assertEqual(scan(self.page, '<input type=password>', None)["status"], "login_required")
        grid = table(row()+row(".SPXW261218C7000")+row(".SPY261218P719.5")+row("ACCOUNT"))
        r = scan(self.page, grid, None)
        self.assertEqual(r, dict(status="checked", grids=1, supported=1, duplicates=1,
                                 codes=["SPY261218P00719500"], count=1))
        self.assertEqual(scan(self.page, grid, CODE)["status"], "ambiguous")
        self.assertEqual(scan(self.page, '<canvas></canvas>', None)["count"], 0)

    def test_decimal_symbols_and_explicit_option_fields(self):
        grid = table(row(".SPXW261218C7000")).replace("Symbol","Instrument").replace(">Bid<",">Bid Price<")
        self.assertEqual(scan(self.page, grid)["code"], CODE)
        self.assertEqual(scan(self.page, table(row()), ".SPXW261218C7000")["code"], CODE)
        for invalid in (".SPX261218C7000", ".SPXW261218C7000:OTHER", ".SPXW260230C7000"):
            self.assertEqual(scan(self.page, table(row(invalid)))["status"], "not_found")
        split = """<table><tr><th>Option root</th><th>Expiry</th><th>Right</th>
        <th>Strike</th><th>Bid</th><th>Ask</th></tr><tr><td>SPXW</td><td>2026-12-18</td>
        <td>Call</td><td>7000</td><td>1.2</td><td>1.25</td></tr></table>"""
        self.assertEqual(scan(self.page, split)["code"], CODE)
        self.assertEqual(scan(self.page, split.replace("Option root","Underlying"))["status"], "not_found")
        self.assertEqual(scan(self.page, split.replace("Call","Put"))["status"], "not_found")
    def test_manifest_boundary(self):
        test_manifest_boundary()

def test_manifest_boundary():
    m=json.loads((ROOT/"manifest.json").read_text())
    assert m["optional_host_permissions"]==["https://trade.vanquishtrader.com/*", "https://demo-xt.dx.trade/*","https://trader.tradovate.com/*"]
    assert not m.get("host_permissions")
    assert not m.get("content_scripts")
    assert "connect-src ws://127.0.0.1:8769" in m["content_security_policy"]["extension_pages"]
    assert "External automatic · locked" in (ROOT/"index.html").read_text()
    for forbidden in [".click(", ".submit(", "dispatchEvent(", "fetch(", "XMLHttpRequest", "WebSocket(", "document.cookie", "localStorage", "sessionStorage"]:
        assert forbidden not in SOURCE

if __name__ == "__main__":
    unittest.main(verbosity=2)
