import base64
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from unittest.mock import Mock

from PIL import Image
import pytest

from market_session import ET
from morning_capture import INTERVALS, KIND, MAX_JPEG_BYTES, PREFIX, SYMBOLS, cleanup, load, status, submit
from research_journal import Journal
from tests.test_openai_postgres import worker_journals


M = timedelta(minutes=1)
NOW = datetime(2026, 12, 14, 8, 55, tzinfo=ET)
DAY = "2026-12-14"


def jpeg(size=(960, 540), color="navy", fmt="JPEG"):
    out = BytesIO()
    Image.new("RGB", size, color).save(out, fmt, comment=b"private", exif=b"Exif\x00\x00private")
    return PREFIX + base64.b64encode(out.getvalue()).decode()


IMAGES = [jpeg(color=(10, 20*i, 150)) for i in range(7)]


def batch(symbol="SPX", at=NOW):
    stamp = at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return dict(action="submit", session=str(at.astimezone(ET).date()), symbol=SYMBOLS[symbol],
                frames=[dict(interval=s, captured_at=stamp, image=url) for s,url in zip(INTERVALS, IMAGES)])


@pytest.fixture
def journal(tmp_path):
    return Journal(tmp_path/"captures.sqlite", dsn="")


def exercise(journal):
    assert status(journal, NOW) == dict(ok=True, eligible=True, session=DAY, received=[])
    data = batch()
    data["frames"][-1]["image"] = jpeg(color="red")
    reply = submit(journal, NOW, data)
    assert reply == dict(ok=True, eligible=True, session=DAY, received=["SPX"])
    assert submit(journal, NOW+M, data) == reply
    assert not submit(journal, NOW+M, batch())["ok"]
    assert len(journal.records("SPX", KIND)) == 1
    assert load(journal, "SPX", DAY, NOW+4*M) is None
    meta, images = load(journal, "SPX", DAY, NOW+5*M)
    assert len(meta["digest"]) == 64 and meta["session"] == DAY
    assert meta["symbol"] == "SPREADEX:SPX" and meta["intervals"] == list(INTERVALS)
    assert meta["captured_at"] == NOW.astimezone(timezone.utc).isoformat()
    assert len(images) == 7 and images[0] != images[-1]
    for url in images:
        assert url.startswith(PREFIX)
        raw = base64.b64decode(url[len(PREFIX):], validate=True)
        assert b"private" not in raw and len(raw) <= MAX_JPEG_BYTES
        with Image.open(BytesIO(raw)) as im:
            assert im.size == (960,540) and im.format == "JPEG"
    assert not load(journal, "QQQ", DAY, NOW+5*M)
    assert not load(journal, "SPX", "2026-12-11", NOW+5*M)
    assert submit(journal, NOW, batch("QQQ"))["received"] == ["SPX","QQQ"]
    assert submit(journal, NOW, batch("SPY"))["received"] == ["SPX","SPY","QQQ"]
    assert cleanup(journal, NOW+34*M) == 0
    assert load(journal, "SPX", DAY, NOW+34*M) == (meta, images)
    assert not load(journal, "SPX", DAY, NOW+35*M)
    journal.insert("not-ours", "SPX", KIND, DAY, NOW, {"keep":True})
    journal.insert("abc_plan", "SPX", "gemini_scan", DAY, NOW, {"keep":True})
    assert cleanup(journal, NOW+35*M) == 3
    assert cleanup(journal, NOW+36*M) == 0
    assert not load(journal, "SPX", DAY, NOW+5*M)
    assert journal.records("SPX", "gemini_scan")[0]["payload"] == {"keep":True}
    rows = journal.records("SPX", KIND)
    assert any(r["payload"] == {"keep":True} for r in rows)
    assert PREFIX not in json.dumps(rows)


def test_sqlite_roundtrip(journal):
    exercise(journal)


def test_postgres_roundtrip(worker_journals):
    exercise(worker_journals[0])


