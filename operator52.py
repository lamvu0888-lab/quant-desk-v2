"""Local post-window export only. Never exposed via HTTP."""
import os, argparse
from pathlib import Path
from hosted52 import R, E, C, read_config
def export(cfg,ack,clock_data,now=R.observed):
    E.require(isinstance(cfg,dict) and isinstance(ack,str) and len(ack)==64,'OPERATOR_CONFIRMATION')
    E.require(not cfg.get("automatic"),"AUTOMATIC_ONLY")
    sc,ev,_,status=R.identity(cfg,now)
    E.require(status=='SEALED' and now()>=E.timestamp(sc['end_utc']),'CLOSURE')
    bounds=R.S.terminal_bounds(ev,sc)
    with R.closing(R.S._db(ev,"ro")) as d:
        owner=R.S._meta(d,"owner")
    counts={r:len(bounds["roots"][r]) for r in R.S.ROOTS}
    E.require(ack==E.digest(["R52_ACK_V1",sc,owner,counts]),"WRONG_ACK")
    clocks=C.clock_series(clock_data)
    app=R.build(cfg,approved=True,clock=now)
    try:
        directory=Path(cfg['volume'])/('export-'+sc['run_id'])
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
    parser.add_argument('--verified-ack-digest',required=True)
    parser.add_argument('--publisher-clock',type=Path,required=True)
    args=parser.parse_args()
    export(read_config(os.environ),args.verified_ack_digest,C.json_read(args.publisher_clock.read_bytes()))
