"""Limited audit-only check with real SQLite; not a full paper execution replay."""
import ast, math, re, sys, types, unittest
from datetime import datetime
from pathlib import Path
sys.path.insert(0,str(Path(".").resolve()))
from research_journal import Journal
module=types.ModuleType("paper_entry_audit")
module.__dict__.update(KIND="paper_entry_event",OCC=re.compile(r"[A-Z]+[0-9]{6}[CP][0-9]{8}"),
 numeric=lambda x:float(x) if type(x) in (int,float) and math.isfinite(x) else None,
 time_or_none=lambda x:datetime.fromisoformat(x) if isinstance(x,str) else x,
 spread_fraction=lambda r:(r["ask"]-r["bid"])/((r["ask"]+r["bid"])/2))
tree=ast.parse(Path("paper_entry_audit.py").read_text())
exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n,ast.FunctionDef)],type_ignores=[]),
 "paper_entry_audit.py","exec"),module.__dict__)
sys.modules["paper_entry_audit"]=module
result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.discover("tests",pattern="test_book_approval_audit.py"))
sys.exit(not result.wasSuccessful())

