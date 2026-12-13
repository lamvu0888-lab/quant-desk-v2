from focus_universe import FOCUS_SYMBOLS, TOP_COMPANIES
from research_journal import Journal
from swing_market_data import SwingMarketData
from tests.test_swing_leaps import DAY, CLOSE, ENTRY, Feed, row
from tradytics_feed import Snapshot
import swing_leaps as q


def test_missing_screen_data_is_distinct_from_failed_setup():
    for mode,changes in [("Swing",dict(relative_volume=None)),
                         ("Swing",dict(relative_strength=None)),
                         ("Swing",dict(average_dollar_volume_usd=None)),
                         ("LEAPS",dict(return_6m_pct=None))]:
        blocks = {}
        assert q.candidate(dict(row("META"),**changes),mode,DAY,blocks=blocks) is None
        assert blocks["META"].startswith("Missing")
    assert not q.candidate(dict(row("META"),relative_volume=.1),"Swing",DAY,blocks=blocks)
    assert not blocks["META"].startswith("Missing")


def test_production_shortlist_includes_only_focus_and_records_coverage(monkeypatch):
    feed = Feed()
    source = SwingMarketData(feed, None, None)
    old_get = feed.get
    def screen(name, **kw):
        if name != "screener":
            return old_get(name, **kw)
        if kw.get("symbol"):
            return Snapshot([row("TSLA")] if kw["symbol"]=="TSLA" else [], {}, CLOSE)
        stocks = [row("NVDA"), row("AMD"), row("SPX"), dict(row("QQQ"),kind="etf"),
                  dict(row("SPY"), kind="etf", relative_strength=33), dict(row("LLY"),relative_volume=.2)]
        return Snapshot(stocks,{},CLOSE)
    monkeypatch.setattr(feed, "get", screen)
    monkeypatch.setattr(q,"weekly_trend",lambda _,symbol,day: None if symbol=="NVDA" else True)
    monkeypatch.setattr(q,"option_research",lambda *args:{})
    saved = q.scan(source, CLOSE, DAY)
    assert len(set(FOCUS_SYMBOLS)) == 13 and len(TOP_COMPANIES)==10
    assert set(saved["observed_symbols"]) == {"NVDA","QQQ","SPY","TSLA","LLY"}
    assert {(p["mode"],p["symbol"]) for p in saved["candidates"]} == {
        ("Swing","NVDA"), ("Swing","TSLA"), ("Swing","QQQ"), ("LEAPS","TSLA"), ("LEAPS","LLY")}
    assert "weekly" in saved["scan_blocks"]["LEAPS"]["NVDA"].lower()
    assert "index" in saved["scan_blocks"]["Swing"]["SPX"].lower()
    assert "volume" in saved["scan_blocks"]["Swing"]["LLY"].lower()
    assert "strength" in saved["scan_blocks"]["Swing"]["SPY"].lower()
    assert "missing" in saved["scan_blocks"]["Swing"]["AAPL"].lower()
    for mode in ("Swing", "LEAPS"):
        assert set(saved["scan_blocks"][mode]) | {p["symbol"] for p in saved["candidates"] if p["mode"]==mode} == set(FOCUS_SYMBOLS)


def test_old_shortlist_remains_frozen_while_new_entries_respect_subset(tmp_path,monkeypatch):
    source=SwingMarketData(Feed(),None,None)
    journal=Journal(path=tmp_path/"paper.sqlite",dsn="")
    batch=dict(session=str(DAY), created=CLOSE.isoformat(),
               candidates=[q.candidate(row(sym),"Swing",DAY) for sym in ("NVDA","AMD")])
    journal.insert("previous","DESK",q.SCAN,str(DAY),CLOSE,batch)
    worker=q.Worker(journal,source,lambda k,d="":d,now_fn=lambda:ENTRY)
    looked=[]
    monkeypatch.setattr(worker, "get_bars", lambda sym,*a: looked.append(sym) or [])
    worker.poll()
    assert looked==["NVDA"]
    assert q.latest_scan(journal,DAY)==batch
