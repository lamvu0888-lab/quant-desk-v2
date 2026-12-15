"""Authenticated, expiring Paper permissions, independently of Discord delivery."""
import base64
import binascii
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import math
import os
import re
import time

import requests

from instrument_universe import DEFAULT_MONITORED, FEATURES, feature_map
from monitor_storage import CONFIG_PATH, SharedStore, validate_watchlist

POLL = 30
MAX_BACKOFF = 300
MAX_AGE = 90
HEALTH_KIND = "paper_watchlist_health"


class WatchlistError(RuntimeError):
    def __init__(self, reason, *, revoked=False, retry_after=0):
        super().__init__(reason)
        self.revoked = revoked
        self.retry_after = retry_after


def _retry_after(headers, now):
    until = 0.
    delay = headers.get("Retry-After")
    if delay:
        try:
            until = float(delay)
        except ValueError:
            try:
                until = parsedate_to_datetime(delay).timestamp()-now
            except (ValueError, TypeError, OverflowError):
                pass
    if headers.get("X-RateLimit-Remaining") == "0":
        try:
            until = max(until, float(headers.get("X-RateLimit-Reset", 0))-now)
        except (TypeError, ValueError):
            pass
    return min(86400., max(0., until)) if math.isfinite(until) else 0.


class _ReadOnlyStore(SharedStore):
    def __init__(self, *, repo, token, branch):
        super().__init__(repo=repo, token=token, branch=branch)
        self._etag = None
        self._verified = None

    @property
    def configured(self):
        return bool(self.repo)

    def _headers(self):
        return {k:v for k,v in super()._headers().items() if k != "Authorization" or self.token}

    def watchlist(self):
        if not self.repo or not self.token:
            raise WatchlistError("Authenticated repository read is not configured", revoked=True)
        headers = self._headers()
        if self._etag and self._verified:
            headers["If-None-Match"] = self._etag
        response = requests.get(self._url(CONFIG_PATH), headers=headers, params={"ref":self.branch},
                                timeout=12, allow_redirects=False)
        status = response.status_code
        if status == 304 and self._etag and self._verified:
            return self._verified
        if status == 429 or (status == 403 and
                (response.headers.get("Retry-After") or response.headers.get("X-RateLimit-Remaining") == "0"
                 or "rate limit" in response.text[:500].lower())):
            raise WatchlistError("GitHub watchlist read throttled", retry_after=_retry_after(response.headers,time.time()))
        if status != 200:
            revoked = 300 <= status < 500
            if revoked:
                self._etag = self._verified = None
            raise WatchlistError(f"GitHub watchlist HTTP {int(status)}", revoked=revoked)
        try:
            body = response.json()
            if body.get("encoding") != "base64" or not body.get("sha"):
                raise ValueError
            config = json.loads(base64.b64decode("".join(body["content"].split()),validate=True))
            if not all(k in config for k in ("symbols","enabled")) or type(config["enabled"]) is not bool:
                raise ValueError
            verified = validate_watchlist(config), body["sha"]
        except (AttributeError, KeyError, TypeError, ValueError, binascii.Error):
            self._etag = self._verified = None
            raise WatchlistError("Invalid watchlist response", revoked=True) from None
        self._etag = response.headers.get("ETag")
        self._verified = verified
        return verified

    def write(self, *args, **kwargs):
        raise RuntimeError("Paper watchlist access is read-only")


def watchlist_source(config):
    """Do not forward credentials to an inferred repository."""
    configured_repo = config("MONITOR_GITHUB_REPO").strip()
    repo = configured_repo or config("RENDER_GIT_REPO_SLUG").strip()
    if not repo:
        return None
    token = config("MONITOR_GITHUB_TOKEN").strip() if configured_repo else ""
    branch = config("MONITOR_GITHUB_BRANCH").strip() or config("RENDER_GIT_BRANCH").strip() or "main"
    return _ReadOnlyStore(repo=repo, token=token, branch=branch)


@dataclass(frozen=True)
class VerifiedWatchlist:
    obtained: float
    grants: dict
    revision: str
    generation: object


@dataclass(frozen=True)
class ScanGrant:
    symbol: str
    revision: str
    features: tuple
    generation: object


