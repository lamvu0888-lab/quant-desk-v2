"""One-way paper notifications. No broker, relay, or database access."""
from datetime import datetime, timedelta, timezone
import os
import queue
import re
import threading
import time

import requests

from instrument_universe import OCC
from market_session import ET
from ranked_position import approved_series

URL = "https://api.pushover.net/1/messages.json"


def log(msg):
    print("QD_PUSH " + msg, flush=True)


def et(ts):
    return datetime.fromtimestamp(ts, ET).strftime("%H:%M:%S.%f")[:-3] + " ET"


def epoch(s):
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if not d.tzinfo:
        raise ValueError("missing timezone")
    return d.timestamp()


def price(n):
    return f"${n:.2f}" if round(n, 2) == n else f"${n}"


def notice(kind, t, now, window=90):
    """Return only fields intended for the phone, detached from mutable trade rows."""
    if kind == "TEST":
        title = "PAPER TEST · PENDING · SPY 675 CALL 12/21/26"
        body = ("SIMULATED EXAMPLE — not a trade instruction\n"
                f"Unfilled · ranked 2 @ $2.40 · valid until {et(now+60)}\n"
                "Underlying target $677.00 / $679.00\n"
                "EMA 9/21 trend pullback · Original\n"
                "Latency check only")
        return ("TEST", title, body, now, now+60)
    multi = kind.startswith("SWING_")
    plan = t.get("plan") or {}
    rec = plan.get("contract_recommendation") or {}
    rank = rec.get("selected") or {}
    code = t.get("option_code") if multi else t.get("contract") or rank.get("contract")
    book = f"{t['mode']} · {t['variant']}" if multi else t.get("track", "Original")
    setup = (t.get("setup") if multi else plan.get("setup")) or book
    detail = setup if setup == book else f"{setup} · {book}"
    deadline = None
    if kind == "PENDING":
        spec, _ = approved_series(t, datetime.fromtimestamp(now, timezone.utc))
        if not spec:
            return
        code = spec.code
        origin = epoch(t["origin"])
        deadline = min(epoch(rec["expires_at"]), origin+window, spec.last_trade.timestamp())
        if deadline-now < 1:
            return
        line = f"Unfilled · ranked {rank['quantity']} @ {price(rank['ask'])} · valid until {et(deadline)}"
    elif kind == "CANCELLED":
        origin = now
        line = "No fill · " + str(t.get("reason") or "Skipped")[:110]
    elif kind in ("FILLED", "SWING_FILLED"):
        origin = epoch(t["option_opened" if multi else "opened"])
        qty, amount = (1, t["option_entry"]) if multi else (t["qty"], t["entry_ask"])
        line = f"Filled {qty} @ {price(amount)}"
        kind = "FILLED"
    elif kind == "EXIT":
        f = t["fills"][-1]
        kind = "PARTIAL EXIT" if t["remaining"] else "FINAL EXIT"
        origin = epoch(f["at"])
        line = f"{f['qty']} @ {price(f['bid'])} · {t['remaining']} left · {f['reason']}"
    elif kind == "SWING_EXIT":
        kind = "FINAL EXIT"
        origin = epoch(t["option_closed"])
        line = f"1 @ {price(t['option_exit'])} · 0 left · {t.get('exit_reason','Exit')}"
    elif kind == "UNRESOLVED":
        origin, line = now, "Exit unverified · no confirmed fill"
    else:
        raise ValueError("unknown event")
    m = OCC.fullmatch(str(code or "").replace(" ", "").upper())
    if m:
        root, day, side, strike = m.groups()
        strike_text = f"{int(strike)/1000:.3f}".rstrip("0").rstrip(".")
        label = f"{root} {strike_text} {'CALL' if side=='C' else 'PUT'} {day[2:4]}/{day[4:]}/{day[:2]}"
    else:
        label = t["symbol"] + " · contract unavailable"
    if kind in ("PENDING", "FILLED"):
        from paper_engine import ATM_BOOKS
        levels = [t.get("target")] if multi else [plan.get("tp1"), None if book in ATM_BOOKS else plan.get("tp2")]
        levels = [price(x) for x in levels if isinstance(x,(int,float))]
        if levels:
            line += "\nUnderlying target " + " / ".join(levels)
    return kind, f"PAPER {kind} · {label}", f"{line}\n{detail}", origin, deadline


