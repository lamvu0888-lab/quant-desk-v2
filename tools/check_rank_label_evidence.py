"""Limited offline label check; full application and PostgreSQL tests still required.

Load the real display functions by AST to avoid missing UI/provider packages.
Only literal rank labels are needed by this fixture. Contract parsing, routing,
execution and externally imported labels are outside this check's coverage.
"""
import ast
import math
from pathlib import Path
import re
import sys
import types
import unittest


def functions(path, names):
    tree = ast.parse(Path(path).read_text())
    return ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef)
                            and n.name in names], type_ignores=[])


source = ast.parse(Path("paper_evidence.py").read_text())
rank = next(n.value for n in source.body if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "RANK_REASONS" for t in n.targets))
labels = {n.value for n in ast.walk(rank) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
from collections import Counter
module = types.ModuleType("paper_evidence")
module.__dict__.update(Counter=Counter, RANK_REASONS=labels, SETUPS={"Chart Match Breakout"},
    STATUSES={"WAIT"}, CAPACITY=set(), EXECUTION_QUOTE_SECONDS=30,
    numeric=lambda x: float(x) if type(x) in (int, float) and math.isfinite(x) else None,
    time_or_none=lambda x: None, _stamp=lambda x: None, REASONS={}, re=re)
health = Path("paper_scan_health.py")
health_tree = ast.parse(health.read_text())
reason_map = next(n.value for n in health_tree.body if isinstance(n, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id == "REASONS" for t in n.targets))
module.REASONS = ast.literal_eval(reason_map)
exec(compile(functions(health, {"_reasons"}), str(health), "exec"), module.__dict__)
exec(compile(functions("paper_evidence.py", {"stages", "safe_rank_counts"}),
             "paper_evidence.py", "exec"), module.__dict__)
sys.modules["paper_evidence"] = module
result = unittest.TextTestRunner(verbosity=2).run(
    unittest.defaultTestLoader.discover("tests", pattern="test_rank_noise_label.py"))
sys.exit(not result.wasSuccessful())
