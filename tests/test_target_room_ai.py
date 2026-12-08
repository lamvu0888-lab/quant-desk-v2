"""Offline policy, queue, timing and execution tests; never use paid APIs."""
from copy import deepcopy
from datetime import timedelta
import json
from types import SimpleNamespace

import pytest

from gemini_advisor import AdvisorQueue, OpenAIAdvisor, ResponseError
from market_session import rth_bounds
from research_journal import Journal
from target_room_ai import (FLOOR, STRATEGIES, VERSION, assessment, fill_issue, observe,
                            required_room, setting, strategy, validated)
from test_openai_intelligence import response

NOW = rth_bounds('2026-11-20')[0] + timedelta(minutes=20)
REV = 'a' * 40


def plan():
    return dict(symbol='SPY', source='Webull', session=str(NOW.date()), regime='Normal',
                ema={'5m': {'direction': 1}}, movement={'market': 'TRENDING'},
                entry_bar=NOW.isoformat(), price_context_ready=True, setup='Breakout close')


def answer():
    return dict(regime='trend', confidence=80, reason='Completed trend with available room.',
                strategies={k: dict(action='evaluate', minimum_room_r=1.6, tp1_r=1.8,
                                    tp2_r=2.8, reason='Allow for current volatility and session time.')
                            for k in STRATEGIES})


def ready(journal, ident, at=NOW, output=None):
    with journal.connection() as db:
        db.execute("UPDATE qd_gemini_job SET state='ready',result=?,model='fixture',updated=? WHERE id=?",
                   (json.dumps(output or answer()), at.timestamp(), ident))


def permission(journal, at=NOW, revision=REV, ai=('SPY',), paper=('SPY',)):
    journal.insert(f'permission:{at.isoformat()}', 'DESK', 'watch_permissions', 'watchlist', at,
                   dict(ai=list(ai), paper=list(paper), monitor=['SPY']))
    journal.insert(f'health:{at.isoformat()}', 'DESK', 'paper_watchlist_health', 'watchlist', at,
                   dict(status='ready', authenticated=True, revision=revision, checked_at=at.isoformat(),
                        valid_until=(at+timedelta(minutes=5)).isoformat(),
                        grants=dict(ai=list(ai),paper=list(paper),monitor=['SPY'])))


@pytest.fixture
def journal(tmp_path):
    journal = Journal(tmp_path/'room', dsn='')
    AdvisorQueue(journal).start()
    return journal


@pytest.mark.parametrize('field,value', [('minimum_room_r',1.34), ('minimum_room_r',2.01),
                                        ('tp1_r',1.5), ('tp2_r',1.8), ('tp2_r',5.1),
                                        ('tp1_r',float('nan')), ('minimum_room_r',True)])
def test_reject_bounds_nonfinite_and_invalid_order(field,value):
    output=answer()
    output['strategies']['ema_pullback'][field]=value
    with pytest.raises(ResponseError):
        validated({}, output)


def test_snapshot_dedup_regime_changes_hour_and_cooldown(journal):
    p=plan()
    assert not observe(journal,'SPY',NOW,p,REV)
    first=observe(journal,'SPY',NOW,p,REV,enabled=True,market={'atr':1.2})
    assert first and not observe(journal,'SPY',NOW+timedelta(seconds=30),p,REV,enabled=True)
    ready(journal,first)
    review=assessment(journal,'SPY',NOW,p,REV)
    assert review['state']=='active' and required_room(dict(p,target_room_review=review))==1.6
    changed=dict(p,regime='Expanding')
    assert assessment(journal,'SPY',NOW,changed,REV)['state']=='stale'
    # A regime flip expires paid work immediately but a new request is debounced.
    assert not observe(journal,'SPY',NOW+timedelta(minutes=1),changed,REV,enabled=True)
    later=NOW+timedelta(minutes=6)
    changed['entry_bar']=later.isoformat()
    second=observe(journal,'SPY',later,changed,REV,enabled=True)
    assert second and second!=first
    ready(journal,second,later)
    assert assessment(journal,'SPY',later,changed,REV)['state']=='active'
    next_hour=NOW+timedelta(minutes=10)
    assert next_hour.astimezone(__import__('market_session').ET).hour==10
    assert assessment(journal,'SPY',next_hour,changed,REV)['state']=='stale'
    changed['entry_bar']=next_hour.isoformat()
    assert observe(journal,'SPY',next_hour,changed,REV,enabled=True)


