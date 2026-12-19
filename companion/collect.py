"""Opt-in export of the local, private companion journal. Never uploads data."""
import argparse
import csv
import sqlite3
import json
import os
from pathlib import Path


def transfer(folder, target):
    path=Path(folder)/'rehearsal.sqlite3'
    if not path.is_file() or path.is_symlink(): raise ValueError('No local evidence')
    db=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
    try:
        rows=[json.loads(data) for data, in db.execute('SELECT data FROM evidence ORDER BY n')]
    finally:db.close()
    out=Path(target)
    out.mkdir(mode=0o700,parents=True,exist_ok=False)
    summary=[]
    with (out/'windows-local.csv').open('x',encoding='utf-8',newline='') as f:
        keys='mode id code symbol strategy source limit_price verified_code verified_limit ok reason ms method retries host_ms'.split()
        timeline=[f'T{x}' for x in range(13)]+['gateway_sent','target_recheck','host_end']
        w=csv.DictWriter(f,keys+timeline+['event_counts'])
        w.writeheader()
        for row in rows:
            line={k:row.get(k) for k in keys}
            line.update({k:row['timing'].get(k) for k in timeline})
            for k,v in line.items():
                if isinstance(v,str) and v.lstrip().startswith(('=','@','+','-')): line[k]="'"+v
            w.writerow(dict(line,event_counts=json.dumps(row['event_counts'],sort_keys=True)))
    for mode in ('B','C'):
        part=[r for r in rows if r['mode']==mode]
        selected='mode id code limit_price verified_code verified_limit ok reason ms'.split()
        (out/f'panel-{mode}.json').write_text(json.dumps({'version':1,'rows':[
            {k:r[k] for k in selected} for r in part[-300:]]}),encoding='utf-8')
        for kind in ('Demo','Paper snapshot'):
            facts=[]
            for r in part:
                if r['source']!=kind: continue
                t=r['timing']
                # Record only synthetic work even for a projected paper event.
                fact={'kind':'demo','platform':'local','failed':not r['ok'],'outcome':'match' if r['ok'] else 'blocked'}
                if not r['ok']:
                    reason=r['reason']
                    fact['reason']='expired' if reason=='EXPIRED' else 'price' if 'LIMIT' in reason else 'contract' if 'CONTRACT' in reason else 'layout' if 'LAYOUT' in reason else 'other'
                for dest,src in [('created','T0'),('arrival','T2'),('start','T4' if mode=='C' else 'T5'),
                                 ('match','T6'),('verified','T10'),('prepared','T9')]:
                    if src in t and not (dest=='match' and mode=='B') and (dest!='verified' or r['ok']):
                        fact[dest]=round(t[src])
                facts.append(fact)
            if facts:
                tag='paper-replay' if kind=='Paper snapshot' else 'demo'
                (out/f'learning-{mode}-{tag}.json').write_text(json.dumps(
                    dict(schema='qd-workflow-1',version='2.4.0',rows=facts[-5000:])),encoding='utf-8')
    return len(rows)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('output',help='New local folder. Keep this output private.')
    ns=p.parse_args()
    print(transfer(Path(os.environ['LOCALAPPDATA'])/'QuantDeskPAD',ns.output),'records exported locally')
