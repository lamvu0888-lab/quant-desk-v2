"""Compute the benchmark report from measured CSVs. No imputed hardware or transport stages."""
from pathlib import Path
import csv,json,math,statistics as st
from collections import Counter
P=Path(__file__).resolve().parents[1]
R=P/'results'
def load(path):return list(csv.DictReader((R/path).open()))
def ps(a):
    x=sorted(a)
    assert len(x)>0
    return [len(x),round(st.mean(x),2),round(st.median(x),2)]+[round(x[math.ceil(len(x)*p)-1],2) for p in (.9,.95,.99,1)]
def table(row):return '| '+' | '.join(str(x) for x in row)+' |'
def metric(r):return [float(i['signal_to_draft']) for i in r]
base=load('baseline.csv')
assert len(base)==1200 and not any(int(x['submits']) for x in base)
matrix=[]
for r in base:
    matrix.append(dict(mode='A',segment=r['method'],context=r['regime'],trial=r['index'],code=r['code'],
         ms=r['elapsed_ms'],result=r['outcome'],submissions=r['submits'],driver='Chromium fixture',**{k:v for k,v in r.items() if k not in ('code',)}))
header=['| Segment | N | Mean | P50 | P90 | P95 | P99 | Max |','|---|---:|---:|---:|---:|---:|---:|---:|']
lines=['# Latency evidence • December 19, 2026','',
'All durations in milliseconds. One Linux host, headless Chromium 158.0.8127.0. Medians use the middle pair for even samples. Other percentiles use nearest rank. Cold means a new browser document and context, excluding startup. No Windows cold launches, PAD installations, mouse hardware or actual Render-to-Executor deliveries were measured.',
'','## Three different Mode A endpoints','',
'The original panel creates its draft in memory. The split reader ends at a quote. The Bid rehearsal ends at a verified local DOM draft. These segments are separate trials. Adding these times would be invalid.', '']+header
for method in ['local-panel','split-reader','bid-rehearsal']:
    for ctx in ['warm','cold']:
        a=[float(x['elapsed_ms']) for x in base if x['method']==method and x['regime']==ctx]
        lines.append(table([method+' '+ctx]+ps(a)))
lines+=['','## Loopback polling and hybrid protocol harnesses','',
'These two proxies use the same fixture generator, real Python companion, isolated local web server, strict mock and Playwright browser input. B is local publication followed by HTTP polling. C adds the companion’s ordered framed input protocol. The driver sends its synthetic packet to the process directly. Neither exercises PAD, real extension-to-native IPC or a broker. B’s fixture publisher also uses a test pipe, outside the PAD service. These figures are local fixture creation to verified browser draft, T0 to T10. Both include the wait for the next claim. Operator confirmation is excluded.','']+header
other=[]
byint=[]
allproxies=[]
sessions={}
for mode in 'BC':
    for ctx in ['warm','cold']:
        rows=load('proxy-'+mode+'-'+ctx+'.csv')
        sessions[mode,ctx]=rows
        assert len(rows)==(300 if ctx=='warm' else 100)
        assert len(set(r['code'] for r in rows))==16
        assert all(r['result']=='verified' and r['code']==r['verified_code'] and float(r['limit'])==float(r['verified_limit']) and r['submissions']=='0' for r in rows)
        lines.append(table([mode+' proxy '+ctx]+ps(metric(rows))))
        for r in rows:
            matrix.append(dict(r,segment='protocol-proxy',ms=r['signal_to_draft']))
            allproxies.append(r)
        for field in ['ipc_roundtrip','browser_preflight','queue_to_claim','claim_to_bid','bid_to_draft','edit','verify','claim_to_draft','return_to_driver']:
            if ctx=='warm':other.append(table([mode+' '+field]+ps([float(r[field]) for r in rows])))
        for p in [100,250,500,1000]:
            part=[r for r in rows if int(r['period_ms'])==p]
            if ctx=='warm': byint.append(table([mode+' · '+str(p)+' ms']+ps(metric(part))))
