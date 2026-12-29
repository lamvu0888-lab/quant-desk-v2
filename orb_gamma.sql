WITH scans AS MATERIALIZED (
 SELECT symbol,origin::timestamptz received,payload::jsonb->'signal' s,
 (scope::date+time '09:30') at time zone 'America/New_York' op
 FROM qd25_observation WHERE kind='v3_scan' AND scope='DAY'
 AND symbol IN ('SPX','QQQ','SPY') AND origin >= 'DAYT13:30' AND origin < 'DAYT15:46'
), g AS MATERIALIZED (
 SELECT *, (s->'freshness'->>'gamma')::timestamptz gt,
 ceil(extract(epoch from received-op)/60)::int m
 FROM scans WHERE s->>'preview'='false' AND s->>'symbol'=symbol AND s->>'session'='DAY'
 AND (s->>'at')::timestamptz<=received AND s->'features'->>'gex' IS NOT NULL
)
SELECT DISTINCT ON(symbol,m) symbol,m,s->'features'->'gex' gex,
 extract(epoch from (op+interval '1 minute'*m)-gt)::int age
FROM g WHERE m BETWEEN 1 AND 75 AND gt<=received
 AND gt>=op+interval '1 minute'*m-interval '180 seconds'
ORDER BY symbol,m,received DESC
