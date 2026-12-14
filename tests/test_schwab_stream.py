"""No live auth, broker or network required."""
from datetime import date, timedelta
import json
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

from market_session import rth_bounds
from profile_context import build
from schwab_profile import BARS, LIVE, MIN_BARS, sample_window
from schwab_stream import CHART, LEVEL, FuturesStream, StreamBook, StreamIssue, preferences
from tradytics_feed import Feed, Snapshot

DAY = date(2026,12,14)
OPEN, CLOSE = rth_bounds(DAY)
M = timedelta(minutes=1)
NOW = OPEN + MIN_BARS*M
INFO = dict(schwabClientCustomerId="customer",schwabClientCorrelId="corr",schwabClientChannel="channel",
            schwabClientFunctionId="function",streamerSocketUrl="wss://streamer-api.schwab.com/ws")


def ms(at):
    return int(at.timestamp()*1000)


def tick(s,root="ES",initial=False):
    data = {"key":"/"+root,"3":7010+s%4*.25,"8":2000+s,"11":ms(OPEN+timedelta(seconds=s))}
    if initial:
        data.update({"34":"/"+root+"Z26","delayed":False,"31":50 if root=="ES" else 5,"32":True})
    return data


def bar(s):
    return {"key":"/ES","1":ms(OPEN+timedelta(seconds=s)), "2":7009,"3":7012,"4":7008,"5":7010,"6":200}


def series(*,root="ES",charts=False,exclude=(),seconds=600):
    book = StreamBook(DAY)
    for s in range(0,seconds+1,5):
        now=OPEN+timedelta(seconds=s)
        if s not in exclude:
            book.consume(dict(service=LEVEL,content=[tick(s,root,initial=s==0)]),now)
        if charts and s and not s%60:
            book.consume(dict(service=CHART,content=[bar(s-60)]),now)
    return book


@pytest.mark.parametrize("charts,root,label,volume",[(True,"ES",BARS,200),(False,"ES",LIVE,55),(False,"MES",LIVE,55)])
def test_stream_through_frozen_paper_profile(charts,root,label,volume):
    book = series(charts=charts,root=root)
    win = book.window(NOW)
    assert win.source == label and win.contract == root+"Z26"
    assert len(win.rows)==10 and sum(r["volume"] for r in win.rows)==10*volume
    ctx = SimpleNamespace(ticker="SPX",session=DAY,now=NOW,price_provider="Schwab",paused=False,
                          preview=False,schwab_store=Mock(),profile_stream=win)
    cash = [dict(time_utc=OPEN+i*M,symbol="SPX",open=7000,high=7001,low=6999,close=7000) for i in range(10)]
    result = build(ctx,{},validated_rows=cash)
    assert result["source"]==label and result["current"]["volume"]==10*volume
    assert result["developing"]["through"]==(NOW-2*M).isoformat()
    assert result["developing"]["volume"]==8*volume and not result["prior"]
    assert result["basis"] == (10 if charts else 10.75)
    ctx.schwab_store.get.assert_not_called()


def test_no_future_data_or_stale_leg_even_during_cache_refresh():
    book=series(charts=True)
    assert not book.window(NOW-timedelta(seconds=1)).rows
    assert not book.window(NOW+timedelta(seconds=13)).rows
    book.consume(dict(service=LEVEL, content=[tick(601)]),NOW+timedelta(seconds=1))
    assert book.window(NOW).source==BARS
    book.consume(dict(service=CHART,content=[bar(600)]),NOW+timedelta(seconds=2))
    assert book.window(NOW+timedelta(seconds=2)).rows[-1]["time_utc"]==NOW-M


def test_invalid_chart_uses_one_contiguous_quote_source_only():
    book=series(charts=True,seconds=595)
    book.consume(dict(service=LEVEL,content=[tick(600)]),NOW)
    for bad in ({"4":7100},{"6":0},{"6":-1},{"6":True},{"1":ms(NOW)},{"key":"/MES"}):
        book.consume(dict(service=CHART,content=[bar(540)|bad]),NOW)
    assert book.window(NOW).source==LIVE
    book.consume(dict(service=CHART,content=[bar(540),bar(540)]),NOW)
    assert book.window(NOW).source==BARS and len(book.window(NOW).rows)==10


@pytest.mark.parametrize("override",[{"delayed":True},{"34":"/ESH27"},{"8":1},{"32":False},
                                      {"34":"/MESZ26"},{"35":"bad"},{"31":5},{"11":ms(OPEN)}])
