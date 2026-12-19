import csv,sys,statistics,math
rows=list(csv.DictReader(open(sys.argv[1],encoding='utf-8-sig')))
good=[r for r in rows if r['result'] in ('VERIFIED','VERIFIED_UNCHANGED')]
print(len(good),'verified;',len(rows)-len(good),'stops;',sum(r['result']=='VERIFIED_UNCHANGED' for r in good),'unchanged prices')
for k in ('publication_ms','delivery_ms','match_ms','input_readback_ms','receipt_to_verified_ms','created_to_verified_ms'):
 a=sorted(float(r[k]) for r in good if r[k])
 if a:print(k,len(a),'mean',round(statistics.mean(a),3),'P50/P90/P95/P99/max',*[a[math.ceil(p*len(a))-1] for p in (.5,.9,.95,.99,1)])
