"""Network-free fixture tests. Optional Postgres uses a dedicated test DSN."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import http.client
import json
import os
from threading import Event, Thread
import time
from types import SimpleNamespace
import uuid

import pytest

from market_session import rth_bounds
from research_journal import Journal
from tests.test_tradytics_priority import Reply
from tests.test_tradytics_shadow import NOW, DAY, scan, history, gamma
from tradytics_bridge import quotes, serve, sources
from tradytics_collector import due, main, probe
from tradytics_export import export
from tradytics_feed import FeedError, Snapshot, TradyticsClient
from tradytics_panel import fast_run
from tradytics_shadow import read_jsonl, run_replay
from tradytics_shared import SharedCache, _reserve, _reuse, _visible
from tradytics_stream import capture, messages


@pytest.fixture
def cache(tmp_path):
    c = SharedCache("test-cache", path=tmp_path/"test.sqlite")
    c.initialize()
    return c


def shared_read(cache):
    hits, wait, go = [], Event(), Event()

    def request(*args, **kwargs):
        hits.append(kwargs["params"])
        wait.set()
        go.wait(2)
        return Reply(200, {"data": [{"symbol":"SPY"}]})

    def job(i):
        client = TradyticsClient("test-key", transport=request, cache=cache)
        return client.get("expirations", symbol="SPY", date=None)

    with ThreadPoolExecutor(4) as pool:
        tasks = [pool.submit(job, i) for i in range(4)]
        assert wait.wait(2)
        time.sleep(.06)
        go.set()
        snapshots = [x.result() for x in tasks]
    assert len(hits) == 1
    assert len({s.received_at for s in snapshots}) == 1
    assert sum(bool(s.meta.get("shared_hit")) for s in snapshots) == 3
    with pytest.raises(FeedError, match="different key"):
        TradyticsClient("another", transport=request, cache=cache).get("expirations", symbol="SPY")
    assert len(hits) == 1
    assert cache.read({"a": ("expirations", {"symbol":"SPY", "dte":0})}) == {}


def test_concurrent_readers_share_request_and_keep_receipt(cache):
    shared_read(cache)


def test_postgres_consumers():
    dsn = os.getenv("QUANT_DESK_TEST_PG_DSN")
    if not dsn:
        pytest.skip("Needs dedicated temporary PostgreSQL")
    from tests.test_openai_postgres import target
    for key in ("MONITOR_JOURNAL_DSN", "TRADYTICS_CACHE_DSN", "QD_REPLAY_DSN"):
        if os.getenv(key) and target(dsn) == target(os.getenv(key)):
            pytest.skip("Never use a production database")
    c = SharedCache(uuid.uuid4().hex, dsn=dsn)
    c.initialize()
    shared_read(c)
    with c.transaction() as sql:
        assert sql("SHOW transaction_read_only").fetchone()[0] == "on"


def test_half_day_scheduling_and_no_repeated_poll():
    start, stop = rth_bounds("2026-11-27")
    slots = {}
    assert not list(due(start-timedelta(seconds=1), slots))
    tasks = list(due(start, slots))
    assert len(tasks) == 14 and not any(n.startswith("insights") for n, _ in tasks)
    assert not list(due(start+timedelta(seconds=29), slots))
    assert len(list(due(start+timedelta(seconds=30), slots))) == 4
    assert not list(due(stop, slots))
    assert not list(due(start+timedelta(days=1), slots))
    assert len(list(due(start, {}, advisory=True, compare=True))) == 18
    assert not _reuse("gamma_0dte", {}, 30.42, 60.1)
    assert _reuse("gamma_0dte", {}, 60.1, 61)
    assert not _reuse("timeline", {"interval":"1m"}, 119, 120)
    assert _visible("exposure", {"symbol":"SPY"}) >= 300


def test_aggregate_throttle_priority_daily_rollover():
    state = {}
    for i in range(140):
        _reserve(state, 100, "flow", "options", 1000, False)
    with pytest.raises(FeedError, match="minute"):
        _reserve(state, 100, "flow", "options", 1000, False)
    _reserve(state, 100, "timeline", "options", 1000, True)
    state["remaining"] = 1000
    with pytest.raises(FeedError, match="reserve"):
        _reserve(state, 500, "timeline", "options", 1000, True)
    _reserve(state, 86401, "timeline", "options", 1000, True)
    assert state["remaining"] == 49999


@pytest.mark.parametrize("status,code,affected", [
    (403,"plan_required",False), (403,"missing_scope",True), (429,"rate_limited",True), (410,"gone",False)])
def test_cross_worker_failures_have_correct_scope(cache,status,code,affected):
    hits = []
    def get(url, **kwargs):
        hits.append(url)
        return Reply(status, {"error":{"code":code}}) if len(hits)==1 else Reply(200,{"data":[]})
    def read(name):
        return TradyticsClient("test-key", transport=get, cache=cache).get(name, symbol="SPX")
    with pytest.raises(FeedError):
        read("gamma_0dte")
    with pytest.raises(FeedError):
        read("gamma_0dte")
    if affected:
        with pytest.raises(FeedError):
            read("timeline")
        assert len(hits)==1
    else:
        assert read("timeline").data == []
        assert len(hits)==2


def test_no_side_effect_when_only_viewer_configured(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADYTICS_CACHE_PATH", str(tmp_path/"absent"))
    monkeypatch.setenv("TRADYTICS_CACHE_NAMESPACE", "test-cache")
    monkeypatch.delenv("TRADYTICS_SHARE_REQUESTS", raising=False)
    c = TradyticsClient("fake", transport=lambda *a,**kw: Reply(200,{"data":[]}))
    assert c.get("indices").data == [] and not list(tmp_path.iterdir())
    monkeypatch.setenv("TRADYTICS_SHARE_REQUESTS","1")
    c = TradyticsClient("fake", transport=lambda *a,**kw: pytest.fail("unbudgeted network"))
    with pytest.raises(FeedError, match="Shared feed"):
        c.get("indices")


def test_paginated_cache_and_authenticated_read_only_bridge(cache):
    packet = {"data": [{"symbol":"SPX","id":4,"next_url":"sensitive"}],
              "next_cursor":"private", "meta":{"apiKey":"private"}}
    c = TradyticsClient("fake", transport=lambda *a,**kw: Reply(200,packet),cache=cache)
    assert c.get("flow", symbol="SPX", limit=250).cursor=="private"
    token = "z"*32
    with serve(cache, token, port=0) as server:
        thread = Thread(target=server.serve_forever,daemon=True)
        thread.start()
        def get(path, key):
            conn = http.client.HTTPConnection("127.0.0.1",server.server_port, timeout=2)
            try:
                conn.request("GET", path, headers={"Authorization":"Bearer "+key})
                r = conn.getresponse()
                return r.status, r.read()
            finally:
                conn.close()
        try:
            path="/v1/snapshot?symbol=SPX"
            assert get(path, "bad")[0]==403
            assert get(path+"&endpoint=foo", token)[0]==400
            code, body=get(path,token)
            assert code==200 and b"private" not in body and b"sensitive" not in body
            assert json.loads(body)["flow"]["meta"]["incomplete_sample"]
        finally:
            server.shutdown()
            thread.join(2)


def test_export_replays_only_persisted_observations(tmp_path,cache,monkeypatch):
    journal = Journal(path=tmp_path/"journal.sqlite",dsn="")
    for i,row in enumerate([scan(), history()]):
        journal.insert(str(i), row["symbol"], row["kind"], DAY, row["origin"], row["payload"])
    monkeypatch.setenv("QD_REPLAY_PATH", str(journal.path))
    monkeypatch.delenv("QD_REPLAY_DSN",raising=False)
    before = journal.path.read_bytes()
    g = gamma()
    now = datetime.fromisoformat(g["received_at"])
    fixture = SimpleNamespace(_request=lambda *a,**kw:Snapshot(g["data"], {"http_ms":18}, now),
                              budget=lambda:dict(daily_reserve=1000, vendor_day_remaining=44900))
    cache.fetch(fixture,*sources("SPX")["dealer"])
    cache.fetch(fixture,"gamma_0dte",dict(symbol="SPX",view="strikes",date=DAY))
    packet=dict(type="event", ch="dealer", sym="SPX",seq=7,data={**g["data"],"dte":0})
    assert capture(cache,packet,now-timedelta(seconds=1),None)==7
    assert capture(cache,packet,now,7)==7
    target = tmp_path/"export"
    export(cache,NOW.date(),target)
    assert before == journal.path.read_bytes()
    manifest=json.loads((target/"manifest.json").read_text())
    for file, attrs in manifest["files"].items():
        assert sha256((target/file).read_bytes()).hexdigest()==attrs["sha256"]
    assert manifest["files"]["gamma.jsonl"]["records"]==2
    assert manifest["http_ms"]["gamma_0dte"]["p95"]==18
    report = run_replay(read_jsonl(target/"scans.jsonl"), read_jsonl(target/"gamma.jsonl"))
    assert report["gamma"]["paired_runs"]==1 and report["gamma"]["matched"]==1
    assert report["gamma"]["median_rest_minus_stream_s"]==1
    assert report["promotion"] is False
    with pytest.raises(FileExistsError):
        export(cache,NOW.date(),target)


def test_probe_and_no_implicit_online(monkeypatch,capsys):
    monkeypatch.setattr("sys.argv", ["collector", "collect"])
    with pytest.raises(SystemExit):
        main()
    def get(url,**kw):
        return Reply(200,{"data":{"time":"fake","title":"private","levels":{}}})
    assert probe(TradyticsClient("mock",transport=get))==0
    out=capsys.readouterr().out
    assert len(out.splitlines())==8 and "private" not in out
    assert list(messages([b": heartbeat", b'data: {"type":"event"}', b""]))==[{"type":"event"}]
    assert list(messages([b'data: {}', b""],datetime(2020,1,1,tzinfo=timezone.utc)))==[]


def test_display_uses_original_clocks_and_verified_cash_only(tmp_path):
    ctx=SimpleNamespace(ticker="SPX",paused=False,session=NOW.date(),now=NOW)
    assert fast_run(ctx,gamma())["symbol"]=="SPX"
    assert fast_run(ctx,gamma(stale=True)) is None
    assert fast_run(ctx,gamma(offset=-65)) is None
    assert fast_run(ctx,gamma(lag=10)) is None
    assert fast_run(ctx,gamma(symbol="SPY")) is None
    row=dict(time=NOW.isoformat(),received_at=NOW.isoformat(),price=4015,symbol="SPX",source="Schwab",verified=True)
    path=tmp_path/"quotes"
    path.write_text("\n".join(map(json.dumps,[row,dict(row,source="Demo"),dict(row,stale=True),dict(row,verified=False)])))
    assert len(quotes(path,"SPX"))==1


def test_comparison_requires_matching_strike_values_and_clocks():
    from tradytics_export import _comparison
    first = gamma(rows=[dict(strike=100,net=12),dict(strike=101,net=10)])
    second = gamma(rows=[dict(strike=101,net=10),dict(strike=100,net=12)],greek="gamma",dte=0)
    key = _comparison(first,"gamma_0dte")
    assert key and key == _comparison(second,"exposure")
    second["data"]["rows"][0]["net"] = -10
    assert key != _comparison(second,"exposure")
    second["data"]["dte"]=1
    assert not _comparison(second,"exposure")
    assert not _comparison(dict(first,meta={"stale":True}),"gamma_0dte")


def test_late_rate_header_cannot_shorten_account_cooldown(cache):
    def other_request(*args, **kwargs):
        bad = TradyticsClient("test-key", cache=cache, transport=lambda *a, **kw: Reply(401, {}))
        with pytest.raises(FeedError, match="rejected"):
            bad.get("indices")
        good = Reply(200, {"data": []})
        good.headers = {"X-RateLimit-Remaining": "0"}
        return good

    TradyticsClient("test-key", cache=cache, transport=other_request).get("timeline", symbol="SPX")
    with cache.transaction() as sql:
        until, reason = cache._lock(sql)["blocked"]["*"]
    assert reason == "CHECK KEY" and until - time.time() > 290


def test_stream_cannot_open_under_different_account(cache, monkeypatch):
    import tradytics_stream as stream
    TradyticsClient("test-key", cache=cache, transport=lambda *a, **kw: Reply(200, {"data": []})).get("indices")
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(stream, "rth_bounds", lambda _: (now-timedelta(minutes=1), now+timedelta(minutes=1)))
    monkeypatch.setattr(stream.requests, "get", lambda *a, **kw: pytest.fail("cross-account request"))
    with pytest.raises(FeedError, match="different key"):
        stream.listen(cache, "second-key")


@pytest.mark.parametrize("flag", [{"stale": True}, {"realtime": False}, {"synthetic": True}, {"delayed": True},
                                  {"meta": {"dte": 1}}, {"dte": 1}, {"meta": {"incomplete_sample": True}}])
def test_stream_rejects_conflicting_evidence(cache, flag):
    data = gamma(dte=0, expiry=DAY)["data"]
    packet = dict(type="event", ch="dealer", sym="SPX", seq=7, data=data)
    if "dte" in flag:
        data.update(flag)
    else:
        packet.update(flag)
    assert capture(cache, packet, NOW, None) == 7
    with cache.transaction() as sql:
        assert sql("SELECT result FROM qd_td_samples").fetchone()[0] == "UNMATCHED"


def test_timeline_request_spanning_minute_is_not_reused(cache, monkeypatch):
    start = NOW.replace(second=59, microsecond=800000)
    receipt = start + timedelta(seconds=.4)
    monkeypatch.setattr("tradytics_shared.time.time", lambda: receipt.timestamp()+.8)
    hits = []
    def read(*a, **kw):
        first = not hits
        hits.append(1)
        return Snapshot([], {"http_started_at": (start if first else receipt).isoformat()}, receipt)
    fixture = SimpleNamespace(_request=read, budget=lambda: dict(daily_reserve=1000, vendor_day_remaining=44900))
    for _ in range(3):
        cache.fetch(fixture, "timeline", dict(symbol="SPX", interval="1m"))
    assert len(hits) == 2
