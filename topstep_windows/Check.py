"""Verify immutable installation manifest; test offline with the current Python environment."""
from pathlib import Path
import hashlib,sys,subprocess,importlib.metadata
ROOT=Path(__file__).resolve().parent
def main():
    manifest=ROOT/"SHA256SUMS"
    rows=manifest.read_text(encoding="utf-8").splitlines()
    verified=set()
    for line in rows:
        digest,rel=line.split("  ",1)
        path=(ROOT/rel).resolve()
        if not path.is_relative_to(ROOT) or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise SystemExit("Checksum failure — stop: "+rel)
        verified.add(rel)
    actual={p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*") if p.is_file() and p.name not in ("SHA256SUMS",) and not any(x in p.relative_to(ROOT).parts for x in ("__pycache__",".pytest_cache","evidence"))}
    if actual!=verified:raise SystemExit("Unexpected or missing package files — stop")
    print(f"Verified {len(rows)} checksums",flush=True)
    # Check dependencies using the exact environment used by the worker subprocess.
    # The checker itself is isolated, but the user's existing environment can
    # expose installed packages via its normal interpreter startup.
    depcheck = """import importlib.metadata as m, sys
for name in ("requests","websockets","cryptography","pytest","exchange-calendars","tzdata"):
    try: print(name,m.version(name),flush=True)
    except m.PackageNotFoundError: sys.exit("Missing dependency — stop: "+name)
"""
    verified_dependencies=subprocess.run([sys.executable,"-c",depcheck],cwd=ROOT)
    if verified_dependencies.returncode:raise SystemExit(verified_dependencies.returncode)
    cmd=[sys.executable,"-m","pytest","-q","tests/test_topstep_local.py","tests/test_topstep_readonly.py","tests_futures_lab.py"]
    completed=subprocess.run(cmd,cwd=ROOT)
    if completed.returncode:raise SystemExit(completed.returncode)
    print("OFFLINE CHECKS PASSED. No API credentials, network calls or orders.")
if __name__=="__main__":main()
