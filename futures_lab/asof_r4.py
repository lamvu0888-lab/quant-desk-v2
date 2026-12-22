"""Verification-only primary candidate archive. No evaluation, calls, routes or orders."""
import hashlib
import json
import logging
import os
import re
import uuid
from pathlib import Path
from datetime import datetime, timezone
from . import engine

KIND = "futures_primary_asof_r4_v1"
SCHEMA = "QD_PRIMARY_PAPER_ASOF_R4_V1"
ENABLED_ENV = "QD_FUTURES_ASOF_R4_VERIFY"
ROOTS = ("MES", "MNQ")
ENGINE_HASH = hashlib.sha256(Path(engine.__file__).read_bytes()).hexdigest()
FIELDS = {"time", "open", "high", "low", "close", "volume", "delta"}
PRIMARY_QUOTE_STAGES = frozenset(("quote unavailable","active symbol missing","contract identity",
    "real-time active flag","quarterly contract","multiplier or expiration","source integrity","quote age",
    "price, size or spread","verified","closed"))
CANDIDATE_FIELDS = {"side", "entry", "stop", "target", "score", "reason", "time"}
CONTEXT_FIELDS = ("root", "contract", "session", "version", "engine_sha256", "opened", "closed", "cash_open", "bar")

def enabled():
    return os.environ.get(ENABLED_ENV) == "1"

def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()

def context(record):
    return {k: record[k] for k in CONTEXT_FIELDS}

def canonical_contract(root, raw):
    # No decade guessing from a one-digit provider suffix.
    if root in ROOTS and isinstance(raw, str) and re.fullmatch(r"/?"+root+r"[HMUZ]\d{2}", raw):
        return "/"+raw.lstrip("/")
    return None

def iso(t):
    return engine.time_of(t).isoformat()

def payloads(bars, candidates):
    # This is an exact deep copy of all normalized arguments and complete returned map.
    # Refuse schema drift instead of projecting away unexpected strategy inputs.
    if not isinstance(bars, list) or not 1 <= len(bars) <= 1500:
        raise ValueError("BAR_SCHEMA")
    if not all(type(b) is dict and set(b) == FIELDS for b in bars):
        raise ValueError("BAR_SCHEMA")
    if not isinstance(candidates, dict) or not set(candidates) <= set(engine.STRATEGIES):
        raise ValueError("CANDIDATE_SCHEMA")
    if not all(type(s) is dict and set(s) == CANDIDATE_FIELDS and s["time"] == bars[-1]["time"] for s in candidates.values()):
        raise ValueError("CANDIDATE_SCHEMA")
    return json.loads(json.dumps(bars, allow_nan=False)), json.loads(json.dumps(candidates, allow_nan=False))

def build(root, state, bars, signals, count, anchor_complete, opened, closed, cash_open,
          observed, evaluation_started, evaluation_ms, worker_sha, *, quote_verified=False):
    if root not in ROOTS or state["mode"] != "PAPER_ONLY" or state["real_trading"] is not False:
        raise ValueError("PAPER_ONLY")
    bars, signals = payloads(bars, signals)
    raw = state["contract"]
    if not isinstance(raw, str) or not re.fullmatch(r"/?"+root+r"[HMUZ]\d{1,2}", raw):
        raise ValueError("CONTRACT_SCHEMA")
    bar = bars[-1]["time"]
    source = state.get("bar_source")
    if source not in ("Webull", "Schwab"):
        raise ValueError("PROVIDER_UNVERIFIED")
    commit = os.environ.get("RENDER_GIT_COMMIT", "")
    commit = commit if re.fullmatch(r"[a-f0-9]{40}", commit) else None
    stage=state.get("quote_check")
    stage=stage if stage in PRIMARY_QUOTE_STAGES else "unavailable_or_unclassified"
    # Primary's quote is not a research_signals input. Keep only a fixed-stage
    # diagnostic, never raw quotes, exception messages, prices, or credentials.
    rec = dict(schema=SCHEMA, source="PRIMARY_QUANT_DESK_PAPER_WORKER", mode="PAPER_ONLY",
        real_trading=False, archive_type="AS_OF_SCAN", scan_complete=True, candidate_set_complete=True,
        scan_id=str(uuid.uuid4()), root=root, contract=canonical_contract(root,raw), provider_contract=raw,
        session=state["session"], version=state["version"], engine_sha256=ENGINE_HASH,
        worker_sha256=worker_sha, release_commit=commit, bar_provider=source, quote_provider="Schwab", primary_quote_stage=stage, primary_quote_verified=bool(quote_verified),
        bar_time_basis="NORMALIZED_CLOSED_MINUTE_END_UTC",
        opened=iso(opened), closed=iso(closed), cash_open=iso(cash_open) if cash_open else None, bar=bar,
        observed_at=iso(observed), evaluation_started_at=iso(evaluation_started),
        bar_close_delay_ms=round((evaluation_started-engine.time_of(bar)).total_seconds()*1000,3),
        local_evaluation_ms=round(evaluation_ms,6), bars=bars, candidates=signals, candidate_count=len(signals),
        continuous_minutes=count, anchor_complete=anchor_complete,
        recorded_input_hash=digest(bars), recorded_candidate_hash=digest(signals))
    rec["recorded_context_hash"]=digest(context(rec))
    rec["record_hash"]=digest(rec)
    return rec

def persist(journal, rec):
    """Unique append-only journal namespace; deliberately no upsert or settle."""
    if rec is None:
        return False
    key = KIND + ":" + rec["scan_id"]
    if not journal.insert(key, rec["root"], KIND, rec["session"], engine.time_of(rec["observed_at"]), rec):
        raise RuntimeError("ARCHIVE_INSERT_CONFLICT")
    return True

def warning():
    # Never log exception text, provider payload or credential.
    logging.getLogger(__name__).warning("T5_R4_PRIMARY_ARCHIVE_UNAVAILABLE")
