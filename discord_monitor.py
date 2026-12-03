"""Read-only, fail-closed Quant Desk monitoring service; never submits orders."""
from __future__ import annotations
from instrument_universe import FEATURES, feature_map
import argparse
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests
from dotenv import dotenv_values
from decision_engine import ENTRY_STATES, RULES_VERSION
from desk_analytics import FIVE_MINUTES
from ema_trend import TREND_ALERT_AGE
from gemini_strategy import ScenarioMonitor
from gemini_advisor import plans_enabled
from v3_provenance import display_plan
from market_session import active_session, session_state
from movement_detector import ENTRY_COOLDOWN
from terminal_views import Desk, read_workspace, route_price
from tradytics_feed import TradyticsClient, FeedStore
from monitor_storage import SharedStore
from signal_explain import discord_text
from decision_flow import price_quote_issues
from monitor_engine import dry_run_decision, price_alert, process_scan
from research_journal import Journal
from research_snapshot import publish_snapshot
from settings import Settings
from terminal_data import completed_boundary, first_listed_dte, source_stamp, time_or_none
from webull_feed import WebullFeedStore, price_source
from schwab_feed import feed_store as make_schwab_store

ROOT = Path(__file__).resolve().parent
UTC = timezone.utc
FAST_SCAN_SECONDS = 2


