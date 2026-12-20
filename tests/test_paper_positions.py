from datetime import datetime, timedelta, timezone

from paper_engine import ATM_BOOKS, QUOTE_AGE
from paper_pnl import panels
from paper_positions import open_positions

NOW = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)
CODE = "QQQ261221P00650500"


def position(**change):
    row = dict(symbol="QQQ", contract=CODE, strike=650.5, expiry="2026-12-21",
               plan=dict(setup="Break & retest", tp1=647, tp2=645, stop=653,
                         contract_recommendation=dict(selected=dict(contract=CODE, target_premium=4.6))),
               state="OPEN", entry_ask=3.99, qty=2, remaining=1, opened=NOW,
               mark_at=NOW, mark_bid=4.1, fills=[])
    row.update(change)
    return row


def test_all_books_newest_first_even_when_comparison_filters_them_out():
    earlier = position(track=ATM_BOOKS[0], opened=NOW-timedelta(minutes=2), entry_ask=2.35)
    rows = [earlier, position()]
    panels(rows, NOW, ticker="SPY")
    html = open_positions(rows, NOW)
    assert html.count('scope="row"') == 2
    assert html.index("$3.99") < html.index("$2.35")
    assert html.count("$645.00") == 1
    for term in ("QQQ $650.50", "PUT", "Dec 21, 2026", "Break &amp; retest",
                 "1/2", "$647.00", "$653.00", "$4.60", "+$9.70", "10:00:00 ET"):
        assert term in html


def test_stale_marks_and_mismatched_recommendations():
    row = position(mark_at=NOW-timedelta(seconds=QUOTE_AGE+1), exit_qty=1)
    row["plan"]["contract_recommendation"]["selected"]["contract"] = "different"
    html = open_positions([row], NOW)
    assert "Awaiting bid" in html and "Exit pending" in html
    assert "$4.60" not in html and "$9.70" not in html
    assert "Check contract" in open_positions([position(strike=651)], NOW)


def test_refresh_separates_pending_and_removes_closed():
    rows = [position(state=s) for s in ("PENDING", "UNRESOLVED", "OPEN")]
    assert open_positions(rows, NOW).count('scope="row"') == 1
    rows[-1]["state"] = "CLOSED"
    html = open_positions(rows, NOW)
    assert "No open option trades" in html and "Pending fill" in html and "Unresolved" in html
    assert "$3.99" not in html


def test_swing_only_when_supplied_and_open():
    option = dict(state="OPEN", instrument="option", symbol="SPX", option_code="SPXW261221C06750000",
                  option_opened=NOW, option_entry=6.25, target=6770, mode="Swing", variant="Baseline")
    html = open_positions([], NOW, [option, dict(option, option_exit=7)])
    assert html.count('scope="row"') == 1
    assert "SPXW $6,750.00" in html and "CALL" in html and "$6.25" in html


def test_new_fills_only_once_per_entry():
    from paper_positions import new_fills, open_rows
    seen = set()
    initial = position(id="first")
    old = position(id="prior", opened=NOW-timedelta(seconds=30))
    other = position(id="next", track="second")
    pending = position(state="PENDING")
    assert not new_fills(open_rows([initial], None)[0], seen, None)
    rows = open_rows([initial, other, old, pending])[0]
    assert new_fills(rows, seen, NOW) == [CODE + " @ $3.99"]
    other.update(remaining=1, exit_qty=1)
    assert not new_fills(rows, seen, NOW)
    html = open_positions([initial, other], NOW)
    assert html.count('<th scope="row"') == 2 and "<br" not in html and "white-space:nowrap" in html