assert len(set(i['id'] for i in allproxies))==800
assert all([(r['code'],r['period_ms']) for r in sessions['B',ctx]]==[(r['code'],r['period_ms']) for r in sessions['C',ctx]] for ctx in ['warm','cold'])
lines+=['','### Poll interval • warm trials','',
'The seed and cases are paired. Each warm interval has 75 trials per path. The idle poll phase is randomized. Trial times include a browser heartbeat up to 80 ms, actual scheduler delays and browser interactions. The companion performs a browser preflight before the first successful claim. The driver rechecks the selector at target_recheck after the claim. Never subtract T5 from T6 in this design.','']+header+byint
lines+=['','### Stage measurements • warm trials','',
'Durations overlap. IPC is the test pipe round trip. Return to driver includes local readback and status. The claim-to-Bid interval includes the driver locating the selector. Bid-to-draft is the mock event handler. Edit includes locating and focusing the field, typing, then Tab. The very short verify interval is the terminal’s in-page comparison. Host confirmation comes later.','']+header+other
lines+=['','### Resources and interpretation','',
'| Driver | Mean host CPU ms per trial | Peak host RSS MiB | Mean driver HTTP calls | Mean browser requests |','|---|---:|---:|---:|---:|']
for (mode,ctx),rows in sessions.items():
    avg=lambda k:round(st.mean(float(r[k]) for r in rows),2)
    lines.append(table([mode+' '+ctx,avg('host_cpu_ms'),round(max(float(r['host_rss_bytes']) for r in rows)/1048576,2),avg('driver_http_count'),avg('browser_http_count')]))
lines+=['',
'The sample includes local control requests. CPU is OS process time with coarse resolution, memory is sampled between trials. The A raw data contains separate Chromium process and responsiveness samples. A and B overlapped for part of the run and the host also ran tests. No hardware utilization, incremental Windows memory, PAD scheduler cadence, WAN transport, T11 extension receipt or T12 server receipt can be inferred. Timers use monotonic local clocks for host durations. Browser timestamps share the host time origin. T0/T2/T3 in generated C fixture packets are constructed together, so they cannot measure the actual validation or network cost.',
'',
'All 800 protocol trials reached verified readback with matching contract and limit. There were zero missing or repeated IDs, wrong contracts accepted, failed browser clicks, failed draft checks or unintended submissions in these positive trials. Negative cases are in the test report. These are bounded per-trial exercises with one outstanding job, so missed external bursts, background loss, focus recovery time and a production false-positive rate remain unknown. No uncertain operation is retried.',
'',
'For the first Windows comparison, try 100 ms after the canary, then compare 250, 500 and 1,000 ms if supported. A longer poll period dominated the tail here. Use a measured cadence on Windows, record idle CPU and keep the same contract/trigger sequence. The A reader, B local fixture and C protocol harness have different start and end points. No fastest native architecture is established.',
'',
'## Paper timing upstream of Executor','',
'Read-only Postgres journal aggregates for opened paper trades, Eastern session dates. These are origin-to-paper-opening observations rounded to the nearest millisecond. No queue delivery or Windows timing is in this table.','',
'| Session | N | Mean | Median | P95 | Mean to first check | Mean after check |','|---|---:|---:|---:|---:|---:|---:|',
'| Dec 17 | 12 | 7,933 | 7,560 | 13,149 | 2,804 | 5,129 |','| Dec 18 | 3 | 6,902 | 4,802 | 11,184 | 6,195 | 706 |','',
'The earlier approximate 7.3 s has no confirmed common cohort and endpoints. The Dec 18 sample is too small for a trend. The projection assigns signal creation to the paper opening or exit. The gateway checks the paper journal, then sleeps one second. Publication, database read, scheduling and quote eligibility are distinct. Compare paired T0/T1/T2 only after recording synchronized clock offsets and bounds. _sent is prior to journal commit, not a publication timestamp. A gateway ACK proves receipt only. Instrument eligibility and journal publication first. No production polling or strategy changes were made.']
(P/'docs/quality/performance-report.md').write_text('\n'.join(lines)+'\n')
with (R/'Executor_PAD_Trials.csv').open('w',newline='') as f:
    w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in matrix for k in r)))
    w.writeheader();w.writerows(matrix)
print('\n'.join(lines[20:40]))
