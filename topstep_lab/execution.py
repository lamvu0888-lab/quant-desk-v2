"""Durable local execution lifecycle, tested with a deterministic Practice simulator.
No external mutation transport is provided in the conformance release.
"""
import sqlite3
import json
from pathlib import Path
from time import perf_counter_ns
from datetime import datetime,timezone
from .market import require,GateError

def stamp():
    return datetime.now(timezone.utc).isoformat()

class Ledger:
    def __init__(self, path):
        path=Path(path)
        path.parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, state TEXT NOT NULL, plan TEXT NOT NULL, filled INT NOT NULL, exited INT NOT NULL, pending_exit INT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS events(id TEXT, key TEXT UNIQUE, action TEXT, quantity INT, ms REAL, at TEXT)")
        self.db.commit()
    def close(self): self.db.close()
    def row(self,id):
        r=self.db.execute("SELECT state,plan,filled,exited,pending_exit FROM orders WHERE id=?",(id,)).fetchone()
        require(r is not None,"order not found")
        return r[0],json.loads(r[1]),r[2],r[3]
    def reserve(self,plan):
        require(type(plan.get("qty")) is int and plan["qty"] in (1,2),"invalid quantity")
        require(plan.get("root") in ("MES","MNQ"),"invalid root")
        require(not self.db.execute("SELECT id FROM orders WHERE state NOT IN ('CLOSED','CANCELLED','REJECTED')").fetchone(),"open/unresolved lifecycle blocks entry")
        try:
            with self.db:self.db.execute("INSERT INTO orders VALUES(?,?,?,?,?,?)",(plan["execution_id"],"RESERVED",json.dumps(plan,allow_nan=False),0,0,0))
        except sqlite3.IntegrityError:
            raise GateError("duplicate execution ID") from None
    def change(self,id,key,action,quantity=0,elapsed=None):
        """Acknowledge and fill are distinct. An unknown outcome never triggers a retry."""
        require(type(quantity) is int and quantity>=0,"invalid event quantity")
        with self.db:
            previous=self.db.execute("SELECT id,action,quantity FROM events WHERE key=?",(key,)).fetchone()
            if previous:
                require(previous==(id,action,quantity),"altered duplicate lifecycle event")
                return False
            state,p,filled,exited=self.row(id)
            pending=self.db.execute("SELECT pending_exit FROM orders WHERE id=?",(id,)).fetchone()[0]
            if action=="DISPATCH":
                require(state=="RESERVED","invalid dispatch");state="SENT"
            elif action=="ACK":
                require(state=="SENT","invalid acknowledgement");state="ACKNOWLEDGED"
            elif action=="UNKNOWN":
                require(state in ("SENT","ACKNOWLEDGED","PARTIAL","FILLED","PROTECTED","EXIT_PENDING"),"invalid ambiguity");state="UNKNOWN"
            elif action=="REJECT":
                require(state in ("SENT","ACKNOWLEDGED") and not filled,"invalid rejection");state="REJECTED"
            elif action=="FILL":
                require(state in ("ACKNOWLEDGED","PARTIAL") and 0<quantity<=p["qty"]-filled,"invalid fill")
                filled+=quantity;state="FILLED" if filled==p["qty"] else "PARTIAL"
            elif action=="PROTECT":
                require(state=="FILLED" and filled==p["qty"],"invalid protection");state="PROTECTED"
            elif action=="CANCEL":
                require(state=="ACKNOWLEDGED" and not filled,"cannot cancel filled exposure");state="CANCELLED"
            elif action=="EXIT_REQUEST":
                require(state=="PROTECTED" and 0<quantity<=filled-exited,"invalid exit request");pending=quantity;state="EXIT_PENDING"
            elif action=="EXIT_FILL":
                require(state=="EXIT_PENDING" and 0<quantity<=pending and quantity<=filled-exited,"invalid exit fill")
                exited+=quantity;pending-=quantity;state="CLOSED" if filled==exited else ("EXIT_PENDING" if pending else "PROTECTED")
            else: raise GateError("unrecognized lifecycle event")
            self.db.execute("UPDATE orders SET state=?,filled=?,exited=?,pending_exit=? WHERE id=?",(state,filled,exited,pending,id))
            self.db.execute("INSERT INTO events VALUES(?,?,?,?,?,?)",(id,key,action,quantity,elapsed,stamp()))
        return True
    def unsafe(self):
        return self.db.execute("SELECT COUNT(*) FROM orders WHERE state NOT IN ('CLOSED','CANCELLED','REJECTED')").fetchone()[0]>0

class MockPractice:
    """No network capability. Acknowledgement/fills are controlled test fixtures."""
    def __init__(self,ledger):self.ledger=ledger
    def run(self,plan,scenario="roundtrip"):
        id=plan["execution_id"]
        start=perf_counter_ns()
        self.ledger.reserve(plan)
        def event(action,qty=0):
            suffix=self.ledger.db.execute("SELECT COUNT(*) FROM events WHERE id=?",(id,)).fetchone()[0]
            self.ledger.change(id,f"{id}:{suffix}",action,qty,(perf_counter_ns()-start)/1e6)
        event("DISPATCH")
        if scenario=="timeout":
            event("UNKNOWN");return self.ledger.row(id)
        event("ACK")
        if scenario=="cancel":
            event("CANCEL");return self.ledger.row(id)
        if scenario=="reject":
            event("REJECT");return self.ledger.row(id)
        for _ in range(plan["qty"]):event("FILL",1)
        event("PROTECT")
        for _ in range(plan["qty"]):
            event("EXIT_REQUEST",1);event("EXIT_FILL",1)
        return self.ledger.row(id)
