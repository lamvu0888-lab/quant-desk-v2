"""Local post-window export only. Never exposed via HTTP."""
import os, argparse
from pathlib import Path
from hosted52 import R, E, C, read_config
def export(cfg,ack,clock_data,now=R.observed):
    E.require(isinstance(cfg,dict) and ack==cfg['run_id'],'OPERATOR_CONFIRMATION')
    sc,_,_,status=R.identity(cfg,now)
    E.require(status=='SEALED' and now()>=E.timestamp(sc['end_utc']),'CLOSURE')
    clocks=C.clock_series(clock_data)
    app=R.build(cfg,approved=True,clock=now)
    try:
        directory=Path(cfg['volume'])/('export-'+ack)
        directory.mkdir(mode=0o700)
        source,bounds=R.finish(app,clocks,producer_closure_verified=True)
        for name,doc in [('source',source),('bounds',bounds)]:
            with (directory/(name+'.json')).open('xb') as f:
                f.write(E.canonical(doc));f.flush();os.fsync(f.fileno())
        (directory/'COMPLETE').touch(exist_ok=False)
        return directory
    finally:app.close()
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--verified-ack-run',required=True)
    parser.add_argument('--publisher-clock',type=Path,required=True)
    args=parser.parse_args()
    export(read_config(os.environ),args.verified_ack_run,C.json_read(args.publisher_clock.read_bytes()))
