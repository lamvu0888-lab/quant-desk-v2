"""Fresh evidence folder per invocation. No environment modification or credentials on command line."""
from pathlib import Path
import subprocess,sys,datetime
ROOT=Path(__file__).resolve().parent
def main():
    if len(sys.argv)!=2 or sys.argv[1] not in {"simulation","observer","research","practice-gate","local-strategies"}:
        raise SystemExit("Invalid mode")
    mode=sys.argv[1]
    suffix=datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    evidence=ROOT/"evidence"/(mode+"-"+suffix)
    evidence.parent.mkdir(exist_ok=True)
    if mode=="simulation":
        cmd=[sys.executable,"-m","topstep_lab.benchmark","--output",str(evidence)]
    else:
        reader_mode="observer" if mode=="local-strategies" else mode
        cmd=[sys.executable,"-m","topstep_lab.reader",reader_mode,"--output",str(evidence/"Summary.json"),"--seconds","120" if mode=="observer" else "7200"]
        if mode=="local-strategies":
            semantics=input("Verified ProjectX closed-bar timestamp semantics (start/end; otherwise stop): ").strip()
            if semantics not in ("start","end"):raise SystemExit("Bar timestamp semantics unverified")
            cmd.extend(["--bar-semantics",semantics])
    print("Evidence path:",evidence,flush=True)
    raise SystemExit(subprocess.run(cmd,cwd=ROOT).returncode)
if __name__=="__main__":main()
