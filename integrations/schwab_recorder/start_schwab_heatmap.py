"""Install the small DOM recorder dependency set and start it on this PC."""
from pathlib import Path
import hashlib
import os
import subprocess
import sys
import venv

ROOT=Path(__file__).resolve().parent


def main():
    if sys.version_info<(3,11):
        raise SystemExit('Install Python 3.11 or later. Python 3.12 is recommended.')
    python=ROOT/'.recorder-venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if python.exists():
        try:
            probe=subprocess.run([str(python),'-c','import sys; print(sys.prefix)'],capture_output=True,text=True)
        except OSError:
            raise SystemExit('Copied Python environment cannot start. Rename .recorder-venv and run SETUP_THIS_PC.cmd again.') from None
        if probe.returncode or Path(probe.stdout.strip()).resolve()!=python.parents[1].resolve():
            raise SystemExit('This recorder environment belongs to another installation. Rename .recorder-venv and run setup again.')
    if not python.exists():
        venv.create(python.parents[1],with_pip=True)
    requirements=ROOT/'schwab_heatmap_requirements.txt'
    digest=hashlib.sha256(requirements.read_bytes()).hexdigest()
    stamp=ROOT/'.recorder-venv'/'.schwab-heatmap-requirements'
    if not stamp.exists() or stamp.read_text()!=digest:
        print('Installing Schwab recorder dependencies…',flush=True)
        result=subprocess.run([str(python),'-m','pip','install','-r',str(requirements)],cwd=ROOT)
        if result.returncode:
            return result.returncode
        stamp.write_text(digest)
    return subprocess.call([str(python),str(ROOT/'schwab_depth_bridge.py'),*sys.argv[1:]],cwd=ROOT)


if __name__=='__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
