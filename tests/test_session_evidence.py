from tests_futures_lab import OPEN,CLOSE,signal,series,book
from futures_lab.worker import blank,save,advance,STRATEGIES,KIND
from futures_lab.evidence import movement,missed
from research_journal import Journal
from datetime import timedelta
from streamlit.testing.v1 import AppTest

def test_idempotent_book_and_review(tmp_path):
    path=tmp_path/"test.db"
    j=Journal(path,dsn="")
    day="2026-12-18"
    s=blank(day)
    s["contract"]="MESZ6"
    n=STRATEGIES[0]
    s["pending"][n]=signal(OPEN)
    now=OPEN+timedelta(seconds=66)
    q=dict(book(now),observed=now.isoformat(),bid_size=1,ask_size=2)
    s["quote"]=q
    advance("MES",s,[],q,now,OPEN,CLOSE)
    assert not s["positions"] and missed(s)[0]["MAE points"] is None
    s["bars"]=series(55)
    assert missed(s)[0]["MAE points"]>=0
    for _ in range(2):save(j,"MES",day,now,s)
    assert len(j.records("MES","futures_book_v1"))==1
    assert j.records("MES",KIND)[0]["payload"]["quote_count"]==1
    a=AppTest.from_string(f"""
from futures_lab.evidence import review
from research_journal import Journal
review(Journal({str(path)!r},dsn=""))
""",default_timeout=20).run()
    a.radio(key="study_root").set_value("MES").run()
    for option in a.selectbox(key="learning_evidence").options:
        a.selectbox(key="learning_evidence").set_value(option).run()
        assert not a.exception

def test_gap_and_direction():
    b=series(22)
    assert movement(b)["Stage"]!="Insufficient continuous evidence"
    assert "Insufficient" in movement(b[:5]+b[6:])["Stage"]
