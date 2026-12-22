"""Explicitly composed dedicated service; no listener, deployment or broker route."""
from pathlib import Path
from . import alert_r5 as E, capture_r5 as C, evidence_store_r5 as S, evidence_producer_r5 as P


class SeparateSource(C.Source):
    def __init__(self, evidence_path, publication_path, scope, mode, signer, clock=C.utc):
        self.evidence_path=S.path_check(evidence_path,scope)
        self.full_scope=scope
        p=Path(publication_path)
        E.require(p.is_absolute() and p.name=="r5-publication-"+scope["run_id"]+".sqlite"
                  and not p.is_symlink() and p.resolve()!=self.evidence_path.resolve(),"PUBLICATION_PATH")
        super().__init__(p,scope,mode,signer,clock)

    def reader(self,root,run,day,after,limit):
        return S.read_page(self.evidence_path,self.full_scope,root,run,day,after,limit,self.signer)

    def terminal(self):
        return S.terminal_bounds(self.evidence_path,self.full_scope)

    def seal(self,root,reader=None):
        self.terminal()
        return super().seal(root,self.reader)

    def archive_full_and_seal(self,root,reader=None):
        self.terminal()
        return super().archive_full_and_seal(root,self.reader)

    def get_seal(self,root):
        self.terminal()
        return super().get_seal(root)

    def finish(self):
        """Only after independent producer closure verification and window end."""
        self.terminal()
        for root in S.ROOTS:
            with self.db() as d:already=self.meta(d,"seal:"+root) is not None
            if already:self.get_seal(root)
            else:self.archive_full_and_seal(root)

    def signed_export(self, clock=None):
        self.terminal()
        for root in S.ROOTS:self.get_seal(root)
        return C.sig(self.export(clock),self.signer)

    def signed_bounds(self):
        return C.sig(self.terminal(),self.signer)


class EvidenceService:
    def __init__(self,evidence_path,publication_path,scope,mode,signer,worker_sha,
                 write_token,read_token,*,clock=C.utc,authorized_read_only=False):
        E.require(mode=="SYNTHETIC" or (mode=="AUTHORIZED_SANITIZED_PAPER" and authorized_read_only is True),"AUTHORIZATION")
        E.require(type(read_token) is str and 32<=len(read_token)<=256 and not any(x.isspace() for x in read_token)
                  and write_token!=read_token,"SEPARATE_ROLES")
        self.source=SeparateSource(evidence_path,publication_path,scope,mode,signer,clock)
        self.producer=P.Producer(evidence_path,scope,worker_sha,write_token)
        self.read=C.application(self.source,read_token,self.source.reader)

    def __call__(self,env,start_response):
        if env.get("PATH_INFO")==P.PATH:return self.producer(env,start_response)
        return self.read(env,start_response)

    def close(self):
        self.producer.close()
