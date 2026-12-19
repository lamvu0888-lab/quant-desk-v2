"""Explicit non-Windows test harness. Models framed Chrome messages on stdin.
B injector is confined to this process. No production host configuration."""
import sys, tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'companion'))
import host

def run():
    s=host.Session(sys.argv[1],sys.argv[2])
    try:
        if sys.argv[2]=='C':
            s.native(sys.stdin.buffer,sys.stdout.buffer)
        else:
            # A fixture producer stands in for publication. PAD gets only /next.
            while True:
                msg=host.recv(sys.stdin.buffer)
                if not msg:break
                with s.lab.lock:
                    out=s.command(msg)
                sys.stdout.buffer.write(host.packet(out))
                sys.stdout.buffer.flush()
    finally:s.close()
if __name__=='__main__':run()