class WebhookError(RuntimeError):
    def __init__(self, message, *, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


def webhook_url(webhook):
    try:
        url = urlsplit(webhook)
        valid = (url.scheme == "https" and url.netloc in ("discord.com", "discordapp.com")
                 and re.fullmatch(r"/api/webhooks/[0-9]+/[A-Za-z0-9_.-]+", url.path) and not url.fragment)
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Use a Discord HTTPS webhook URL.")
    return url


def post_message(url, content):
    params = {"wait": "true"}
    thread = parse_qs(url.query).get("thread_id", [""])[0]
    if thread.isdecimal():
        params["thread_id"] = thread
    try:
        response = requests.post(url._replace(query="").geturl(), params=params,
                                 json={"content": content, "allowed_mentions": {"parse": []}},
                                 timeout=(4, 8), allow_redirects=False)
    except requests.RequestException:
        raise WebhookError("Discord did not acknowledge delivery. Check the channel before retrying.") from None
    if response.status_code == 429:
        try:
            retry = max(1., float(response.headers.get("Retry-After", 30)))
        except (ValueError, TypeError):
            retry = 30.
        raise WebhookError("Discord rate limit reached.", retry_after=retry)
    if not 200 <= response.status_code < 300:
        raise WebhookError(f"Discord returned HTTP {response.status_code}. Check the webhook and channel permissions.")


def send(webhook, signal):
    post_message(webhook_url(webhook), discord_text(signal))


def send_test(webhook):
    post_message(webhook_url(webhook), "✅ Quant Desk Discord test successful. Webhook delivery is connected.")


def data_warning(state, critical):
    """Open one warning per sustained incident and rearm after two healthy scans."""
    bad, good, warned = state
    if not critical:
        return (0, min(good + 1, 2), warned and good == 0), False
    notify = bad == 2 and not warned
    return (min(bad + 1, 3), 0, warned or notify), notify


def deliver(journal, shared, webhook, alert_id, alert, *, deadline=None):
    if display_plan(alert) or alert["status"] == "DATA QUALITY":
        return
    entry_id = alert.get("entry_alert_id")
    if alert["status"] == "EXIT" and entry_id and not journal.was_delivered(entry_id):
        return
    if not journal.claim_delivery(alert_id):
        return
    if shared.configured:
        try:
            history, _ = shared.history()
            if any(isinstance(item, dict) and item.get("id") == alert_id for item in history):
                journal.delivery_state(alert_id, "sent")
                return
            alert_time = time_or_none(alert.get("triggered_at_utc"))
            if alert["status"] in ENTRY_STATES and alert_time:
                for item in history:
                    if (not isinstance(item, dict) or item.get("symbol") != alert["symbol"]
                            or item.get("setup") != alert.get("setup") or item.get("status") not in ENTRY_STATES):
                        continue
                    previous = time_or_none(item.get("triggered_at_utc"))
                    if previous and timedelta(0) <= alert_time - previous < ENTRY_COOLDOWN:
                        journal.delivery_state(alert_id, "suppressed")
                        return
        except Exception:
            print(f"{alert['symbol']}: shared alert history unavailable. Using the local delivery claim.", flush=True)
    if deadline and datetime.now(UTC) >= deadline:
        journal.delivery_state(alert_id, "expired")
        return
    try:
        send(webhook, alert)
    except WebhookError as exc:
        if exc.retry_after is not None:
            journal.release_throttled_delivery(alert_id)
        else:
            journal.delivery_state(alert_id, "unacknowledged")
        raise
    journal.delivery_state(alert_id, "sent")
    if shared.configured:
        try:
            fields = ("symbol", "status", "bias", "score", "bar", "entry_bar", "triggered_at_utc", "price", "scope",
                      "setup", "entry", "trigger", "invalidation", "stop", "tp1", "tp2", "rr", "rr2",
                      "regime", "validation", "outcome", "aligned_crossings", "rule_version", "source", "dte",
                      "direction", "window", "change_pct", "previous_price", "option_quote", "ema9", "ema21", "range_reversal", "price_fallback")
            event = {key: alert[key] for key in fields if key in alert}
            shared.append_event({**event, "id": alert_id, "explanation": str(alert.get("explanation", ""))[:220]})
        except Exception:
            print(f"{alert['symbol']}: delivered; shared history could not save. Local journal retained.", flush=True)
    print(json.dumps({"sent": alert["status"], "symbol": alert["symbol"], "at": alert["triggered_at_utc"]}), flush=True)


def monitor_dte(store, symbol, session, now, schwab=None):
    expirations = store.get("expirations", symbol=symbol)
    first = first_listed_dte(expirations, symbol, session, now)
    if first is None and schwab:
        first = first_listed_dte(schwab.get("option_expirations", symbol=symbol), symbol, session, now)
    return first


class MonitorScan:
    def __init__(self, store, webull, preference, journal, schwab=None, scenarios=None):
        self.store, self.webull, self.preference, self.journal = store, webull, preference, journal
        self.schwab = schwab
        self.scenarios = scenarios
        self.kli_ai_enabled = False
        self.scans = {}
        self.move_closes = {}
        self.last_status = {}

    def run(self, symbols, now, interval, *, dry_run=False, permissions=None, persisted_watchlist=True):
        kli_permitted = persisted_watchlist and permissions is not None
        permissions = permissions if permissions is not None else {s: FEATURES for s in symbols}
        session = session_state(now)
        market_open = session["status"] == "OPEN"
        close = time_or_none(session["close_utc"])
        closeout = close and close <= now <= close + timedelta(minutes=20)
        if self.scenarios and not dry_run and session["status"] == "PREMARKET":
            self.scenarios.premarket([s for s in symbols if "ai" in permissions.get(s, ())],now)
        if not (market_open or closeout or dry_run):
            return [], []
        day = active_session(now)
        if market_open and self.schwab and "SPX" in symbols:
            # Warm this batched, rate-limited read even when no new setup requires a full scan.
            from schwab_futures import request_feed
            request_feed(self.schwab)
        sources = {symbol: price_source(symbol, self.preference, self.webull, self.schwab) for symbol in symbols}
        snapshots = self.webull.prices([symbol for symbol, source in sources.items() if source == "Webull"]) if self.webull else {}
        alerts, diagnostics = [], []
        for symbol in symbols:
            try:
                dte = monitor_dte(self.store, symbol, day, now, self.schwab)
                ctx = Desk(symbol, now, self.store, False, False, dte, True, sources[symbol],
                           journal=self.journal, webull_store=self.webull, webull_prices=snapshots.get(symbol), schwab_store=self.schwab)
                ctx.expiry_waiting = dte is None
                ctx, prices = route_price(ctx, self.preference)
                flags = permissions.get(symbol, ())
                ctx.monitor_features = tuple(flags)
                provisional_move = None
                if market_open and not dry_run and "history" in flags:
                    from v3_movement import provisional
                    try:
                        provisional_move = provisional(self.journal,ctx,prices)
                    except Exception as exc:
                        print(f"V3 quote recording unavailable ({type(exc).__name__}).", flush=True)
                minute_close = prices["minute_close"]
                candle_key = (ctx.price_provider, minute_close)
                if market_open and not dry_run and prices["bars_ready"] and self.move_closes.get(symbol) != candle_key:
                    watch = price_alert(self.journal, ctx, prices)
                    if watch:
                        alerts.append(watch)
                    self.move_closes[symbol] = candle_key

                timeline = ctx.timeline() if market_open else None
                flow_close = source_stamp("timeline", timeline, symbol) if timeline else None
                quote = ctx.quote()
                flow_key = tuple((row.get("time"), row.get("net_premium_usd")) for row in timeline.rows[-2:]) if timeline else ()
                state = (day, dte, ctx.price_provider, prices["bars_ready"], minute_close,
                         completed_boundary(now, day, FIVE_MINUTES), flow_key,
                         not price_quote_issues(ctx, quote, setup_close=minute_close), bool(timeline and timeline.error))
                before, due = self.scans.get(symbol, (None, now))
                if not dry_run and state == before and now < due and (provisional_move or {}).get("state")!="PROVISIONAL IMPULSE":
                    continue
                read = read_workspace(ctx, include_flow=market_open, prices=prices, timeline=timeline)
                if dry_run:
                    plan, monitored = dry_run_decision(ctx, read)
                    ranking = plan.get("contract_recommendation") or {}
                    selected = ranking.get("selected") or {}
                    rank_diagnostic = None
                    if ranking:
                        rank_diagnostic = {
                            "status": ranking["status"], "mode": ranking.get("mode"), "reason": ranking["reason"],
                            "source": selected.get("source"), "contract": selected.get("contract"),
                            "expiry": selected.get("expiry"), "dte": selected.get("dte"), "side": selected.get("type"),
                            "strike": selected.get("strike"), "quote_at": selected.get("quote_at"),
                            "evaluated_at": ranking.get("origin"), "expires_at": ranking.get("expires_at"),
                            "daily_capacity_verified": ranking.get("daily_capacity_verified"),
                            "capacity_issue": ranking.get("capacity_issue"),
                        }
                    state = plan["status"]
                    assessment = f"Modeled {state.split()[-1].lower()} candidate" if state in ENTRY_STATES else state
                    chain = ctx.option_chain(ctx.expiry, provider="Webull")[0] if ctx.has_webull_options and ctx.expiry else None
                    diagnostics.append({"symbol": symbol, "price_source": ctx.price_provider, "expiration": ctx.expiry,
                                        "v3_state": (plan.get("movement_v3") or {}).get("state"),
                                        "v3_version": (plan.get("movement_v3") or {}).get("version"),
                                        "v3_mode": (plan.get("movement_v3") or {}).get("mode"),
                                        "fallback": ctx.price_fallback,
                                        "quote_at": plan["quote_at"], "candle_at": minute_close.isoformat() if minute_close else None,
                                        "flow_at": flow_close.isoformat() if isinstance(flow_close, datetime) else None,
                                        "flow_status": read["flow_state"], "status": assessment,
                                        "assessment_scope": "Market snapshot only. Journal gates, alert delivery and paper fills are not evaluated.",
                                        "contract_ranking": rank_diagnostic,
                                        "ema_trend": read["price_trend"], "setup": plan.get("setup"),
                                        "webull_candle_error": str(ctx.webull_price_feed("history").error or "") or None,
                                        "monitored_expiry_diagnostics": {
                                            "expiration": ctx.expiry, "option_check": monitored.get("status"),
                                            "option_source": monitored.get("source"),
                                            "webull_contracts": len(chain.rows) if chain is not None else None,
                                            "webull_option_error": str(chain.error) if chain and chain.error else None,
                                        },
                                        "waiting": plan["missing"], "blocks": plan["blocks"]})
                    continue
                candidates, plan = process_scan(self.journal, ctx, read, check_move=False)
                alerts.extend(candidates)
                try:
                    from rank_research import record_rank_scan
                    if "history" in flags:
                        record_rank_scan(self.journal, ctx, plan, collect_kli=kli_permitted)
                except Exception as exc:
                    print(f"Contract comparison recording unavailable ({type(exc).__name__}).", flush=True)
                if self.scenarios and "ai" in flags and market_open and not display_plan(plan):
                    self.scenarios.submit(plan, read, now, ctx=ctx)
                if kli_permitted and market_open:
                    from kli_worker import record_scan
                    try:
                        record_scan(self.journal, ctx, read, plan, flags, allow_ai=self.kli_ai_enabled)
                    except Exception as exc:
                        print(f"{symbol}: KLI recording unavailable ({type(exc).__name__}).", flush=True)
                delay = min(interval, 5) if plan["status"] == "GET READY" or plan.get("awaiting_ranked_quote") else interval
                self.scans[symbol] = state, now + timedelta(seconds=delay)
                blocker = next(iter(plan["data_reasons"] or plan["blocks"] or plan["missing"]), None)
                status_key = (day, ctx.price_provider, ctx.price_fallback, plan["status"])
                if candidates or self.last_status.get(symbol) != status_key:
                    print(json.dumps({"at": now.isoformat(), "symbol": symbol, "state": plan["status"],
                                      "source": ctx.price_provider, "fallback": ctx.price_fallback, "reason": blocker}), flush=True)
                    self.last_status[symbol] = status_key
            except Exception as exc:
                print(f"{symbol}: monitor scan error ({type(exc).__name__}).", flush=True)
        for removed in self.scans.keys() - set(symbols):
            self.scans.pop(removed)
            self.move_closes.pop(removed, None)
            self.last_status.pop(removed, None)
        return alerts, diagnostics


def alert_deadline(alert, now):
    if alert["status"] == "EMA TREND":
        return (time_or_none(alert.get("bar")) or now) + TREND_ALERT_AGE
    if alert["status"] in ("MOVE WATCH", "V3 WATCH"):
        return (time_or_none(alert.get("bar")) or now) + timedelta(seconds=75)
    deadline = now + timedelta(seconds=45 if alert["status"] in ENTRY_STATES else 180)
    if alert["status"] in ENTRY_STATES and (rec := alert.get("contract_recommendation")):
        quote_deadline = time_or_none(rec.get("expires_at"))
        return min(deadline, quote_deadline) if quote_deadline else now
    return deadline


def _send_pending(journal, shared, webhook, alert_id, alert, deadline):
    try:
        deliver(journal, shared, webhook, alert_id, alert, deadline=deadline)
    except WebhookError as exc:
        print(f"{alert['symbol']}: {exc}", flush=True)
        return exc.retry_after
    except Exception as exc:
        print(f"{alert['symbol']}: delivery error ({type(exc).__name__}).", flush=True)
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--interval", type=int, default=30, help="Routine scan interval. New completed price and flow can trigger an earlier scan.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Read feed status without writing history or posting to Discord.")
    args = parser.parse_args()
    local = dotenv_values(ROOT / ".env")
    def secret(k, default=""):
        return os.getenv(k) or local.get(k) or default
    key, webhook = secret("TRADYTICS_API_KEY"), secret("DISCORD_WEBHOOK_URL")
    if not key:
        raise SystemExit("Set TRADYTICS_API_KEY in the environment or .env")
    if args.interval < 30:
        raise SystemExit("Minimum interval is 30 seconds.")
    preference = secret("MONITOR_PRICE_SOURCE", "Auto").strip().lower()
    preference = {"auto": "Auto", "webull": "Webull", "tradytics": "Tradytics", "schwab": "Schwab"}.get(preference)
    if not preference:
        raise SystemExit("Set MONITOR_PRICE_SOURCE to Auto, Schwab, Webull or Tradytics.")
    app_key, app_secret = secret("WEBULL_APP_KEY"), secret("WEBULL_APP_SECRET")
    if preference == "Webull" and not (app_key and app_secret):
        raise SystemExit("Set WEBULL_APP_KEY and WEBULL_APP_SECRET for Webull price monitoring.")
    webull = (WebullFeedStore(Settings.load(secret), app_key, app_secret, secret("WEBULL_REGION", "us"))
              if app_key and app_secret else None)
    store = FeedStore(TradyticsClient(key, secret("TRADYTICS_AUTH_MODE", "query")))
    shared = SharedStore(repo=secret("MONITOR_GITHUB_REPO"), token=secret("MONITOR_GITHUB_TOKEN"),
                         branch=secret("MONITOR_GITHUB_BRANCH", "main"))
    if bool(shared.repo) != bool(shared.token):
        raise SystemExit("Set both shared GitHub settings, or leave both empty for the default watchlist.")
    journal = None if args.dry_run else Journal(path=secret("MONITOR_JOURNAL_PATH"), dsn=secret("MONITOR_JOURNAL_DSN"))
    schwab = make_schwab_store(secret)
    scenarios = None
    if not args.dry_run and plans_enabled(secret):
        try:
            scenarios = ScenarioMonitor(journal,webull=webull,schwab=schwab)
        except Exception as exc:
            print(f"AI paper plans unavailable ({type(exc).__name__}). Check shared journal permissions.", flush=True)
    scanner = MonitorScan(store, webull, preference, journal, schwab, scenarios)
    print(f"Quant Desk {RULES_VERSION} worker · price source {preference} · Webull {webull.settings.endpoint if webull else 'unconfigured'}", flush=True)
    scanner.kli_ai_enabled = bool(scenarios and secret("QD_AI_PROVIDER", "openai").strip().lower() == "openai")
    retry = {}
    resume_sends = 0.
    next_snapshot = 0.
    from v3_movement import enabled as v3_enabled
    from v3_daily import daily as v3_daily
    research_job = None
    next_research = 0.
    published_permissions = None
    watchlist_loaded = False
    watchlist_sha = None
    next_watchlist = 0.
    watchlist = {"enabled": False, "symbols": [], "interval_seconds": args.interval}
    config_read = snapshot_write = delivery = None
    io = ThreadPoolExecutor(max_workers=3, thread_name_prefix="monitor-io")
    once_until = time.monotonic() + 10
    try:
        while True:
            started = time.monotonic()
            if config_read is None and started >= next_watchlist:
                config_read = io.submit(shared.watchlist)
            if config_read is not None and config_read.done():
                try:
                    watchlist, watchlist_sha = config_read.result()
                except Exception as exc:
                    watchlist_sha = None
                    print(f"Shared watchlist unavailable ({type(exc).__name__}). Alerts paused.", flush=True)
                    watchlist = {"enabled": False, "symbols": [], "interval_seconds": args.interval}
                watchlist_loaded = True
                config_read = None
                next_watchlist = started + 30
            interval = max(args.interval, watchlist["interval_seconds"])
            now = datetime.now(UTC)
            permissions = feature_map(watchlist)
            symbols = [s for s, flags in permissions.items() if "monitor" in flags]
            allowed = {feature: [s for s in symbols if feature in permissions[s]] for feature in FEATURES}
            if journal and watchlist_loaded and published_permissions != allowed:
                journal.insert("watch-permissions:"+now.isoformat(),"DESK","watch_permissions","watchlist",now,allowed)
                published_permissions = allowed
            if not args.dry_run and v3_enabled("RECORD") and started >= next_research and (research_job is None or research_job.done()):
                if research_job is not None and research_job.exception():
                    print("V3 daily research will retry after its lease expires.", flush=True)
                research_job = io.submit(v3_daily, journal, now, webhook=webhook, permissions=allowed)
                next_research = started + 300
            alerts, diagnostics = scanner.run(symbols, now, interval, dry_run=args.dry_run, permissions=permissions,
                                             persisted_watchlist=bool(watchlist_sha))
            for alert_id, alert in alerts:
                if alert.get("symbol") not in allowed["discord"]:
                    continue
                retry.setdefault(alert_id, (alert, alert_deadline(alert, now)))
            if delivery and delivery[1].done():
                sent_id, result = delivery
                delay = result.result()
                if delay is None:
                    retry.pop(sent_id, None)
                else:
                    resume_sends = time.monotonic() + delay
                delivery = None
            for alert_id, (alert, deadline) in list(retry.items()):
                if deadline <= now or alert["symbol"] not in allowed["discord"]:
                    retry.pop(alert_id)
            if webhook and retry and delivery is None and started >= resume_sends:
                alert_id, (alert, deadline) = next(iter(retry.items()))
                delivery = alert_id, io.submit(_send_pending, journal, shared, webhook, alert_id, alert, deadline)

            if snapshot_write and snapshot_write.done():
                try:
                    snapshot_write.result()
                except Exception as exc:
                    print(f"Research snapshot could not sync ({type(exc).__name__}). Worker journal retained.", flush=True)
                snapshot_write = None
            if (symbols and not args.dry_run and shared.configured and not journal.dsn and snapshot_write is None
                    and started >= next_snapshot and session_state(now)["status"] == "OPEN"):
                next_snapshot = started + 15 * 60
                snapshot_write = io.submit(publish_snapshot, journal, shared, symbols, now)

            if args.dry_run and (not args.once or started >= once_until):
                for row in diagnostics:
                    print(json.dumps({"dry_run": True, **row}), flush=True)
            if args.once and started >= once_until and config_read is None and delivery is None:
                break
            time.sleep(max(0., FAST_SCAN_SECONDS - (time.monotonic() - started)))
    finally:
        if scenarios:
            scenarios.close()
        io.shutdown(wait=False, cancel_futures=True)
        store.close()
        if schwab:
            schwab.close()
        if webull:
            webull.close()


if __name__ == "__main__":
    main()
