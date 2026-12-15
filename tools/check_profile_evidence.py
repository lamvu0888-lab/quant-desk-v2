"""Limited offline check of actual save() with the real SQLite Journal.

AST loading avoids unavailable UI/provider dependencies. The two injected
modules expose only the event-kind constants imported by this persistence path.
This does not substitute for the full package or PostgreSQL regression suite.
"""
import ast,json,sys,types,tempfile
from pathlib import Path
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
from research_journal import Journal
from data_utils import utc

for mod,key,value in [('paper_evidence','EVENT','paper_scan_event'),('paper_rank_audit','KIND','paper_rank_attempt')]:
    m=types.ModuleType(mod)
    setattr(m,key,value)
    sys.modules[mod]=m
source=ast.parse(Path('paper_scan_health.py').read_text())
ns=dict(json=json,utc=utc,ET=ZoneInfo('America/New_York'),KIND='paper_scan_health',SCOPE='latest',INTENTS='paper_scan_last_intent',PAPER_TRACKS={},time_or_none=lambda x:datetime.fromisoformat(x) if isinstance(x,str) else x,MAX_AGE=timedelta(minutes=3))
parts=[n for n in source.body if isinstance(n,ast.FunctionDef) and n.name in {'save','latest'}]
exec(compile(ast.Module(body=parts,type_ignores=[]),'paper_scan_health.py','exec'),ns)
ns.update(Journal=Journal,NOW=datetime(2026,12,15,19,33,tzinfo=timezone.utc),timedelta=timedelta)
tests=ast.parse(Path('tests/test_paper_scan_health.py').read_text())
parts=[n for n in tests.body if isinstance(n,ast.FunctionDef) and (n.name=='_profile_scan' or n.name.startswith('test_profile_view_') or n.name in {'test_absent_profile_view_is_not_reconstructed','test_older_profile_scan_preserves_both_times_without_replacing_latest'})]
exec(compile(ast.Module(body=parts,type_ignores=[]),'profile_tests','exec'),ns)
failed=0
for test in [n.name for n in parts if n.name.startswith('test_')]:
    try:
        with tempfile.TemporaryDirectory() as folder:ns[test](Path(folder))
        print('PASS',test)
    except Exception as exc:
        failed+=1
        print('FAIL',test,type(exc).__name__,str(exc))
sys.exit(bool(failed))
