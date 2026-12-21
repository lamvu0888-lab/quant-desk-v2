"""Worker-only, read-only futures stream. No order or account subscriptions."""
from collections import deque
from datetime import datetime, timedelta, timezone
import json
import re
from threading import Event, Lock, Thread
import time
from urllib.parse import urlsplit

import requests

from paper_stream_guard import (CONFLICT, UNKNOWN, UNAVAILABLE, RENEW, TTL,
                                GuardError, Lease, disconnect)

from market_session import rth_bounds
from schwab_futures import MAX_GAP, MINUTE, MULTIPLIER, SampledFutures
from schwab_profile import BARS, LIVE, MIN_BARS, ProfileSampler, Window
from terminal_data import numeric, positive, time_or_none
from tradytics_feed import Feed, Snapshot

PREFERENCES = "https://api.schwabapi.com/trader/v1/userPreference"
LEVEL = "LEVELONE_FUTURES"
CHART = "CHART_FUTURES"


def clock():
    return datetime.now(timezone.utc)


class StreamIssue(Exception):
    """Static, safe-to-display categories only."""


def preferences(tokens):
    token = tokens.access_token()
    for attempt in range(2):
        response = requests.get(PREFERENCES, headers={"Authorization": "Bearer " + token,
                                "Accept": "application/json"}, timeout=(4, 8), allow_redirects=False)
        if response.status_code == 401 and not attempt:
            token = tokens.access_token(rejected=token)
            continue
        break
    if response.status_code != 200:
        raise StreamIssue(f"Schwab streamer preferences HTTP {response.status_code}")
    try:
        item = response.json()["streamerInfo"][0]
        info = {k:item[k] for k in ("schwabClientCustomerId", "schwabClientCorrelId",
                "schwabClientChannel", "schwabClientFunctionId", "streamerSocketUrl")}
        if not all(isinstance(v, str) and v.strip() for v in info.values()):
            raise ValueError()
        url = urlsplit(info["streamerSocketUrl"])
        if (url.scheme != "wss" or url.port not in (None,443) or url.username is not None
                or url.query or url.fragment or "\\" in info["streamerSocketUrl"]
                or not re.fullmatch(r"(?:[a-z0-9-]+\.)+(?:schwab|schwabapi)\.com", url.hostname or "")):
            raise ValueError()
    except (KeyError, IndexError, ValueError, TypeError):
        raise StreamIssue("Missing or invalid Schwab streamer preferences") from None
    return info, token