@pytest.mark.parametrize("instant,eligible", [
    ("2026-12-14T13:44:59+00:00", False), ("2026-12-14T13:45:00+00:00", True),
    ("2026-12-14T13:59:59+00:00", True), ("2026-12-14T14:00:00+00:00", False),
    ("2026-07-13T12:45:00+00:00", True), ("2026-07-13T13:01:00+00:00", False),
    ("2026-11-27T13:55:00+00:00", True), ("2026-11-26T13:55:00+00:00", False),
    ("2026-12-13T13:55:00+00:00", False),
])
def test_exchange_clock(journal, instant, eligible):
    now = datetime.fromisoformat(instant)
    assert status(journal, now)["eligible"] is eligible
    assert submit(journal, now, batch(at=now))["ok"] is eligible


@pytest.mark.parametrize("bad", [
    {"symbol":"SPX"}, {"symbol":"AMEX:QQQ"}, {"session":"2026-12-11"}, {"action":"start"},
    {"extra":True}, {"frames":[]}, {"frames":None},
])
def test_invalid_batch(journal, bad):
    result = submit(journal, NOW, {**batch(), **bad})
    assert not result["ok"] and result["reason"]
    assert not journal.records("SPX", KIND)


@pytest.mark.parametrize("bad", [
    {"interval":"10"}, {"interval":5}, {"image":PREFIX+"?"}, {"image":jpeg((540,960))},
    {"image":jpeg(fmt="PNG")}, {"image":PREFIX + base64.b64encode(b"x"*(MAX_JPEG_BYTES+1)).decode()},
    {"captured_at":"2026-12-14T13:55:01Z"}, {"captured_at":"2026-12-14T13:44:59Z"},
    {"captured_at":"2026-12-14T13:30:00Z"}, {"captured_at":"2026-12-14T13:54:00"},
    {"captured_at":"2026-12-14T08:53:00-05:00"}, {"note":"private"},
])
def test_bad_frame_rejects_whole_batch(journal, bad):
    data = batch()
    data["frames"][0].update(bad)
    result = submit(journal, NOW, data)
    assert not result["ok"] and "private" not in result["reason"]
    assert not journal.records("SPX", KIND)


@pytest.mark.parametrize("fault", ["identical", "metadata", "unsorted"])
def test_reject_reused_or_out_of_order_frames(journal, fault):
    data = batch()
    frame = data["frames"][1]
    if fault == "unsorted":
        frame["captured_at"] = "2026-12-14T13:54:00Z"
    else:
        frame["image"] = data["frames"][0]["image"]
        if fault == "metadata":
            raw = base64.b64decode(frame["image"][len(PREFIX):])
            frame["image"] = PREFIX + base64.b64encode(raw.replace(b"private", b"changed")).decode()
            assert frame["image"] != data["frames"][0]["image"]
    assert not submit(journal, NOW, data)["ok"]
    assert status(journal, NOW)["received"] == []


def test_revalidate_and_clean_stale_data_on_restart(journal):
    assert submit(journal, NOW, batch())["ok"]
    row = journal.records("SPX", KIND)[0]
    row["payload"]["digest"] = "0"*64
    with journal.connection() as db:
        db.execute("UPDATE qd25_observation SET payload=? WHERE id=?", (json.dumps(row["payload"]), row["id"]))
    assert not load(journal, "SPX", DAY, NOW+5*M)
    tomorrow = NOW+timedelta(days=1)
    assert submit(journal, tomorrow, batch(at=tomorrow))["ok"]
    assert cleanup(journal, tomorrow) == 1
    assert load(journal, "SPX", "2026-12-15", tomorrow+5*M)


def test_do_not_leak_storage_errors():
    journal = Mock()
    journal.connection.side_effect = journal.insert.side_effect = RuntimeError("private")
    for result in (status(journal, NOW), status(journal, NOW+600*M), submit(journal, NOW, batch())):
        assert not result["ok"] and "private" not in result["reason"]
    assert load(journal, "SPX", DAY, NOW+5*M) is None
    assert cleanup(journal, NOW+35*M) == 0


@pytest.mark.parametrize("ticker", ["SPY","QQQ","SPX"])
def test_exact_etf_alias_but_spx_always_spreadex(journal,ticker):
    data = dict(batch(ticker),symbol="BATS:"+ticker)
    assert submit(journal,NOW,data)["ok"] == (ticker!="SPX")
    if ticker=="SPX":
        assert not load(journal,ticker,DAY,NOW+5*M)
    else:
        assert load(journal,ticker,DAY,NOW+5*M)[0]["symbol"] == "BATS:"+ticker
        assert not submit(journal,NOW,batch(ticker))["ok"]