def test_returning_regime_needs_new_evidence_not_old_answer(journal):
    p=plan()
    a=observe(journal,'SPY',NOW,p,REV,enabled=True)
    t=NOW+timedelta(minutes=6)
    changed=dict(p,regime='Expanding',entry_bar=t.isoformat())
    b=observe(journal,'SPY',t,changed,REV,enabled=True)
    ready(journal,b,t)
    t+=timedelta(seconds=15)
    assert not observe(journal,'SPY',t,dict(p,entry_bar=t.isoformat()),REV,enabled=True)
    assert assessment(journal,'SPY',t,p,REV)['state']=='stale'
    t+=timedelta(minutes=5)
    c=observe(journal,'SPY',t,dict(p,entry_bar=t.isoformat()),REV,enabled=True)
    assert c and c not in (a,b)


@pytest.mark.parametrize('override', [dict(price_context_ready=False),dict(demo=True),dict(source='Sandbox'),
                                     dict(entry_bar=(NOW-timedelta(minutes=3)).isoformat())])
def test_only_fresh_real_paper_evidence_is_queued(journal,override):
    assert not observe(journal,'SPY',NOW,dict(plan(),**override),REV,enabled=True)


def test_low_confidence_future_response_and_revision_fall_back(journal):
    p=plan(); ident=observe(journal,'SPY',NOW,p,REV,enabled=True)
    ready(journal,ident,output=dict(answer(),confidence=59))
    review=assessment(journal,'SPY',NOW,p,REV)
    assert review['state']=='uncertain' and required_room(dict(p,target_room_review=review))==FLOOR
    ready(journal,ident,NOW+timedelta(seconds=2))
    assert assessment(journal,'SPY',NOW,p,REV)['state']=='stale'
    assert assessment(journal,'SPY',NOW+timedelta(seconds=3),p,'b'*40)['state']=='stale'


def test_queue_claim_requires_paper_ai_and_exact_revision_and_uses_existing_budget(journal):
    ident=observe(journal,'SPY',NOW,plan(),REV,enabled=True)
    calls=[]
    def post(url,**kw):
        calls.append(kw['json'])
        assert kw['json']['text']['format']['name']=='target_room'
        return response({'status':'completed','usage':{'input_tokens':75,'output_tokens':150},
                         'output':[{'content':[{'type':'output_text','text':json.dumps(answer())}]}]})
    client=OpenAIAdvisor(journal,'fixture',{}.get,post=post,
                         lookup=lambda *a,**k:response({'id':'gpt-6.2-sol','object':'model'}))
    queue=AdvisorQueue(journal)
    permission(journal,paper=())
    assert not queue.process_one(client,lambda:NOW,allowed_symbols=('SPY',),target_room_enabled=True)
    permission(journal,NOW+timedelta(seconds=1))
    assert queue.process_one(client,lambda:NOW+timedelta(seconds=1),plan_symbols=(),allowed_symbols=('SPY',),target_room_enabled=True)
    assert len(calls)==1
    assert assessment(journal,'SPY',NOW+timedelta(seconds=1),plan(),REV)['state']=='active'
    assert not queue.process_one(client,lambda:NOW+timedelta(seconds=1),allowed_symbols=('SPY',),target_room_enabled=True)
    t=NOW+timedelta(minutes=6)
    p=dict(plan(),regime='Expanding',entry_bar=t.isoformat())
    ident=observe(journal,'SPY',t,p,REV,enabled=True)
    permission(journal,t,revision='b'*40)
    assert queue.process_one(client,lambda:t,allowed_symbols=('SPY',),target_room_enabled=True)
    assert len(calls)==1
    with journal.connection() as db:
        assert db.execute('SELECT state FROM qd_gemini_job WHERE id=?',(ident,)).fetchone()[0]=='expired'