class PaperWatchlist:
    def __init__(self, journal, source, *, ticking=time.monotonic):
        self.journal = journal
        self.source = source
        deployed = os.getenv("RENDER_GIT_COMMIT", "")
        self.worker_revision = deployed.lower() if re.fullmatch(r"[0-9A-Fa-f]{40}", deployed) else None
        self.ticking = ticking
        self.snapshot = None
        self.state = None
        self.abc_scheduler = False
        self.abc_comparison_entries = False
        self.revision = None
        self.last_success = None
        self.next_attempt = 0.
        self.failures = 0

    def verified(self):
        snapshot = self.snapshot
        return snapshot if snapshot and 0 <= self.ticking()-snapshot.obtained <= MAX_AGE else None

    def ready(self):
        return self.verified() is not None

    def permissions(self):
        snapshot = self.verified()
        return snapshot.grants.copy() if snapshot else {}

    def capture(self, symbol):
        snapshot = self.verified()
        if snapshot is None:
            return None
        features = tuple(f for f in FEATURES if symbol in snapshot.grants.get(f, ()))
        return ScanGrant(symbol, snapshot.revision, features, snapshot.generation)

    def current(self, grant):
        snapshot = self.verified()
        return snapshot is not None and grant is not None and snapshot.generation is grant.generation

    def symbols(self, feature):
        return self.permissions().get(feature, ())

    def allows(self, symbol, feature="paper"):
        return symbol in self.symbols(feature)

    def _health(self, now, reason):
        valid_until = self.last_success+timedelta(seconds=MAX_AGE) if self.snapshot and self.last_success else None
        if self.last_success is None:
            rows = self.journal.records("DESK",HEALTH_KIND,scope="watchlist",limit=1)
            previous = rows[0]["payload"] if rows else {}
            if previous.get("last_success_at"):
                # Retain diagnostics across restarts. Never restore an authorization from disk.
                self.last_success = datetime.fromisoformat(previous["last_success_at"])
                self.revision = previous.get("revision")
        snapshot = self.verified()
        # Report effective worker state separately from conditional entry decisions.
        # A saved heartbeat is never an authorization for a later scan or fill.
        comparison = self.abc_scheduler and self.abc_comparison_entries
        eligible = [s for s in DEFAULT_MONITORED if comparison and snapshot and
                    all(s in snapshot.grants.get(f, ()) for f in ("monitor", "paper", "ai"))]
        payload = dict(status=self.state, revision=self.revision, worker_revision=self.worker_revision,
                       abc_scheduler=self.abc_scheduler, abc_comparison_entries=comparison,
                       abc_comparison_symbols=eligible,
                       grants=snapshot.grants if snapshot else None, last_success_at=self.last_success.isoformat() if self.last_success else None,
                       valid_until=valid_until.isoformat() if valid_until else None, checked_at=now.isoformat(),
                       next_attempt_at=(now+timedelta(seconds=max(0.,self.next_attempt-self.ticking()))).isoformat(),
                       authenticated=bool(self.source and self.source.token), reason=reason)
        # Keep a single current heartbeat. An unchanged ETag is a verified successful read.
        with self.journal.connection() as db:
            db.execute(self.journal.sql("""INSERT INTO qd25_observation (id,symbol,kind,scope,origin,payload)
                VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET origin=excluded.origin,payload=excluded.payload
                WHERE qd25_observation.origin <= excluded.origin"""),
                ("paper:watchlist:health","DESK",HEALTH_KIND,"watchlist",now.isoformat(timespec="microseconds"),json.dumps(payload)))

    def refresh(self, now_fn):
        if self.ticking() < self.next_attempt:
            return self.ready()
        reason = None
        try:
            if self.source is None:
                raise WatchlistError("No authenticated watchlist source configured", revoked=True)
            config, revision = self.source.watchlist()
            if not revision:
                raise WatchlistError("No persisted shared watchlist", revoked=True)
            policy = feature_map(config)
            rows = self.journal.records("DESK", "watch_permissions", scope="watchlist", limit=1)
            previous = rows[0]["payload"] if rows and isinstance(rows[0]["payload"],dict) else {}
            explicit = config.get("features") is not None
            allowed = {}
            for feature in FEATURES:
                former = previous.get(feature)
                allowed[feature] = sorted(symbol for symbol, flags in policy.items() if feature in flags and
                                          (explicit or isinstance(former,list) and symbol in former))
            # A legacy row cannot grant a capability outside the verified monitoring set.
            allowed = {key:[s for s in values if s in allowed["monitor"]] for key,values in allowed.items()}
            comparable = {k:sorted(previous[k]) for k in FEATURES if isinstance(previous.get(k),list)
                          and all(isinstance(v,str) for v in previous[k])}
            now = now_fn().astimezone(timezone.utc)
            if allowed != comparable and not self.journal.insert("paper-watch-permissions:"+now.isoformat(),"DESK",
                    "watch_permissions","watchlist",now,allowed):
                raise WatchlistError("Watchlist snapshot was not persisted")
            grants = {k:tuple(v) for k,v in allowed.items()}
            old = self.verified()
            same = old and old.revision == revision and old.grants == grants
            self.snapshot = VerifiedWatchlist(self.ticking(), grants, revision, old.generation if same else object())
            self.last_success, self.revision = now, revision
            self.state, self.failures = "ready", 0
            self.next_attempt = self.ticking()+POLL
        except Exception as exc:
            now = now_fn().astimezone(timezone.utc)
            reason = str(exc) if isinstance(exc, WatchlistError) else type(exc).__name__
            if isinstance(exc, WatchlistError) and exc.revoked:
                self.snapshot = None
            self.state = "retrying" if self.ready() else "unavailable"
            self.failures += 1
            delay = min(MAX_BACKOFF, POLL*2**min(self.failures-1,5))
            self.next_attempt = self.ticking()+max(delay,getattr(exc,"retry_after",0))
            print(f"Paper watchlist {self.state}: {reason}.",flush=True)
        try:
            self._health(now, reason)
        except Exception as exc:
            print(f"Paper watchlist health write unavailable ({type(exc).__name__}).",flush=True)
        return reason is None