class Leg:
    """Bind one continuous symbol to one identified, active quarterly at a time."""
    def __init__(self, root, bounds):
        self.root, self.bounds = root, bounds
        self.reset("waiting for real-time contract")

    def reset(self, reason):
        self.fields = {}
        self.realtime = False
        self.restart(reason)

    def restart(self, reason):
        # A delta usually omits the active symbol and entitlement bit. Retain
        # those on same-contract continuity breaks, never the old observations.
        self.active_since = None
        self.last = None
        self.trades = deque(maxlen=64)
        self.sampler = ProfileSampler()
        self.flow = SampledFutures()
        self.sampled = []
        self.charts = deque(maxlen=390)
        self.reason = reason

    def accept(self, service, row, received, delayed=None):
        if any(d is not None and d is not False for d in (delayed,row.get("delayed"))):
            self.reset("delayed")
            return
        if service == CHART:
            self.chart(row,received)
            return
        if "34" in row and self.fields.get("34") not in (None,row["34"]):
            live = self.realtime
            self.reset("contract roll")
            self.realtime = live
        if delayed is False or row.get("delayed") is False:
            self.realtime = True
        self.fields.update({k:row[k] for k in ("3","31","32","34","35") if k in row})
        code = self.fields.get("34")
        if not self.realtime or not isinstance(code,str) or not re.fullmatch("/"+self.root+r"[HMUZ]\d{2}",code):
            return
        expiry = time_or_none(self.fields.get("35"))
        day = self.bounds[0].date()
        months = (2000+int(code[-2:])-day.year)*12+dict(H=3,M=6,U=9,Z=12)[code[-3]]-day.month
        if (not 0 <= months <= 12 or self.fields.get("32",True) is not True
                or "31" in self.fields and numeric(self.fields["31"]) != MULTIPLIER[self.root]
                or "35" in self.fields and (not expiry or expiry < received)):
            self.restart("inactive or invalid contract")
            return
        if "11" not in row or "8" not in row:
            return  # Never count a changed bid or offer as a trade.
        at = time_or_none(row["11"])
        price, total = positive(self.fields.get("3")), positive(row["8"])
        if (not at or not self.bounds[0] <= at < self.bounds[1] or not at <= received <= at+MAX_GAP
                or not price or not total or not total.is_integer()):
            self.restart("stale or invalid trade")
            return
        if self.last and (at < self.last["at"] or total < self.last["total"]):
            self.restart("out-of-order trade or volume reset")
            return
        if self.last and (at-self.last["at"] > MAX_GAP or received-self.last["received"] > MAX_GAP):
            self.restart("gap in live contract observations")
        self.active_since = self.active_since or received
        self.last = dict(at=at, last=price, total=total, received=received, contract=code)
        self.trades.append(self.last)
        self.sampled = self.sampler.update(self.last)
        size = positive(row.get("9"))
        quote_at = time_or_none(row.get("10"))
        if not quote_at or not self.bounds[0] <= quote_at <= received:
            quote_at = None
        self.flow.append_trade(self.root, dict(self.last,
            size=size if size and size.is_integer() and size <= total else None,
            bid=positive(row.get("1")), ask=positive(row.get("2")),
            bid_at=quote_at, ask_at=quote_at))
        self.reason = "warming"

    def chart(self,row,received):
        # A chart update cannot identify a roll by itself. Require the same
        # verified active contract since before the minute and at decision time.
        start = time_or_none(row.get("1"))
        if (not self.last or not start or start.second or start.microsecond
                or not self.active_since <= start or not self.bounds[0] <= start < self.bounds[1]
                or not start+MINUTE <= received < start+2*MINUTE):
            return
        o,h,l,c,v = (positive(row.get(str(i))) for i in range(2,7))
        if not all((o,h,l,c,v)) or not l <= min(o,c) <= max(o,c) <= h or not v.is_integer():
            return
        if self.charts:
            prev = self.charts[-1]["time_utc"]
            if start < prev:
                return
            if start == prev:
                self.charts.pop()
            elif start != prev+MINUTE:
                self.charts.clear()
        self.charts.append(dict(symbol=self.last["contract"][1:], time_utc=start, received_at=received,
                                open=o, high=h, low=l, close=c, volume=v))

    def current_trade(self,now):
        if not self.bounds[0] <= now < self.bounds[1]:
            return None
        trade = next((item for item in reversed(self.trades) if item["received"] <= now),None)
        if (trade and now.replace(second=0,microsecond=0) <= trade["at"] <= trade["received"] <= now
                and now-trade["at"] <= MAX_GAP):
            return trade
        return None

    def window(self,now):
        end = now.replace(second=0,microsecond=0)
        if not self.last:
            return Window(status=self.reason)
        if not self.current_trade(now):
            return Window(status="waiting for current trade")
        code = self.last["contract"][1:]
        charts = [b for b in self.charts if b["received_at"] <= now]
        if not charts or charts[-1]["time_utc"] != end-MINUTE:
            charts = []
        sampled = self.sampled if self.sampled and self.sampled[-1]["time_utc"] == end-MINUTE else []
        use_chart = len(charts) >= MIN_BARS or len(charts) > len(sampled)
        rows = charts if use_chart else sampled
        return Window(code, tuple(rows), BARS if use_chart else LIVE, f"{len(rows)}/{MIN_BARS} min")


class StreamBook:
    def __init__(self,session):
        self.bounds = rth_bounds(session)
        self.legs = {root:Leg(root,self.bounds) for root in MULTIPLIER}

    def consume(self,message,received):
        service = message.get("service")
        if service not in (LEVEL,CHART):
            return
        if message.get("delayed") is True:
            for leg in self.legs.values():
                leg.reset("delayed")
            return
        for row in message.get("content",[]):
            key = row.get("key") or row.get("0")
            if key in ("/ES","/MES") and row.get("0",key) == key:
                self.legs[key[1:]].accept(service,row,received,message.get("delayed"))

    def window(self,now):
        options = {root:leg.window(now) for root,leg in self.legs.items()}
        best = max(options.values(),key=lambda w:(w.source==BARS and len(w.rows)>=MIN_BARS,len(w.rows)))
        if len(best.rows)>=MIN_BARS:
            return best
        return Window(status=" · ".join(f"{k} {v.status}" for k,v in options.items()))

    def sampled_feed(self, now):
        """Snapshot only observations received at or before the paper decision."""
        legs = {}
        receipts = []
        for root, leg in self.legs.items():
            trade = leg.current_trade(now)
            if not trade:
                continue
            receipts.append(trade["received"])
            # Chart bars remain separate from sampled trades: they may verify
            # a return but cannot establish volume direction.
            bars = [bar.copy() for bar in leg.charts if bar["received_at"] <= now][-2:]
            receipts.extend(bar["received_at"] for bar in bars)
            legs[root] = dict(contract=trade["contract"], last_trade=trade["at"].isoformat(),
                              points=leg.flow.completed(root, now), bars=bars)
        if not legs:
            return Feed()
        return Feed(Snapshot(legs, {"source":"Schwab","transport":"Level One","delay_minutes":0},
                             max(receipts)))


