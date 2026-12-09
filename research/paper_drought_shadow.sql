-- Each SELECT is a standalone read-only query for the shared worker journal.
-- Dates and symbols pin the December 2026 audit cohort. No live feed inputs.
-- 1. Recorded KLI confirmations, paired within reaction and provider.
WITH fields AS MATERIALIZED (
 SELECT symbol,scope,p->>'source' source,p->>'setup' setup,(p->>'direction')::numeric side,
 (p->>'scan_at')::timestamptz scan_at,(p->>'bar_at')::timestamptz bar_at,p->>'reaction_at' reaction_at,
 p#>>'{zone,id}' zone_id,p->>'status' state,(p->>'score')::float score,p->'confirmations' c,p->>'contract' contract
 FROM (SELECT symbol,scope,payload::jsonb p FROM qd25_observation WHERE kind='kli_scan'
 AND scope BETWEEN '2026-12-07' AND '2026-12-09' AND symbol IN ('SPX','SPY','QQQ')) t WHERE p->>'reaction_at' IS NOT NULL
), modes AS (SELECT f.*,key mode,value FROM fields f, LATERAL jsonb_each(c) x
 WHERE key IN ('1m','2x1m','3x1m','3m','5m','adaptive')), times AS (
 SELECT symbol,scope,source,setup,side,zone_id,reaction_at,mode,min(scan_at) FILTER (WHERE value='true') first_true
 FROM modes GROUP BY 1,2,3,4,5,6,7,8
), paired AS (SELECT t.mode,count(*) FILTER (WHERE t.first_true IS NOT NULL AND a.first_true IS NOT NULL) matched,
 count(*) FILTER (WHERE t.first_true<a.first_true) earlier, count(*) FILTER(WHERE t.first_true IS NOT NULL AND a.first_true IS NULL) mode_only,
 round((percentile_cont(.5) within group(order by extract(epoch from a.first_true-t.first_true)) FILTER (WHERE t.first_true<a.first_true))::numeric,1) earlier_median_seconds
 FROM times t JOIN times a USING(symbol,scope,source,setup,side,zone_id,reaction_at) WHERE a.mode='adaptive' GROUP BY t.mode)
 SELECT m.mode,count(*) observations,count(*) FILTER(WHERE value='true') passed,count(*) FILTER(WHERE value='false') failed,
 count(*) FILTER(WHERE value='null') indeterminate,count(*) FILTER(WHERE value='true' AND c->>'adaptive' IS DISTINCT FROM 'true') incremental,
 count(*) FILTER(WHERE value='true' AND c->>'adaptive' IS DISTINCT FROM 'true' AND score>=60 AND state NOT IN ('AVOID','WAIT FOR DATA')) score_and_preceding_gates,
 matched,earlier,mode_only,earlier_median_seconds FROM modes m JOIN paired p USING(mode) GROUP BY m.mode,matched,earlier,mode_only,earlier_median_seconds ORDER BY m.mode;

-- 2. Same-origin faster-only rows and their later cash barrier labels.
WITH fields AS MATERIALIZED (
 SELECT symbol,scope,p->>'source' source,p->>'setup' setup,(p->>'scan_at')::timestamptz scan_at,
 p->>'status' state,(p->>'score')::float score,p#>>'{confirmations,1m}' one,p#>>'{confirmations,adaptive}' adaptive
 FROM (SELECT symbol,scope,payload::jsonb p FROM qd25_observation WHERE kind='kli_scan'
 AND scope BETWEEN '2026-12-07' AND '2026-12-09' AND symbol IN ('SPX','SPY','QQQ')) x WHERE p->>'reaction_at' IS NOT NULL
), reviews AS MATERIALIZED (
 SELECT DISTINCT ON(symbol,scope) symbol,scope,payload::jsonb p FROM qd25_observation WHERE kind='paper_learning_review'
 AND scope BETWEEN '2026-12-07' AND '2026-12-09' AND symbol IN ('SPX','SPY','QQQ') ORDER BY symbol,scope,origin DESC
), labels AS MATERIALIZED (
 SELECT r.symbol,r.scope,s->>'source' src,s->>'setup' setup,(s->>'time_et')::timestamptz at,s->>'underlying_path' path,s->>'contract' contract
 FROM reviews r CROSS JOIN LATERAL jsonb_array_elements(p->'setups') s WHERE s->>'family'='Key Level Intelligence'
)
SELECT i.symbol,count(*) n,count(*) FILTER(WHERE one='true') one_passed,count(*) FILTER(WHERE adaptive='true') adaptive_passed,
 count(*) FILTER(WHERE one='true' AND adaptive IS DISTINCT FROM 'true') one_only,
 count(*) FILTER(WHERE one='true' AND adaptive IS DISTINCT FROM 'true' AND score>=60 AND state NOT IN ('AVOID','WAIT FOR DATA')) one_only_remaining,
 (array_agg(jsonb_build_object('at',scan_at,'src',source,'score',score,'state',state,'cash',l.path,'contract',l.contract) ORDER BY scan_at)
 FILTER (WHERE one='true' AND adaptive IS DISTINCT FROM 'true' AND score>=60 AND state NOT IN ('AVOID','WAIT FOR DATA'))) paths