def test_unsafe_or_rolled_leg_drops_both_windows(override):
    book=series(charts=True)
    book.consume(dict(service=LEVEL,content=[tick(601)|override]),NOW+timedelta(seconds=1))
    assert not book.window(NOW+timedelta(seconds=1)).rows


def test_continuous_symbol_needs_real_time_and_unbroken_contract_observations():
    assert not series(exclude=range(5,600),charts=True).window(NOW).rows
    assert not series(exclude=[0]).window(NOW).rows
    assert not series(exclude=[270,275,280],charts=True).window(NOW).rows
    book=series()
    book.consume(dict(service=LEVEL,delayed=True,content=[]),NOW)
    assert not book.window(NOW).rows


def test_initial_preopen_trade_does_not_strand_subsequent_deltas():
    book=StreamBook(DAY)
    book.consume(dict(service=LEVEL,content=[tick(-1,initial=True)]),OPEN)
    for s in range(0,601,5):
        book.consume(dict(service=LEVEL,content=[tick(s)]),OPEN+timedelta(seconds=s))
    assert book.window(NOW).source==LIVE


def test_warmup_explains_stream_and_rest_rejection_without_raw_errors():
    ctx=SimpleNamespace(session=DAY,now=NOW,profile_stream=series(seconds=580).window(NOW),
                        schwab_store=SimpleNamespace(client=SimpleNamespace(supports_futures_proxy=True)),
                        profile_quotes=Feed(Snapshot({},{"source":"Schwab","futures_issues":{"ES":"inactive contract"}},NOW)))
    result=sample_window(ctx)
    assert not result.rows and "inactive contract" in result.status and "Stream" in result.status


@pytest.mark.parametrize("url",["ws://streamer-api.schwab.com/ws","wss://schwab.com.evil.org/ws",
                                "wss://id@streamer-api.schwab.com/ws","wss://other.com/ws","wss://host.schwab.com:81/ws",
                                "wss://host.schwab.com/ws?next=evil","wss://host.schwab.com/ws#redirect"])
def test_untrusted_stream_preferences(monkeypatch,url):
    get=Mock(return_value=Mock(status_code=200,json=lambda:{"streamerInfo":[dict(INFO,streamerSocketUrl=url)]}))
    monkeypatch.setattr("schwab_stream.requests.get",get)
    with pytest.raises(StreamIssue,match="invalid"):
        preferences(Mock(access_token=lambda:"dummy"))
    assert get.call_args.kwargs["allow_redirects"] is False


def test_auth_retry_and_optional_chart_decline(monkeypatch):
    tokens=Mock()
    tokens.access_token.side_effect=["old","renewed"]
    monkeypatch.setattr("schwab_stream.requests.get",Mock(side_effect=[
        Mock(status_code=401),Mock(status_code=200,json=lambda:{"streamerInfo":[INFO]})]))
    info,token=preferences(tokens)
    tokens.access_token.assert_called_with(rejected="old")
    assert info==INFO and token=="renewed"
    monkeypatch.setattr("schwab_stream.clock",lambda:OPEN)
    replies=[{"response":[{"requestid":i,"service":service,"content":{"code":code}}]}
             for i,service,code in [(1,"ADMIN",0),(2,LEVEL,0),(3,CHART,3)]]
    replies.append({"data":[{"service":LEVEL,"content":[tick(0,initial=True)]}]})
    ws=Mock()
    ws.recv.side_effect=lambda timeout:json.dumps(replies.pop(0))
    stream=FuturesStream(tokens)
    stream._listen(ws,info,token,DAY,lambda:bool(replies) or ws.recv.call_count==4 and not stream.book.legs["ES"].last)
    requests=[json.loads(c.args[0])["requests"][0] for c in ws.send.call_args_list]
    assert [r["service"] for r in requests]==["ADMIN",LEVEL,CHART]
    assert all(r["parameters"]["keys"]=="/ES,/MES" for r in requests[1:])
    assert stream.book.legs["ES"].last["at"]==OPEN


def test_no_repeated_login_on_session_conflict():
    stream=FuturesStream(Mock())
    ws=Mock()
    ws.recv.return_value=json.dumps({"notify":[{"msg":"duplicate session"}]})
    with pytest.raises(StreamIssue,match="session conflict"):
        stream._listen(ws,INFO,"dummy",DAY,lambda:True)
    stream.start(DAY,lambda:True)
    assert stream.thread is None
