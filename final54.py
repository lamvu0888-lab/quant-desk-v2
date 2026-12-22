"""Single service process. Only the dedicated evidence DB contains the completion bundle."""
from contextlib import closing
from datetime import timedelta
import threading
import r5_service_review as R
from r5_service_review import C, E, S

ACK = "r54_confirmation"
BUNDLE = "r54_signed_export"


class Finalizer:
    def __init__(self, app, serial):
        self.app, self.serial = app, serial
        self.source = app.service.source
        self.path = self.source.evidence_path
        self.scope = self.source.full_scope
        self.end = E.timestamp(self.scope["end_utc"])
        self.complete = False
        self.job = None
        app.service.producer.confirm = self.confirm

    def check_time(self):
        E.require(self.end <= self.app.clock() < self.end + timedelta(minutes=14), "R54_DEADLINE")

    def expected(self, db, bounds):
        S._identity(db, self.scope)
        E.require(S._meta(db, "status") == "SEALED", "CLOSURE")
        owner = S._meta(db, "owner")
        counts = {r: len(bounds["roots"][r]) for r in S.ROOTS}
        return E.digest(["R52_ACK_V1", self.scope, owner, counts])

    def confirm(self, digest):
        # Called under the gateway and producer locks after authenticated owner validation.
        self.check_time()
        bounds = self.source.terminal()
        with closing(S._db(self.path, "rw")) as db, db:
            db.execute("BEGIN IMMEDIATE")
            E.require(self.expected(db, bounds) == digest, "WRONG_ACK")
            proof = C.sig(dict(scope=self.scope, digest=digest, observed=E.iso(self.app.clock())),
                          self.source.signer)
            db.execute("INSERT INTO evidence_meta VALUES (?,?)", (ACK, E.canonical(proof).decode()))
        self.schedule()
        return {"confirmed": True}

    def validate(self):
        self.check_time()
        bounds = self.source.terminal()
        with closing(S._db(self.path, "ro")) as db:
            proof = S._meta(db, ACK)
            body = C.checked(proof, self.source.pub)
            E.require(body["scope"] == self.scope and body["digest"] == self.expected(db, bounds)
                      and self.end <= E.timestamp(body["observed"]) <= self.end + timedelta(seconds=S.MAX_GAP_S),
                      "CONFIRMATION")
        return proof

    def schedule(self):
        E.require(self.job is None, "ALREADY_SCHEDULED")
        self.job = threading.Thread(target=self.run, name="evidence-finalization", daemon=True)
        self.job.start()

    def run(self):
        with self.serial:
            try:
                proof = self.validate()
                # Never invent a publisher clock estimate. Timing qualification is separate.
                source, bounds = R.finish(self.app, None, producer_closure_verified=True)
                roots = C.checked(bounds, self.source.pub)["roots"]
                streams = C.checked(source, self.source.pub)["streams"]
                seals = {r: self.source.get_seal(r) for r in S.ROOTS}
                E.require([s["root"] for s in streams] == list(S.ROOTS), "ROOTS")
                for stream in streams:
                    r = stream["root"]
                    seal = C.checked(seals[r], self.source.pub)
                    E.require(seal["scope"] == self.source.sc and seal["root"] == r and
                              seal["watermark"] == len(roots[r]) == len(stream["events"]) and
                              [e["event_id"] for e in stream["events"]] == [e["event_id"] for e in roots[r]],
                              "INVENTORY")
                record = C.sig(dict(confirmation=proof, source=source, bounds=bounds, seals=seals),
                               self.source.signer)
                with closing(S._db(self.path, "rw")) as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    self.check_time()
                    db.execute("INSERT OR IGNORE INTO evidence_meta VALUES (?,?)",
                               (BUNDLE, E.canonical(record).decode()))
                    E.require(S._meta(db, BUNDLE) == record, "EXPORT_CONFLICT")
                self.complete = True
                print("R54_EXPORT_READY", self.scope["run_id"], flush=True)
            except Exception as exc:
                print("R54_EXPORT_INCOMPLETE", self.scope["run_id"], type(exc).__name__, flush=True)