def test_fill_rechecks_policy_provenance_and_expiry(journal):
    p=plan(); ident=observe(journal,'SPY',NOW,p,REV,enabled=True);ready(journal,ident)
    permission(journal)
    p['target_room_review']=assessment(journal,'SPY',NOW,p,REV)
    assert fill_issue(journal,p,NOW) is None
    assert fill_issue(None,p,NOW)
    assert 'validity elapsed' in fill_issue(journal,p,NOW+timedelta(minutes=10))
    permission(journal,NOW+timedelta(seconds=1),ai=())
    assert 'permission changed' in fill_issue(journal,p,NOW+timedelta(seconds=1))


def test_range_policy_changes_targets_without_moving_stop_or_weakening_data():
    from decision_engine import make_trade_plan
    from test_range_reversal import range_inputs
    args=range_inputs()
    baseline=make_trade_plan(**args)
    review=dict(version=VERSION,state='active',answer=answer())
    modified=make_trade_plan(**args,target_room_review=review)
    assert baseline['status']=='ENTER LONG'
    assert modified['stop']==baseline['stop'] and modified['score']<=baseline['score']
    assert modified['tp1']<=baseline['tp1'] and modified['tp2']<baseline['tp2']
    waiting=deepcopy(review);waiting['answer']['strategies']['range_reversal']['action']='wait'
    assert make_trade_plan(**args,target_room_review=waiting)['status']=='AVOID'
    assert make_trade_plan(**dict(args,quality_reasons=['Missing verified candles']),target_room_review=review)['status'] not in ('ENTER LONG','ENTER SHORT')


def test_strategy_mapping_and_unknown_do_not_borrow_other_policy():
    review=dict(version=VERSION,state='active',answer=answer())
    assert strategy('EMA 9/21 pullback')=='ema_pullback'
    assert strategy('Failed breakout and liquidity trap',kli=True)=='kli_trap'
    assert setting(review,'unrecognized') is None
    assert setting(dict(review,state='stale'),'Breakout close') is None


def test_late_chatgpt_response_expires_and_disable_flag_prevents_calls(journal,monkeypatch):
    ident=observe(journal,'SPY',NOW,plan(),REV,enabled=True)
    permission(journal)
    client=OpenAIAdvisor(journal,'fixture',{}.get)
    invoked=[]
    monkeypatch.setattr(client,'run_job',lambda *args:invoked.append(args) or answer())
    queue=AdvisorQueue(journal)
    assert not queue.process_one(client,lambda:NOW,allowed_symbols=('SPY',))
    assert not invoked
    times=iter([NOW+timedelta(minutes=9,seconds=59),NOW+timedelta(minutes=10,seconds=1)])
    assert queue.process_one(client,lambda:next(times),allowed_symbols=('SPY',),target_room_enabled=True)
    with journal.connection() as db:
        assert db.execute('SELECT state FROM qd_gemini_job WHERE id=?',(ident,)).fetchone()[0]=='expired'
    assert assessment(journal,'SPY',NOW+timedelta(minutes=10,seconds=2),plan(),REV)['state']=='stale'


@pytest.mark.parametrize('side',[-1,1])
def test_trend_target_geometry_stays_inside_verified_levels(side):
    from decision_engine import make_trade_plan
    from test_v25 import synthetic_inputs
    args=synthetic_inputs(side)
    baseline=make_trade_plan(**args)
    entry,risk=baseline['entry'],baseline['stop_risk']
    level=SimpleNamespace(price=entry+side*2.6*risk, label='Verified obstacle', kind='resistance')
    review=dict(version=VERSION,state='active',answer=answer())
    active=make_trade_plan(**dict(args,levels=[*args["levels"],level]),target_room_review=review)
    assert active['stop']==baseline['stop']
    assert side*(active['tp2']-level.price)<=0
    assert active['rr']>=required_room(active) and active['tp1']!=active['tp2']
    close=SimpleNamespace(price=entry+side*1.2*risk,label='Too close',kind='resistance')
    blocked=make_trade_plan(**dict(args,levels=[*args["levels"],close]),target_room_review=review)
    assert blocked['status']=='AVOID'
    assert blocked['blocks']


