WITH src AS (select distinct on (symbol,scope) symbol,scope,payload::jsonb p
 FROM qd25_observation
 WHERE (kind='futures_lab_session_v1' or (payload::jsonb->>'complete'='true' and payload::jsonb->>'label_only'='true')) and kind in ('paper_cash_history','futures_lab_session_v1') and scope='DAY' and symbol in ('MES','MNQ','SPX','QQQ','SPY')
 ORDER BY symbol,scope,(payload::jsonb->>'source'='Webull') desc,id desc), rows as (select symbol,scope,p->>'contract' contract,b,extract(epoch
 FROM (coalesce((b->>'time')::timestamptz-interval '1 minute',(b->>'time_utc')::timestamptz)-((scope::date+time '09:30') at time zone 'America/New_York')))/60 m
 FROM src
 CROSS JOIN lateral jsonb_array_elements(p->'bars') b
 WHERE coalesce(b->>'closed','true')='true') select symbol,scope,contract,json_agg(json_build_array(m::int,b->'open',b->'high',b->'low',b->'close',b->'volume',b->'delta')
 ORDER BY m) bars
 FROM rows
 WHERE m>=0 and m<105 and m=trunc(m)
 GROUP BY 1,2,3
