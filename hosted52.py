"""Dedicated R5.2 service. An unconfigured instance has only process health."""
from pathlib import Path
import os, threading, hmac, shutil
from datetime import timedelta
import r5_service_review as R
from r5_service_review import C,E,V
HOST='qd-r5-synthetic-agcy.onrender.com'
class Gateway:
    def __init__(self,config,clock=R.observed):
        self.config=config
        self.inner=R.build(config,approved=True,clock=clock)
        self.serial=threading.Lock()
        self.clock=clock
    def __call__(self,env,start):
        path=env.get('PATH_INFO')
        if path=='/healthz' or self.config is None:
            return self.inner(env,start)
        if env.get('HTTP_HOST')!=HOST or env.get('wsgi.url_scheme')!='https' or env.get('HTTP_X_FORWARDED_PROTO','https')!='https':
            return R.reply(start,'403 Forbidden',b'transport')
        writer=path==V.P.PATH
        if path not in (V.P.PATH,C.PATH,C.TIME_PATH,C.SEAL_PATH,'/r52/ready'):
            return R.reply(start,'404 Not Found',b'unknown')
        token=self.config['write_token' if writer else 'read_token']
        auth=env.get('HTTP_AUTHORIZATION','')
        if not auth.isascii() or not hmac.compare_digest(auth,'Bearer '+token):
            return R.reply(start,'403 Forbidden',b'role')
        if env.get('REQUEST_METHOD')!=('POST' if writer else 'GET') or env.get('HTTP_TRANSFER_ENCODING') or (not writer and env.get('CONTENT_LENGTH','') not in ('','0')):
            return R.reply(start,'405 Method Not Allowed',b'method')
        with self.serial:
            try:
                if path=='/r52/ready':
                    if env.get('QUERY_STRING') or not R.ready(self.config,self.clock):
                        return R.reply(start,'409 Conflict',b'unready')
                    src=self.inner.service.source
                    return R.reply(start,'200 OK',E.canonical(C.sig(dict(scope=src.sc,mode=src.mode,ready=True,observed=E.iso(self.clock())),src.signer)))
                return self.inner(env,start)
            except Exception:
                return R.reply(start,'503 Service Unavailable',b'incomplete')
    def export_local(self,clock_evidence,*,acknowledged=False):
        with self.serial:
            return R.finish(self.inner,clock_evidence,producer_closure_verified=acknowledged)
    def close(self):
        self.inner.close()

def read_config(env):
    if env.get('QD_R52_ENABLE','0')=='0':return Gateway(None)
    E.require(env['QD_R52_ENABLE']=='1' and env['QD_R52_MODE']=='AUTHORIZED_SANITIZED_PAPER','LOCK')
    root=Path('/var/data')
    E.require(root.is_mount() or any(l.split()[4]==str(root) for l in Path('/proc/self/mountinfo').read_text().splitlines()),'DISK')
    E.require(shutil.disk_usage(root).free>=512*1024**2,'SPACE')
    cfg={k:env['QD_R52_'+k.upper()] for k in ('run_id','session','start_utc','end_utc','source_commit','mode','worker_sha256','write_token','read_token')}
    cfg.update(volume=str(root),signing_seed=bytes.fromhex(env['QD_R52_SIGNING_SEED']),pinned_public_key=bytes.fromhex(env['QD_R52_SIGNER_PUBLIC']))
    return cfg

def launch(env):
    cfg=read_config(env)
    if isinstance(cfg,Gateway):return cfg
    sc,ev,pub=R.checked(cfg,R.observed)
    E.require(not ev.exists() and not pub.exists() and E.timestamp(sc['start_utc'])-timedelta(minutes=30)<=R.observed()<E.timestamp(sc['start_utc']),'FRESH_WINDOW')
    R.prepare(cfg,approved=True)
    return Gateway(cfg)