FROM fields i LEFT JOIN labels l ON (l.symbol,l.scope,l.src,l.setup,l.at)=(i.symbol,i.scope,i.source,i.setup,date_trunc('second',i.scan_at))
GROUP BY i.symbol ORDER BY i.symbol;

-- 3. Original versus Early 3m in the same worker scan.
WITH scans AS MATERIALIZED (
 SELECT symbol,scope,origin::timestamptz t,payload::jsonb p FROM qd25_observation
 WHERE kind='paper_scan_event' AND scope BETWEEN '2026-12-07' AND '2026-12-09' AND symbol IN ('SPX','SPY','QQQ')
), staged AS (
 SELECT symbol,scope,t,p->>'source' source,p->>'original' original,p->>'early' early,p#>>'{stages,early,setup}' setup,
 p#>>'{stages,early,selected}' selected FROM scans
), reviews AS MATERIALIZED (
 SELECT DISTINCT ON(symbol,scope) symbol,scope,payload::jsonb p FROM qd25_observation WHERE kind='paper_learning_review'
 AND scope BETWEEN '2026-12-07' AND '2026-12-09' AND symbol IN ('SPX','SPY','QQQ') ORDER BY symbol,scope,origin DESC
), labels AS (
 SELECT r.symbol,r.scope,s->>'source' src,s->>'setup' setup,(s->>'time_et')::timestamptz at,s->>'underlying_path' path
 FROM reviews r CROSS JOIN LATERAL jsonb_array_elements(p->'setups') s WHERE s->>'family'='Early 3m'
)
SELECT staged.symbol,count(*) scans,count(*) FILTER(WHERE original='GET READY') original_ready,
 count(*) FILTER(WHERE early='GET READY') early_ready,count(*) FILTER(WHERE early='EARLY MOVE DETECTED') early_move,
 count(*) FILTER(WHERE early IN ('EARLY MOVE DETECTED','GET READY') AND original IN ('WAIT','AVOID')) early_only,
 count(*) FILTER(WHERE early IN ('EARLY MOVE DETECTED','GET READY') AND original IN ('WAIT','AVOID') AND selected='true') selected,
 count(*) FILTER(WHERE early IN ('EARLY MOVE DETECTED','GET READY') AND original IN ('WAIT','AVOID') AND path='target_first') target_first,
 count(*) FILTER(WHERE early IN ('EARLY MOVE DETECTED','GET READY') AND original IN ('WAIT','AVOID') AND path='stop_first') stop_first,
 count(*) FILTER(WHERE early IN ('EARLY MOVE DETECTED','GET READY') AND original IN ('WAIT','AVOID') AND path='neither') neither,
 count(*) FILTER(WHERE early IN ('EARLY MOVE DETECTED','GET READY') AND original IN ('WAIT','AVOID') AND path IN ('ambiguous','ambiguous partial minute','insufficient coverage')) uncertain_label,
 count(*) FILTER(WHERE early IN ('EARLY MOVE DETECTED','GET READY') AND original IN ('WAIT','AVOID') AND path IS NULL) no_label
FROM staged LEFT JOIN labels ON labels.symbol=staged.symbol AND labels.scope=staged.scope AND labels.src=staged.source AND labels.at=date_trunc('second',staged.t) AND labels.setup=staged.setup GROUP BY staged.symbol ORDER BY staged.symbol;

