"""Refresh existing watchlist permissions without a Discord notifier."""

import time
from datetime import timezone

from instrument_universe import FEATURES, feature_map
from monitor_storage import SharedStore


class _ReadOnlyStore(SharedStore):
    @property
    def configured(self):
        return bool(self.repo)

    def _headers(self):
        return {key: value for key, value in super()._headers().items()
                if key != "Authorization" or self.token}

    def write(self, *args, **kwargs):
        raise RuntimeError("Paper watchlist access is read-only")


def watchlist_source(config):
    """Use explicit configuration or the hosting service's own deployment repo."""
    configured_repo = config("MONITOR_GITHUB_REPO").strip()
    repo = configured_repo or config("RENDER_GIT_REPO_SLUG").strip()
    if not repo:
        return None
    # A token without its explicitly configured repo is never forwarded to a fallback.
    token = config("MONITOR_GITHUB_TOKEN").strip() if configured_repo else ""
    branch = config("MONITOR_GITHUB_BRANCH").strip() or config("RENDER_GIT_BRANCH").strip() or "main"
    return _ReadOnlyStore(repo=repo, token=token, branch=branch)


class PaperWatchlist:
    def __init__(self, journal, source, *, ticking=time.monotonic):
        self.journal = journal
        self.source = source
        self.ticking = ticking
        self.snapshot = None
        self.state = None

    def ready(self):
        # Brief fetch interruptions retain the last verified permissions, never
        # a manufactured default or an indefinitely stale authorization.
        snapshot = self.snapshot
        return snapshot is not None and self.ticking() - snapshot[0] <= 90

    def allows(self, symbol):
        snapshot = self.snapshot
        return bool(snapshot and self.ticking() - snapshot[0] <= 90
                    and all(symbol in snapshot[1][key] for key in ("monitor", "paper")))

    def refresh(self, now_fn):
        try:
            config, revision = self.source.watchlist()
            if not revision:
                raise ValueError("No persisted shared watchlist")
            policy = feature_map(config)
            rows = self.journal.records("DESK", "watch_permissions", scope="watchlist", limit=1)
            previous = rows[0]["payload"] if rows and isinstance(rows[0]["payload"], dict) else {}
            legacy = config.get("features") is None
            allowed = {}
            for feature in FEATURES:
                former = previous.get(feature)
                # An older file says who is on the list, but not their scopes.
                # Legacy updates may remove names, never grant a new permission.
                allowed[feature] = sorted(symbol for symbol, flags in policy.items() if feature in flags and
                                          (not legacy or isinstance(former, list) and symbol in former))
            comparable = {k: sorted(previous[k]) for k in FEATURES if isinstance(previous.get(k), list)
                          and all(isinstance(v, str) for v in previous[k])}
            if allowed != comparable:
                now = now_fn().astimezone(timezone.utc)
                if not self.journal.insert("paper-watch-permissions:" + now.isoformat(), "DESK",
                                           "watch_permissions", "watchlist", now, allowed):
                    raise ValueError("Could not publish watchlist snapshot")
            self.snapshot = self.ticking(), allowed
            if self.state != "ready":
                print("Paper worker verified the shared watchlist without Discord.", flush=True)
            self.state = "ready"
        except Exception as exc:
            if self.state != "unavailable":
                print(f"Paper watchlist refresh unavailable ({type(exc).__name__}); no new permissions granted.", flush=True)
            self.state = "unavailable"
            return False
        return True
