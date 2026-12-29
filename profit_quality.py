"""Display-only realized evidence. No worker, provider or trading imports."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
import json
from statistics import median
from zoneinfo import ZoneInfo
from quality_insights import option_timing, option_exit, package

ET = ZoneInfo("America/New_York")
UTC = timezone.utc
FUTURES = {"MES": 5, "MNQ": 2}
BOOKS = ("Baseline", "Enhanced")
OPTIONS = ("SPX","SPY","QQQ")


def stamp(value):
    t = datetime.fromisoformat(value)
    if t.utcoffset() is None:
        raise ValueError("unverified time")
    return t.astimezone(UTC)


def cents(n):
    v = Decimal(str(n))*100
    if not v.is_finite() or v != v.to_integral_value():
        raise ValueError("invalid money")
    return int(v)


def future_rows(root, day, data):
    if (root not in FUTURES or data.get('mode') != 'PAPER_ONLY' or data.get('real_trading') is not False
            or data.get('session') != day or data.get('version') not in ('futures-paper.1-globex.1','futures-paper.1')):
        raise ValueError("unknown session")
    seen = set()
    for book, source in zip(BOOKS,(data,data.get('parity') or {})):
        for name,trades in source.get("trades",{}).items():
            for t in trades:
                bar,filled,out = map(stamp,(t['time'],t['filled_at'],t['exit_at']))
                k=(book,name,t['signal_id'],filled)
                if not t['signal_id'] or k in seen or not bar<=filled<=out:
                    raise ValueError("duplicate or timing")
                seen.add(k)
                gross=(cents(t['exit'])-cents(t['fill']))*t['side']*FUTURES[root]
                net=cents(t['pnl'])
                if (t['side'] not in (-1,1) or t['qty']!=1 or t.get('fill_source')!='Schwab'
                    or not t['contract'].lstrip('/').startswith(root) or
                    t['contract'].lstrip('/') != data['contract'].lstrip('/') or gross-net!=250):
                    raise ValueError("cost or contract mismatch")
                result=row(day,root,book,name,filled,out,net,t.get('regime'),t.get('exit_reason'),
                           gross,bar,t.get('seen_at'))
                result['signal_to_decision_ms']=t.get('signal_to_decision_ms')
                yield result


def row(day,root,book,name,opened,closed,net,regime,reason,gross=None,bar=None,seen=None):
    at=opened.astimezone(ET)
    r=dict(day=day,root=root,book=book,strategy=name,opened=opened,closed=closed,net=net,
           gross=gross,bar=bar,regime=regime or 'Unrecorded',exit=reason or 'Unrecorded',
           hour=at.strftime('%H:00'),half=at.strftime('%H:')+('30' if at.minute>=30 else '00'))
    if seen:
        when=stamp(seen)
        if when<=opened:
            r.update(seen=when,delay=(opened-when).total_seconds())
    return r


def options_rows(items):
    for t in items:
        if t['state']!='CLOSED' or t['symbol'] not in OPTIONS:
            continue
        fills=t['fills']
        if not fills or sum(f['qty'] for f in fills)!=t['qty']:
            raise ValueError("incomplete exits")
        start=stamp(t['opened'])
        times=[stamp(f['at']) for f in fills]
        if min(times)<start:
            raise ValueError("exit before entry")
        x=row(t['session'],t['symbol'],'Options',t.get('track') or 'Unrecorded',start,max(times),
              sum(cents(f['pnl']) for f in fills),(t.get('plan') or {}).get('regime'),t.get('exit_reason'))
        x['entry_latency_ms']=t.get('entry_latency_ms')
        x.update(option_exit(t))
        yield x


def groups(rows,key):
    out=defaultdict(list)
    for r in rows:
        out[r[key]].append(r)
    return out


def summarize(rows):
    amounts=[r['net'] for r in rows]
    plus=[n for n in amounts if n>0]
    minus=[n for n in amounts if n<0]
    n=len(amounts)
    equity=peak=dd=0
    curve=[]
    # Simultaneous closes settle together, independent of SQL order.
    for ts, bucket in sorted(groups(rows,'closed').items()):
        equity+=sum(r['net'] for r in bucket)
        peak=max(peak,equity)
        dd=max(dd,peak-equity)
        curve.append((ts,equity,peak-equity))
    days=[sum(r['net'] for r in v) for v in groups(rows,'day').values()]
    return dict(n=n,days=len(days),total=equity if n else None,
                pf=sum(plus)/-sum(minus) if minus else None,
                ev=equity/n if n else None,dd=dd if n else None,
                win=len(plus)/n if n else None,avgwin=sum(plus)/len(plus) if plus else None,
                avgloss=sum(minus)/len(minus) if minus else None,curve=curve,
                exbest=equity-max(days) if len(days)>1 else None)


def overlap(rows):
    # Retrospective sensitivity only. Never infer a fill for a rejected signal.
    if not rows or any('seen' not in r or r['bar'] is None for r in rows):
        return None
    first={}
    for r in sorted(rows,key=lambda x:(x['seen'],x['strategy'],x['opened'])):
        first.setdefault((r['day'],r['root'],r['book'],r['bar']),r)
    return summarize(list(first.values()))


def dollars(v):
    return '—' if v is None else f'${v/100:,.2f}'


def ratio(v):
    return '—' if v is None else f'{v:.2f}'


def read(connect,root,*,detailed=False):
    if root not in (*OPTIONS,*FUTURES):
        raise ValueError('symbol')
    rows=[]
    samples=[]
    skipped=Counter()
    timing=[]
    context_count=0
    with closing(connect()) as db:
        local=db.__class__.__module__=='sqlite3'
        ph='?' if local else '%s'
        if local:
            db.execute('PRAGMA query_only=ON')
        else:
            db.execute('SET TRANSACTION READ ONLY')
            db.execute("SET LOCAL statement_timeout='2500ms'")
            db.execute("SET LOCAL lock_timeout='200ms'")
        if root in FUTURES:
            sql=("SELECT scope,payload FROM qd25_observation WHERE symbol="+ph+
                 " AND kind='futures_lab_session_v1' ORDER BY scope DESC LIMIT 20")
            days=set()
            for day,body in db.execute(sql,(root,)):
                if day in days:
                    raise ValueError("duplicate date")
                days.add(day)
                snapshot=json.loads(body)
                rows.extend(future_rows(root,day,snapshot))
                samples.extend(patterns(day,snapshot.get('bars',[])))
                if detailed:
                    context_count+=sum(isinstance(d,dict) and isinstance(d.get('cash_context_audit'),dict)
                                       for d in (snapshot.get('parity') or {}).get('decisions',[]))
        else:
            sql="SELECT body FROM qd_paper_trade WHERE state IN ('CLOSED','SKIPPED') ORDER BY session DESC,id LIMIT 2501"
            items=[json.loads(x[0]) for x in db.execute(sql)]
            if len(items)>2500:
                raise ValueError('coverage exceeded')
            items=[t for t in items if t.get('symbol')==root and t.get('replay') is not True
                   and t.get('demo') is not True and (t.get('plan') or {}).get('demo') is not True]
            skipped.update(t.get('reason') or 'Unrecorded' for t in items if t['state']=='SKIPPED')
            rows.extend(options_rows(items))
            if detailed:
                timing=[option_timing(t) for t in items]
    return (rows,dict(skipped),samples,timing,context_count) if detailed else (rows,dict(skipped),samples)


STYLE="""<style>
.ql{font:14px system-ui;color:#e8f0fc;background:#06101c;padding:12px;border-radius:10px;font-variant-numeric:tabular-nums}
.ql *{box-sizing:border-box}.ql h3,.ql h4{font:600 15px system-ui;color:#e5f1ff;margin:5px 0 10px}
.ql h4{margin-top:17px}.ql small,.ql p{color:#a7bfd8;font-size:12px;line-height:1.55;margin:5px 0}
.ql .strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(114px,1fr));gap:6px}
.ql .strip div,.ql .box{padding:9px;background:#0c1929;border:1px solid #203955;border-radius:7px}
.ql .strip b{display:block;font-size:18px}.ql .win{color:#65e3ac}.ql .loss{color:#ff8793}
.ql .box{margin:8px 0}.ql svg{width:100%;height:120px;display:block}
.ql .roll{overflow:auto;max-height:325px}.ql table{white-space:nowrap;border-collapse:collapse;width:100%;font-size:12px}
.ql th,.ql td{text-align:right;padding:6px 8px;border:1px solid #20354b}
.ql th:first-child,.ql td:first-child{text-align:left;position:sticky;left:0;background:#102033}
.ql th{background:#112943;color:#b9cee6}.ql summary{cursor:pointer;font-weight:600;color:#8acaff;padding:9px 0}
.ql .warn{color:#f4cd76}.ql .pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}
@media(max-width:730px){.ql .pair{grid-template-columns:100%}.ql{padding:7px}.ql .strip b{font-size:16px}}
</style>"""


def net_cell(v):
    tone='win' if v and v>0 else 'loss' if v and v<0 else ''
    return f'<span class="{tone}">{dollars(v)}</span>'


def table(head,lines):
    return ('<div class="roll"><table><thead><tr>'+''.join('<th>'+escape(k)+'</th>' for k in head)
            +'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+s+'</td>' for s in line)+'</tr>' for line in lines)
            +'</tbody></table></div>')


def breakdown(rows,key,label,ordered=False):
    pairs=[(k,summarize(v)) for k,v in groups(rows,key).items()]
    pairs.sort(key=lambda p:p[0] if ordered else -p[1]['total'])
    return table([label,'N','Net','PF','Avg','Win','Max DD'],
                 [[escape(str(k)),str(s['n']),net_cell(s['total']),ratio(s['pf']),net_cell(s['ev']),
                   f"{s['win']:.0%}",dollars(s['dd'])] for k,s in pairs])


def matrix(rows,y,x,title):
    cols=sorted(groups(rows,x))
    cells=[]
    for k,v in sorted(groups(rows,y).items()):
        cell=[escape(str(k))]
        by=groups(v,x)
        for c in cols:
            if c not in by:
                cell.append('—')
                continue
            amount=sum(t['net'] for t in by[c])
            color='#103e35' if amount>0 else '#492335' if amount<0 else '#15263a'
            cell.append(f'<div style="background:{color};padding:5px">{net_cell(amount)} · {len(by[c])}</div>')
        cells.append(cell)
    return table([title]+list(map(str,cols)),cells)


def path_chart(curve):
    out=''
    for idx,color in ((1,'#60bcff'),(2,'#fc8291')):
        ys=[0]+[r[idx]*(1 if idx==1 else -1) for r in curve]
        low,high=min(ys),max(ys)
        def y(v):
            return 109-(v-low)*100/max(high-low,1)
        d='M0 '+str(y(0))+''.join(f' H{800*i/(len(ys)-1):.2f} V{y(v):.2f}' for i,v in enumerate(ys[1:],1))
        name='Realized equity' if idx==1 else 'Drawdown'
        out+=(f'<div class="box"><small>{name} · {dollars(low)} to {dollars(high)}</small>'
              f'<svg viewBox="0 0 800 120" preserveAspectRatio="none" role="img" aria-label="{name}">'
              f'<path d="M0 {y(0)} H800" stroke="#647f9e"/><path d="{d}" fill="none" stroke="{color}" '
              'stroke-width="1.6" vector-effect="non-scaling-stroke"/></svg></div>')
    return '<div class="pair">'+out+'</div>'


def render(rows,skips=None):
    if not rows:
        return STYLE+'<div class="ql">No comparable closed fills. Metrics unavailable.</div>'
    s=summarize(rows)
    parts=[STYLE,'<section class="ql"><h3>Closed fills · after modeled costs</h3><div class="strip">']
    for name,val in [('Net',net_cell(s['total'])),('Profit factor',ratio(s['pf'])),('Expectancy',net_cell(s['ev'])),
                     ('Max drawdown',dollars(s['dd'])),('Avg win',net_cell(s['avgwin'])),('Avg loss',net_cell(s['avgloss'])),
                     ('Win rate',f"{s['win']:.1%}"),('Closes / days',f"{s['n']} / {s['days']}")]:
        parts.append(f'<div><small>{name}</small><b>{val}</b></div>')
    parts.append('</div><p>Overlapping strategy simulations · fixed ET entry bins · partial exits grouped at final close. '
                 'Drawdown uses realized proceeds only. PF needs at least one loss.</p>')
    parts.append(path_chart(s['curve']))
    parts.append('<small>Sequence of closing timestamps · simultaneous exits grouped · excluding best session '
                 +net_cell(s['exbest'])+'</small>')
    reduced=overlap(rows)
    if reduced:
        parts.append('<div class="box">First seen per signal timestamp · retrospective sensitivity only'
                     f'<p>{reduced["n"]} timestamps · PF {ratio(reduced["pf"])} · net {net_cell(reduced["total"])} · '
                     'ties by strategy name. Closed fills only. This cannot establish executable Fusion outcomes or independence.</p></div>')
    if all(t['gross'] is not None for t in rows):
        gross=sum(t['gross'] for t in rows)
        parts.append(f'<p>Gross at recorded prices {dollars(gross)} · modeled fees {dollars(gross-s["total"])}. Spread embedded in fills.</p>')
    for field,label in [('delay','Seen to fill · seconds'),('entry_latency_ms','Recorded entry latency · ms'),
                        ('mfe_per_contract','MFE / contract'),('mae_per_contract','MAE / contract')]:
        a=[r[field] for r in rows if type(r.get(field)) in (int,float)]
        if a:
            parts.append(f'<p>{label} · median {median(a):,.2f} · n={len(a)}</p>')
    parts.append('<p class="warn">1.30 is a research benchmark. No automatic promotion. Fusion shadow P/L unavailable without independent fills.</p>')
    parts.append('<h4>Strategy leaderboard</h4>'+breakdown(rows,'strategy','Strategy'))
    if any(t['regime']!='Unrecorded' for t in rows):
        parts.append('<h4>Strategy × recorded regime · net / count</h4>'+matrix(rows,'strategy','regime','Strategy'))
    else:
        parts.append('<p>Regime unavailable for this book.</p>')
    for key,label in [('hour','Hour'),('half','30 minutes')]:
        parts.append(f'<details><summary>{label} · net / count by session</summary>'+matrix(rows,key,'day','ET')+'</details>')
    parts.append('<h4>Session profit factors</h4>'+breakdown(rows,'day','Session',True))
    parts.append('<h4>Recorded exit attribution</h4>'+breakdown(rows,'exit','Exit'))
    if skips:
        parts.append('<h4>Skipped reservations · selected ticker, full loaded history</h4>'+table(['Reason','Count'],
                     [[escape(str(k)),str(v)] for k,v in sorted(skips.items(),key=lambda p:-p[1])]))
    return ''.join(parts)+'</section>'


def panel(connect):
    import streamlit as st
    st.subheader('Profit quality')
    st.caption('Saved worker paper only · latest 20 futures snapshots per root or up to 2,500 recent options records. No backtest or live orders.')
    if not connect:
        st.info('Preview has no verified outcomes.')
        return
    root=st.selectbox('Instrument',('MES','MNQ',*OPTIONS),key='quality_symbol')
    @st.cache_data(ttl=300,max_entries=10,show_spinner=False)
    def snapshot(symbol,_connect,identity):
        return read(_connect,symbol,detailed=True)
    if '_quality_identity' not in st.session_state:
        from secrets import token_hex
        st.session_state['_quality_identity']=token_hex(12)
    try:
        rows,skips,samples,timing,context_count=snapshot(root,connect,st.session_state['_quality_identity'])
    except Exception:
        st.warning('Archive unavailable, incomplete or inconsistent. Metrics withheld.')
        return
    if not rows and not timing:
        st.info('No verified closed trades or terminal candidates for this selection.')
        return
    dates=sorted({r['day'] for r in rows}|{t['day'] for t in timing if t.get('day')},reverse=True)
    selected=st.selectbox('Session',['All loaded sessions',*dates],key='quality_date')
    if selected!='All loaded sessions':
        rows=[r for r in rows if r['day']==selected]
        timing=[t for t in timing if t['day']==selected]
    skips=dict(Counter(t['reason'] for t in timing if t['state']=='SKIPPED')) if root in OPTIONS else skips
    if root in FUTURES and rows:
        books=groups(rows,'book')
        common=set.intersection(*(set(groups(books[k],'day')) for k in BOOKS))
        matched=[r for r in rows if r['day'] in common]
        if matched:
            st.caption('Shared trade dates only · coverage within a date may differ.')
            st.html(STYLE+'<div class="ql">'+breakdown(matched,'book','Book')+'</div>')
        book=st.radio('Independent simulation',list(k for k in BOOKS if books[k]),horizontal=True)
        rows=books[book]
    choice=st.selectbox('Strategy',['All simulations',*sorted(groups(rows,'strategy'))])
    if choice!='All simulations':
        rows=[t for t in rows if t['strategy']==choice]
        timing=[t for t in timing if t['strategy']==choice]
        skips=dict(Counter(t['reason'] for t in timing if t['state']=='SKIPPED')) if root in OPTIONS else skips
    st.html(render(rows,skips))
    st.html(STYLE+'<section class="ql">'+package(rows,timing,context_count)+'</section>')
    if samples:
        with st.expander('Underlying moves and earlier chart matches · all saved bars in scope'):
            st.html(STYLE+'<div class="ql">'+study(samples)+'</div>')


def patterns(day,bars):
    """Fixed 30m grid. Require all 61 minute closes, within one saved session."""
    from datetime import timedelta
    minute=timedelta(minutes=1)
    prices={}
    for b in bars:
        t=stamp(b['time'])
        if t.second or t.microsecond or t in prices or cents(b['close'])<=0:
            return []
        prices[t]=cents(b['close'])
    result=[]
    for t in sorted(prices):
        if t.minute%30 or not all(t+i*minute in prices for i in range(-30,31)):
            continue
        features=tuple(10000*(prices[t]/prices[t-i*minute]-1) for i in (1,3,5,10,15,30))
        move=10000*(prices[t+30*minute]/prices[t]-1)
        result.append((day,t,features,move))
    return result


def analogs(samples):
    """Evaluate one predeclared nearest earlier session analog per label."""
    days=sorted({s[0] for s in samples})
    if len(days)<3:
        return []
    out=[]
    library=[s for s in samples if s[0] in days[:-2]]
    for day,t,features,target in samples:
        if day not in days[-2:]:
            continue
        # Time-of-day match only. No claim that exchange regimes match.
        choices=[s for s in library if s[1].astimezone(ET).time()==t.astimezone(ET).time() and s[1]<t]
        if not choices:
            continue
        near=min(choices,key=lambda s:(sum(abs(a-b) for a,b in zip(features,s[2])),s[1]))
        out.append((day,t,near[0],near[3],target))
    return out


def study(samples):
    if not samples:
        return '<p>No complete 60-minute windows.</p>'
    lines=[]
    for sign,label in [(1,'Up ≥ 20 bp'),(-1,'Down ≥ 20 bp')]:
        subset=[v[2] for v in samples if sign*v[3]>=20]
        if subset:
            lines.append([label,str(len(subset)),*[f'{median(a):+.1f}' for a in zip(*subset)]])
    out='<h4>Before large 30-minute moves</h4><p>Median prior change in basis points · complete fixed windows · descriptive only</p>'
    out+=table(['Next move','N','1m','3m','5m','10m','15m','30m'],lines) if lines else '<p>No qualifying moves.</p>'
    results=analogs(samples)
    if results:
        out+='<h4>Earlier chart matches</h4><p>Nearest prior return shape at the same ET time. Last two sample dates are excluded from the reference set. Underlying changes only. Retrospective diagnostics, no trading return.</p>'
        out+=table(['Session','ET','Reference','Prior next 30m','Observed next 30m'],
                   [[d,t.astimezone(ET).strftime('%H:%M'),ref,f'{x:+.1f} bp',f'{y:+.1f} bp']
                    for d,t,ref,x,y in sorted(results,reverse=True)])
    return out