def test_kli_keeps_two_zone_and_contract_requirements(monkeypatch):
    from kli_engine import evaluate
    from test_kli_engine import inputs, ZONE, TARGETS
    monkeypatch.setenv('QD_FOOTPRINT_ENABLED','true')
    monkeypatch.setattr('decision_flow.finalize_contract',lambda ctx,p,read,**kw:p)
    ctx,read,base,one=inputs()
    baseline=evaluate(ctx,read,base,[ZONE,*TARGETS],minute_flow=one)
    review=dict(version=VERSION,state='active',answer=answer())
    active=evaluate(ctx,read,dict(base,target_room_review=review),[ZONE,*TARGETS],minute_flow=one)
    assert active['stop']==baseline['stop']
    assert active['tp1']<baseline['tp1'] and active['tp2']<=baseline['tp2']
    assert active['status']=='GET READY'  # no executable exact contract
    assert evaluate(ctx,read,dict(base,target_room_review=review),[ZONE,TARGETS[0]],minute_flow=one)['status']=='AVOID'
    review['answer']['strategies']['kli_reversal']['action']='wait'
    assert evaluate(ctx,read,dict(base,target_room_review=review),[ZONE,*TARGETS],minute_flow=one)['status']=='AVOID'


def test_public_panel_does_not_label_expired_permission_or_hour_active(journal):
    from target_room_ai import public_review
    ident=observe(journal,'SPY',NOW,plan(),REV,enabled=True);ready(journal,ident)
    review=assessment(journal,'SPY',NOW,plan(),REV)
    grant=dict(verified=True,grants=['paper','ai'],revision=REV)
    assert public_review(review,NOW,grant)['state']=='active'
    assert public_review(review,NOW+timedelta(minutes=10),grant)['state']=='stale'
    assert public_review(review,NOW,dict(grant,verified=False))['state']=='stale'
    assert public_review(review,NOW,dict(grant,grants=['paper']))['state']=='stale'
    assert public_review(dict(review,answer={'bad':'payload'}),NOW,grant)['state']=='unverified'


def test_early_and_actual_fill_retain_the_higher_requirement(monkeypatch):
    from paper_engine import attempt_entry
    from early_flow import confirmation
    from test_v25 import synthetic_inputs
    from decision_engine import make_trade_plan
    p=make_trade_plan(**synthetic_inputs())
    review=dict(version=VERSION,state='active',answer=answer())
    review['answer']['strategies'][strategy(p['setup'])]['minimum_room_r']=1.8
    p['target_room_review']=review
    assert p['rr']<required_room(p)
    # A live candidate never gains a lower gate simply because it uses Early timing.
    assert confirmation(p,synthetic_inputs()['now'],__import__('tradytics_feed').Feed(),[],None,[])['status']!='EARLY PAPER CANDIDATE'
    p.update(symbol='SPY',source='Webull',quote_at=NOW.isoformat())
    trade=dict(plan=p,symbol='SPY',session=str(NOW.date()),origin=NOW.isoformat(),state='PENDING')
    monkeypatch.setattr('target_room_ai.fill_issue',lambda *a:None)
    ctx=SimpleNamespace(now=NOW,ticker='SPY',price_provider='Webull',chart_quote=dict(price=p['entry'],at=NOW))
    attempt_entry(trade,ctx,None,False)
    assert trade['state']=='SKIPPED' and 'reward/risk fell below' in trade['reason']


# Run with QUANT_DESK_TEST_PG_DSN pointed to a disposable local database.
from test_openai_postgres import worker_journals


def test_postgres_two_workers_deduplicate_and_read_same_frozen_policy(worker_journals):
    from concurrent.futures import ThreadPoolExecutor
    workers=worker_journals[:2]
    for journal in workers:
        AdvisorQueue(journal).start()
    def enqueue(journal):
        return observe(journal,'SPY',NOW,plan(),REV,enabled=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(enqueue,workers))
    assert sum(bool(value) for value in results)==1
    ident=next(value for value in results if value)
    queue=AdvisorQueue(workers[0])
    with workers[0].connection() as db:
        assert queue.run(db,"SELECT COUNT(*) FROM qd_gemini_job WHERE kind='target_room'").fetchone()[0]==1
        queue.run(db,"UPDATE qd_gemini_job SET state='ready',result=?,updated=? WHERE id=?",
                  json.dumps(answer()),NOW.timestamp(),ident)
    assert assessment(workers[1],'SPY',NOW,plan(),REV)['state']=='active'