class Sender:
    channel = "pushover"

    def __init__(self, token, user):
        self.auth = dict(token=token, user=user)
        self.queue = queue.Queue(256)
        self.http = requests.Session()
        self.http.trust_env = False
        self.disabled = False
        self.pending = {}
        self.pause = 0

    def emit(self, kind, row, window=90):
        try:
            if self.disabled:
                return
            hook = time.time()
            if kind == "PENDING":
                if self.pending.get(row["id"], 0) > hook:
                    return
                self.pending = {k:v for k,v in self.pending.items() if v > hook}
            msg = notice(kind, row, hook, window)
            if msg:
                self.queue.put_nowait((hook, msg))
                if kind == "PENDING":
                    self.pending[row["id"]] = msg[-1]
        except queue.Full:
            log("queue full, alert dropped")
        except Exception:
            log("invalid paper alert suppressed")

    def deliver(self, payload):
        return self.http.post(URL, data=payload, timeout=(2, 4), allow_redirects=False)

    def accepted(self, response):
        return response.status_code == 200 and response.json().get("status") == 1

    def send(self, hook, msg):
        kind, title, body, origin, deadline = msg
        sent = time.time()
        payload = dict(self.auth, title=title, message=f"{body}\nSent {et(sent)}", priority=0)
        if deadline:
            ttl = int(deadline-sent)
            if ttl < 1:
                log("expired pending suppressed")
                return False
            payload["ttl"] = ttl
        start = time.perf_counter()
        status = "unconfirmed"
        try:
            response = self.deliver(payload)
            if self.accepted(response):
                status = "accepted"
            else:
                status = f"rejected_{response.status_code}"
                if response.status_code == 429 and self.channel == "discord":
                    self.pause = max(1, float(response.headers.get("Retry-After", 30)))
                elif response.status_code in (400,401,403,404,429):
                    self.disabled = True
        except Exception:
            pass  # Never log request data or resend an ambiguous delivery.
        elapsed = (time.perf_counter()-start)*1000
        log(f"{self.channel} {kind} {status} sent={et(sent)} source_hook_ms={(hook-origin)*1000:.1f} "
            f"queue_ms={(sent-hook)*1000:.1f} api_ms={elapsed:.1f}")
        return status == "accepted"

    def run(self):
        while not self.disabled:
            item = self.queue.get()
            try:
                if not self.send(*item):
                    if self.pause:
                        delay, self.pause = self.pause, 0
                        time.sleep(delay)
                        if not self.send(*item) and self.pause:
                            time.sleep(self.pause)
                            self.pause = 0
                    elif item[1][-1] is None or item[1][-1] > time.time():
                        time.sleep(5)
            except Exception:
                log("delivery error")
            finally:
                self.queue.task_done()
        log(self.channel + " disabled after API refusal, check configuration or quota")


class Discord(Sender):
    channel = "discord"

    def __init__(self, webhook):
        from urllib.parse import parse_qs
        from discord_monitor import webhook_url
        super().__init__(None, None)
        url = webhook_url(webhook)
        self.url = url._replace(query="").geturl()
        self.params = {"wait":"true"}
        thread = parse_qs(url.query).get("thread_id", [""])[0]
        if thread.isdecimal():
            self.params["thread_id"] = thread

    def deliver(self, payload):
        body = {"content": "**" + payload["title"] + "**\n" + payload["message"],
                "allowed_mentions": {"parse": []}}
        return self.http.post(self.url, params=self.params, json=body,
                              timeout=(2, 4), allow_redirects=False)

    def accepted(self, response):
        return response.status_code == 200 and bool(response.json().get("id"))


class Channels:
    def __init__(self, senders):
        self.senders = senders

    def emit(self, kind, row, window=90):
        for sender in self.senders:
            sender.emit(kind, row, window)


def start():
    senders = []
    token, user = (os.getenv(k, "").strip() for k in ("QD_PUSH_TOKEN", "QD_PUSH_USER"))
    if all(re.fullmatch("[a-zA-Z0-9]{30}", key) for key in (token, user)) and token != user:
        senders.append(Sender(token, user))
    else:
        log("pushover inactive - missing or invalid configuration")
    try:
        senders.append(Discord(os.getenv("DISCORD_WEBHOOK_URL","").strip()))
    except Exception:
        log("discord inactive - missing or invalid configuration")
    if not senders:
        return None
    for sender in senders:
        threading.Thread(target=sender.run, daemon=True, name="paper-"+sender.channel).start()
        log(sender.channel + " paper notifications configured")
    channels = Channels(senders)
    until = os.getenv("QD_PUSH_TEST_UNTIL", "")
    if re.fullmatch("[0-9]{10}", until) and 0 < int(until)-time.time() <= 900:
        channels.emit("TEST", {})
    return channels