def send(ws,info,rid,service,command,parameters):
    ws.send(json.dumps({"requests":[dict(service=service,command=command,requestid=str(rid),
            SchwabClientCustomerId=info["schwabClientCustomerId"],
            SchwabClientCorrelId=info["schwabClientCorrelId"],parameters=parameters)]}))


class FuturesStream:
    """One socket per elected paper worker. Never run from a Streamlit tab."""
    def __init__(self,tokens, *, journal=None):
        self.lease = Lease(journal)
        self.reason = "inactive"
        self.start_lock = Lock()
        self.lab_codes = {}
        self.lab_cache = {}
        self.lab_session = None
        self.tokens = tokens
        self.lock = Lock()
        self.stop = Event()
        self.status = "Starting Schwab futures"
        self.book = self.thread = None
        self.retry_after = 0.
        self.conflict_session = None
        self.failures = 0

    def window(self,now):
        with self.lock:
            return self.book.window(now) if self.book else Window(status=self.status)

    def sampled_feed(self, now):
        with self.lock:
            return self.book.sampled_feed(now) if self.book else Feed()

    def lab_bars(self,session,root,code):
        if root not in ("MES","MNQ") or not re.fullmatch("/"+root+r"[HMUZ]\d{2}",code):
            raise ValueError("contract identity")
        with self.lock:
            if self.lab_session != str(session):
                self.lab_session = str(session)
                self.lab_codes.clear()
                self.lab_cache.clear()
            if self.lab_codes.setdefault(root,code)!=code:
                raise ValueError("rollover: no mixed histories")
            return list(self.lab_cache.get(code,{}).values())

    def start(self,session,authorized):
        end = rth_bounds(session)[1]
        with self.lock:
            if self.lab_session == str(session) and self.lab_codes:
                end += timedelta(seconds=10)  # Allow the final cash minute to arrive.
        self._start(session, authorized, end)

    def start_lab(self, session, opened, closed, authorized):
        """Outside cash hours use only exact micro charts, never create an SPX book."""
        cash = rth_bounds(session)
        now = clock()
        if not opened <= now < closed or (cash and cash[0] <= now < cash[1]):
            return
        with self.lock:
            if self.lab_session != str(session) or not self.lab_codes:
                return
        # Completed chart messages follow their end timestamp. Drain the same
        # read-only socket briefly without extending any entry or fill window.
        end = cash[0]+timedelta(seconds=10) if cash and now < cash[0] else closed+timedelta(seconds=60)
        self._start(session, authorized, end, (opened,closed))

    def _start(self,session,authorized,end,lab_bounds=None):
        def allowed():
            return not self.stop.is_set() and clock()<end and authorized()

        with self.start_lock:
            if (self.stop.is_set() or self.conflict_session == session or time.monotonic()<self.retry_after
                    or self.thread and self.thread.is_alive()):
                return
            self.thread = Thread(target=self._run,args=(session,allowed,lab_bounds),daemon=True,name="schwab-paper-futures")
            self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=4)

    def _run(self,session,allowed,lab_bounds=None):
        from websockets.sync.client import connect
        reason = "stream_closed"
        started = None
        claimed = False
        checked = time.monotonic()

        def persist_pause(issue):
            # Save a confirmed pause before a slow or interrupted socket close.
            nonlocal claimed
            self.lease.change("release", session, issue)
            claimed = False

        def permitted():
            nonlocal checked
            if not allowed():
                return False
            now = time.monotonic()
            if now-checked >= TTL-5:
                raise GuardError(UNAVAILABLE)
            if now-checked >= RENEW:
                self.lease.change("renew", session)
                checked = now
                if time.monotonic()-checked >= TTL-5:
                    raise GuardError(UNAVAILABLE)
            return True

        try:
            if not allowed():
                return
            self.lease.change("claim", session)
            claimed = True
            self.reason = "connecting"
            if not permitted():
                return
            info,token = preferences(self.tokens)
            if not permitted():
                return
            with connect(info["streamerSocketUrl"],open_timeout=8,close_timeout=2,max_size=2**20) as ws:
                started = time.monotonic()
                if permitted():
                    self._listen(ws,info,token,session,permitted,lab_bounds,persist_pause)
        except GuardError as exc:
            reason = str(exc)
        except StreamIssue as exc:
            reason = {"Schwab futures stream timed out": "stream_timeout",
                      "Schwab stream declined ADMIN": "login_declined",
                      "Schwab stream declined LEVELONE_FUTURES": "stream_declined",
                      "Schwab stream declined CHART_FUTURES": "chart_declined",
                      UNKNOWN: UNKNOWN}.get(str(exc), "stream_unavailable")
        except Exception:
            reason = UNKNOWN if started is not None else "stream_unavailable"
        finally:
            if self.conflict_session == session:
                reason = CONFLICT
            if claimed:
                try:
                    self.lease.change("release", session, reason)
                except GuardError:
                    reason = UNAVAILABLE
            with self.lock:
                self.book = None
                self.reason = reason
                self.status = "Schwab stream: "+reason
            age = int(time.monotonic()-started) if started is not None else 0
            print(f"paper_stream reason={reason} age_s={age} worker={self.lease.worker}",flush=True)
            if allowed():
                self.failures += 1
                self.retry_after = time.monotonic()+min(900,30*2**min(self.failures,5))

    def _listen(self,ws,info,token,session,allowed,lab_bounds=None,persist_pause=None):
        send(ws,info,1,"ADMIN","LOGIN",dict(Authorization=token,SchwabClientChannel=info["schwabClientChannel"],
                                             SchwabClientFunctionId=info["schwabClientFunctionId"]))
        pending = {"1":"ADMIN"}
        requested=set()
        accepted=set()
        additions={}
        enabled = set()
        started = last = time.monotonic()
        while allowed():
            now = time.monotonic()
            if (("1" in pending or "2" in pending) and now-started>25) or now-last>(150 if lab_bounds else 60):
                raise StreamIssue("Schwab futures stream timed out")
            if CHART in enabled:
                with self.lock:
                    codes=set(self.lab_codes.values()) if self.lab_session==str(session) else set()
                extra=codes-requested
                if extra:
                    request_id=str(4+len(requested))
                    requested.update(extra)
                    additions[request_id]=extra
                    pending[request_id]=CHART
                    send(ws,info,int(request_id),CHART,"ADD",dict(keys=",".join(sorted(extra)),fields="0,1,2,3,4,5,6"))
            try:
                frame = json.loads(ws.recv(timeout=1))
            except TimeoutError:
                continue
            if not allowed():
                return
            received = clock()
            issue = disconnect(frame)
            if issue == CONFLICT:
                self.conflict_session = session
            if issue and persist_pause:
                persist_pause(issue)
            if issue == CONFLICT:
                raise StreamIssue("Schwab session conflict")
            if issue:
                raise StreamIssue(issue)
            for reply in frame.get("response",[]):
                rid = str(reply.get("requestid"))
                service = pending.pop(rid,None)
                if not service or service != reply.get("service"):
                    raise StreamIssue("Unexpected Schwab stream response")
                if reply.get("content",{}).get("code") != 0:
                    if service == CHART and not lab_bounds:
                        self.reason = "chart_declined"
                        continue  # Level One can still supply a separately labeled estimate.
                    raise StreamIssue("Schwab stream declined "+service)
                if rid in additions:
                    accepted.update(additions.pop(rid))
                enabled.add(service)
                if service == CHART:
                    self.reason = "receiving"
                if service=="ADMIN" and lab_bounds:
                    with self.lock:
                        requested.update(self.lab_codes.values())
                    if not requested or self.lab_session!=str(session):
                        return
                    additions["2"]=requested.copy()
                    pending["2"]=CHART
                    send(ws,info,2,CHART,"SUBS",dict(keys=",".join(sorted(requested)),fields="0,1,2,3,4,5,6"))
                elif service=="ADMIN":
                    send(ws,info,2,LEVEL,"SUBS",dict(keys="/ES,/MES",fields="0,1,2,3,8,9,10,11,31,32,34,35"))
                    send(ws,info,3,CHART,"SUBS",dict(keys="/ES,/MES",fields="0,1,2,3,4,5,6"))
                    pending.update({"2":LEVEL,"3":CHART})
                elif service==LEVEL:
                    with self.lock:
                        self.book = StreamBook(session)
                    print("Schwab paper futures Level One subscribed.",flush=True)
            for msg in frame.get("data",[]):
                if msg.get("service") in enabled and msg.get("service") in (CHART,LEVEL):
                    fresh = False
                    with self.lock:
                        if lab_bounds and accepted and self.lab_session==str(session) and msg["service"]==CHART:
                            from futures_lab.stream_bars import ingest
                            ingest(self.lab_cache,accepted,msg,received,lab_bounds)
                            if any(received.replace(second=0,microsecond=0) in self.lab_cache.get(code,{}) for code in accepted):
                                last = time.monotonic()
                                self.failures = 0
                        elif self.book:
                            if accepted and self.lab_session==str(session) and msg["service"]==CHART:
                                from futures_lab.stream_bars import ingest
                                ingest(self.lab_cache,accepted,msg,received,self.book.bounds)
                            self.book.consume(msg,received)
                            fresh = any(leg.last and leg.last["received"] == received for leg in self.book.legs.values())
                    if msg["service"]==LEVEL and fresh:
                        last = time.monotonic()
                        if last-started>120:
                            self.failures = 0
