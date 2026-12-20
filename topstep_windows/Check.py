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
    for name in ["requests","websockets","cryptography","pytest","exchange-calendars","tzdata"]:
        try:print(name,importlib.metadata.version(name),flush=True)
        except importlib.metadata.PackageNotFoundError:raise SystemExit("Missing dependency — stop: "+name)
    cmd=[sys.executable,"-m","pytest","-q","tests/test_topstep_local.py","tests/test_topstep_readonly.py","tests_futures_lab.py"]
    completed=subprocess.run(cmd,cwd=ROOT)
    if completed.returncode:raise SystemExit(completed.returncode)
    print("OFFLINE CHECKS PASSED. No API credentials, network calls or orders.")
if __name__=="__main__":main()
