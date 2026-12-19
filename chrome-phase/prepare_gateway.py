"""Create a separate local gateway module, leaving the existing one intact."""
import sys,pathlib
root=pathlib.Path(sys.argv[1]).resolve()
src=root/'execution_lab'/'gateway.py'
dest=src.with_name('native_mock_gateway.py')
s=src.read_text(encoding='utf-8')
old='origins=[re.compile(r"chrome-extension://[a-p]{32}"), "http://127.0.0.1:8770"],'
marker='self.link = (ws, ch)'
if s.count(old)!=1 or s.count(marker)!=1 or s.count('if m["op"] != "ping":')!=1:
 raise SystemExit('Unknown gateway revision. No change.')
s=s.replace(old,'origins=["http://127.0.0.1:8776"],').replace(marker,'''check(msg.get("client") == "QD-Native-Mock" and self.paper, "Observer only")
            self.e.mode("Observer")
            '''+marker).replace('if m["op"] != "ping":','check(m["op"] == "ping", "Observer only")\n                if m["op"] != "ping":')
s=s.replace('server = start()','server = None').replace('server.shutdown()','if server is not None: server.shutdown()')
s=s.replace('Log(j or journal(), "mirror" if paper else "sandbox")','Log(j or journal(), "native_chrome_observer_v1")').replace('if os.getenv("QD_MOCK_DISCORD"):', 'if False:').replace('self.e = MockDX(saved)','self.e = MockDX(saved)\n        self.e.mode("Observer")')
compile(s,str(dest),'exec')
with dest.open('x',encoding='utf8') as f:f.write(s)
print(dest)