-- 4. Opening price-only components. Flow alignment refers only to the current bin.
-- Missing previous observations or unrecorded inputs are not negative evidence.
WITH rows AS MATERIALIZED (
 SELECT symbol,scope,origin,payload::jsonb p FROM qd25_observation WHERE kind='kli_scan'
 AND scope IN ('2026-12-08','2026-12-09') AND symbol in ('SPX','SPY','QQQ') AND substr(origin,12,5) between '14:30' and '14:59'
), bars AS MATERIALIZED (
 SELECT symbol,scope,origin,p->>'source' source,(p->>'bar_at')::timestamptz bar_at,(p->>'scan_at')::timestamptz scan_at,
 (p->>'reaction_at')::timestamptz reaction_at,(p->>'trigger')::float trig,(p->>'direction')::float side,
 (p#>>'{ohlcv,close}')::float cl,(p#>>'{ohlcv,open}')::float op,
 (p#>>'{flow,recent_net}')::float flow,(p#>>'{evidence,momentum}')::float momentum_pts,
 (p->>'score')::float score,p->>'status' state,p->>'setup' setup FROM rows
), paired AS (
 SELECT a.*,b.cl prev,b.bar_at prev_at FROM bars a LEFT JOIN LATERAL (SELECT prior.* FROM bars prior WHERE (prior.symbol,prior.scope,prior.source)=(a.symbol,a.scope,a.source)
 AND prior.bar_at=a.bar_at-interval '1 minute' AND prior.origin::timestamptz<=a.scan_at ORDER BY prior.origin DESC LIMIT 1) b ON true
 WHERE a.reaction_at IS NOT NULL
), flags AS (SELECT *,
 bar_at-interval '1 minute'>=reaction_at AND side*(cl-trig)>0 AND side*(cl-op)>0 one_closed,
 prev_at-interval '1 minute'>=reaction_at AND side*(prev-trig)>0 AND side*(cl-trig)>0 AND side*(cl-prev)>0 two_held,
 sign(flow)*side flow_alignment FROM paired)
 SELECT scope,symbol,count(*) reactions,count(*) FILTER (WHERE prev is not null) with_prior,
 count(*) FILTER(WHERE one_closed) one_closed,count(*) FILTER(WHERE two_held) two_held,
 count(*) FILTER(WHERE two_held AND momentum_pts>=6) two_held_momentum,
 count(*) FILTER(WHERE two_held AND momentum_pts>=6 AND flow_alignment=-1) opposed_current,
 count(*) FILTER(WHERE two_held AND momentum_pts>=6 AND flow_alignment=1) aligned_current,
 count(*) FILTER(WHERE two_held AND momentum_pts>=6 AND flow_alignment is null) unknown_current,
 count(*) FILTER(WHERE two_held AND momentum_pts>=6 AND score>=60 AND state<>'AVOID') surviving_baseline_gates,
 (array_agg(jsonb_build_object('scan',scan_at,'bar',bar_at,'reaction',reaction_at,'setup',setup,'score',score,'state',state,'flow',flow_alignment) ORDER BY scan_at) FILTER(WHERE two_held AND momentum_pts>=6))[1:2] examples FROM flags GROUP BY scope,symbol ORDER BY scope,symbol;

-- 5. Fixed five-minute cash windows, selected without scanner inputs. Keep switches
-- of cash provider and absence of same-direction geometry visible in the result.
WITH bars AS MATERIALIZED (
    SELECT symbol, scope, b->>'time_utc' AS t, (b->>'open')::numeric AS op, (b->>'close')::numeric AS cl
    FROM qd25_observation, LATERAL jsonb_array_elements(payload::jsonb->'bars') b
    WHERE kind='paper_cash_history' AND scope BETWEEN '2026-12-07' AND '2026-12-09'
      AND symbol IN ('SPX','SPY','QQQ') AND payload::jsonb->>'source'=CASE WHEN symbol='SPX' THEN 'Schwab' ELSE 'Webull' END
      AND payload::jsonb->>'complete'='true' AND b->>'closed'='true'
), windows AS (
    SELECT symbol, scope, date_bin(interval '5 minutes',t::timestamptz,timestamptz '2000-01-01 UTC') starts,
           (array_agg(op ORDER BY t))[1] op,(array_agg(cl ORDER BY t DESC))[1] cl
    FROM bars GROUP BY 1,2,3 HAVING count(*)=5 AND count(DISTINCT t)=5
), scans AS MATERIALIZED (
    SELECT symbol, scope, origin::timestamptz at, payload::jsonb p
    FROM qd25_observation WHERE kind='paper_scan_event' AND scope BETWEEN '2026-12-07' AND '2026-12-09' AND symbol IN ('SPX','SPY','QQQ')
), observed AS (
    SELECT w.symbol,w.scope,starts,op,cl,round(10000*(cl/op-1),2) bps,
       count(DISTINCT date_trunc('minute',s.at)) observed_minutes,
       bool_and(coalesce(s.p->>'phase'='evaluated'
           AND s.p->>'original' IN ('WAIT','AVOID','GET READY','ENTER LONG','ENTER SHORT')
           AND s.p->>'early' IN ('WAIT','AVOID','GET READY','EARLY MOVE DETECTED','ENTER LONG','ENTER SHORT')
           AND s.p->>'kli' IN ('AVOID','WAITING FOR KEY LEVEL','REACTION DEVELOPING','APPROACHING KEY LEVEL',
                                'REVERSAL WATCH','BREAKOUT WATCH','LIQUIDITY TRAP WATCH','GET READY','ENTER LONG','ENTER SHORT')
           AND s.p#>>'{families,original}' IN ('setup rejected','candidate queued')
           AND s.p#>>'{families,early}' IN ('setup rejected','candidate queued')
           AND s.p#>>'{families,kli}' IN ('setup rejected','candidate queued'),false)) evaluated,
       bool_or(s.p->>'original' NOT IN ('WAIT','AVOID') OR s.p->>'early' NOT IN ('WAIT','AVOID')
          OR s.p->>'kli' NOT IN ('WAITING FOR KEY LEVEL','AVOID')) any_watch,
       bool_or((s.p->>'source') IS DISTINCT FROM CASE WHEN w.symbol='SPX' THEN 'Schwab' ELSE 'Webull' END) other_source,
       bool_or(((s.p#>>'{stages,kli,entry}') IS NOT NULL AND (s.p#>>'{stages,kli,direction}')::numeric=sign(cl-op)) OR ((s.p#>>'{stages,original,entry}') IS NOT NULL AND (s.p#>>'{stages,original,direction}')::numeric=sign(cl-op)) OR ((s.p#>>'{stages,early,entry}') IS NOT NULL AND (s.p#>>'{stages,early,direction}')::numeric=sign(cl-op))) aligned_geometry,
       bool_or((s.p#>>'{stages,kli,entry}') IS NOT NULL OR (s.p#>>'{stages,original,entry}') IS NOT NULL OR (s.p#>>'{stages,early,entry}') IS NOT NULL) has_geometry
    FROM windows w LEFT JOIN scans s ON (s.symbol,s.scope)=(w.symbol,w.scope) AND s.at>=w.starts AND s.at<w.starts+interval '5 minutes'
    GROUP BY w.symbol,w.scope,starts,op,cl
) SELECT symbol,count(*) total,count(*) FILTER (WHERE abs(bps)>=20) large,
    count(*) FILTER(WHERE abs(bps)>=20 AND observed_minutes=5) covered_large,
    count(*) FILTER(WHERE abs(bps)>=20 AND observed_minutes=5 AND evaluated) evaluated_large,
    count(*) FILTER(WHERE abs(bps)>=20 AND observed_minutes=5 AND evaluated AND NOT any_watch) unflagged,
    count(*) FILTER(WHERE abs(bps)>=20 AND observed_minutes=5 AND evaluated AND NOT any_watch AND NOT other_source) same_source_unflagged,
    count(*) FILTER(WHERE abs(bps)>=20 AND observed_minutes=5 AND evaluated AND NOT coalesce(aligned_geometry,false)) no_aligned_geometry,
    count(*) FILTER(WHERE abs(bps)>=20 AND observed_minutes=5 AND evaluated AND NOT other_source AND NOT coalesce(aligned_geometry,false)) same_source_no_aligned,
    (array_agg(jsonb_build_object('start',starts,'open',op,'close',cl,'bps',bps,'aligned_geometry',aligned_geometry,'switched',other_source) ORDER BY abs(bps) DESC) FILTER (WHERE abs(bps)>=20 AND observed_minutes=5 AND evaluated AND NOT any_watch))[1:3] examples, (array_agg(jsonb_build_object('start',starts,'open',op,'close',cl,'bps',bps,'switched',other_source) ORDER BY abs(bps) DESC) FILTER (WHERE abs(bps)>=20 AND observed_minutes=5 AND evaluated AND NOT coalesce(aligned_geometry,false)))[1:2] geometry_absent_examples
FROM observed GROUP BY symbol ORDER BY symbol;

-- 6. Positive and negative controls from the last completed session review.
WITH latest AS MATERIALIZED(SELECT DISTINCT ON (symbol,scope) symbol,scope,payload::jsonb p FROM qd25_observation WHERE kind='paper_learning_review' AND scope BETWEEN '2026-12-07' AND '2026-12-09' AND symbol IN ('SPX','SPY','QQQ') ORDER BY symbol,scope,origin DESC)
SELECT scope,symbol,p->'outcomes' outcomes,p#>'{avoided_loss_windows,0}' example FROM latest ORDER BY scope,symbol;

-- 7. V3 nearest-contract display quote coverage, separately from sampled books.
WITH x AS MATERIALIZED (SELECT symbol,scope,payload::jsonb p FROM qd25_observation WHERE kind='v3_scan' AND scope BETWEEN '2026-12-07' AND '2026-12-09' AND symbol IN ('SPX','SPY','QQQ')) SELECT symbol,count(*) n,count(*) FILTER(WHERE p#>>'{option,contract}' IS NOT NULL) displayed, count(*) FILTER(WHERE p#>>'{option,bid}' IS NOT NULL AND p#>>'{option,ask}' IS NOT NULL) two_sided, count(*) FILTER(WHERE p#>>'{option,bid_size}' IS NOT NULL AND p#>>'{option,ask_size}' IS NOT NULL) both_sizes,count(*) FILTER(WHERE jsonb_array_length(p->'options')>0 OR jsonb_array_length(p->'quote_samples')>0) ranked_samples FROM x GROUP BY symbol ORDER BY symbol;
