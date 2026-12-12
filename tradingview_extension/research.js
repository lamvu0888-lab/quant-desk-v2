// Read-only context for the extension. No entry decisions or chart/candle data access.
(() => {
  const stamp = t => typeof t === "string" && /(?:Z|[+-]\d\d:\d\d)$/.test(t) ? Date.parse(t) : NaN;
  const positive = n => Number.isFinite(n) && n > 0;
  const eastern = new Intl.DateTimeFormat("en-US", {
      timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit"
    });
  const sessionDate = time => {
    const parts = Object.fromEntries(eastern.formatToParts(new Date(time)).map(p => [p.type, p.value]));
    return [parts.year, parts.month, parts.day].join("-");
  };
  const uncertain = row => row && (row.stale || row.is_stale || row.delayed || row.is_delayed ||
    row.synthetic || row.sandbox || row.realtime === false || row.qd_error ||
    (row.delay_minutes != null && Number(row.delay_minutes) !== 0) ||
    (row.delay_seconds != null && Number(row.delay_seconds) !== 0));
  const valid = (packet,now) => packet && !uncertain(packet) && !uncertain(packet.meta) &&
    !uncertain(packet.data) && stamp(packet.received_at) <= now &&
    (packet.meta?.as_of == null || stamp(packet.meta.as_of) <= stamp(packet.received_at));

  // A chart can have up to 1,000 prints. Index observations once, then binary-search each print.
  function priceAt(symbol, quotes, now) {
    const sorted = (Array.isArray(quotes) ? quotes : []).filter(q => q?.symbol === symbol &&
      !uncertain(q) && positive(q.price) && stamp(q.time) <= stamp(q.received_at) &&
      stamp(q.received_at) <= now).sort((a,b) => stamp(a.time) - stamp(b.time));
    return row => {
      const event = stamp(row.time);
      if (row.symbol !== symbol || !(event <= now) || uncertain(row)) return null;
      if (positive(row.spot) && (!row.spot_at || stamp(row.spot_at) === event)) {
        return {spot: row.spot, spotSource: "Print spot", spotTime: row.time};
      }
      let lo = 0, hi = sorted.length;
      while (lo < hi) {
        const m = (lo + hi) >>> 1;
        if (stamp(sorted[m].time) <= event) lo = m + 1;
        else hi = m;
      }
      for (let j = lo - 1; j >= 0 && event - stamp(sorted[j].time) <= 5000; j--) {
        const q = sorted[j];
        if (stamp(q.received_at) > event || sessionDate(stamp(q.time)) !== sessionDate(event)) continue;
        // Conflicting cash prices with the same source time do not determine a location.
        for (let k = j-1; k >= 0 && stamp(sorted[k].time) === stamp(q.time); k--) {
          if (stamp(sorted[k].received_at) <= event && sorted[k].price !== q.price) return null;
        }
        return {spot:q.price, spotSource:"Prior cash quote", spotTime:q.time};
      }
      return null;
    };
  }

  function dealer(packet, now, previous) {
    const d = packet?.data;
    const modelAt = stamp(d?.time), spotAt = stamp(d?.spot_at), seen = stamp(packet?.received_at);
    if (!valid(packet,now) || d?.symbol !== "SPX" || d.view !== "strikes" ||
        d.unit !== "usd_per_1pct_move" || !Array.isArray(d.rows) || !d.levels ||
        !positive(d.spot) || !Number.isFinite(d.total) || !(spotAt <= modelAt && modelAt <= seen) ||
        d.date !== sessionDate(now) || d.date !== sessionDate(modelAt) || d.date !== sessionDate(spotAt) ||
        Math.abs(modelAt - spotAt) > 60000 || now - Math.min(modelAt,spotAt) > 75000 ||
        (previous && modelAt < previous.modelAt)) return null;
    const strikes = new Set();
    if (packet.meta?.as_of != null && stamp(packet.meta.as_of) < modelAt) return null;
    for (const scope of [d, packet.meta, ...d.rows]) {
      if (scope && (uncertain(scope) || (scope.symbol != null && scope.symbol !== "SPX") ||
          (scope.greek != null && scope.greek !== "gamma") ||
          (scope.expiry != null && scope.expiry !== d.date) ||
          (scope.unit != null && scope.unit !== d.unit))) return null;
    }
    for (const row of d.rows) {
      if (!positive(row?.strike) || !Number.isFinite(row.net) || strikes.has(row.strike)) return null;
      strikes.add(row.strike);
    }
    const walls = {};
    const changes = [];
    const comparable = previous && previous.date === d.date && modelAt > previous.modelAt &&
      modelAt - previous.modelAt <= 75000 && spotAt >= previous.spotAt;
    for (const [key,label] of [["call_wall","Call"],["put_wall","Put"],["flip","Flip"]]) {
      const price = d.levels[key];
      if (!positive(price)) continue;
      walls[key] = price;
      const prior = previous?.walls?.[key];
      if (comparable && prior && price !== prior) changes.push(label+" "+prior+" → "+price);
    }
    const repeat = previous?.modelAt === modelAt;
    if (repeat && (previous.spotAt !== spotAt || previous.total !== d.total ||
        JSON.stringify(previous.walls) !== JSON.stringify(walls))) return null;
    return {modelAt, spotAt, validUntil: Math.min(modelAt,spotAt)+75000, date:d.date, walls,
      total:d.total, changes: repeat ? previous.changes : changes};
  }

  function pressure(packet, now, symbol) {
    if (!valid(packet,now) || !Array.isArray(packet.data) || packet.meta?.incomplete_sample ||
        packet.meta?.dte != null || packet.meta?.expiry != null ||
        (packet.meta?.symbol && packet.meta.symbol !== symbol) ||
        (packet.meta?.interval && packet.meta.interval !== "1m")) return null;
    const close = Math.floor(now / 60000) * 60000;
    if (stamp(packet.received_at) < close) return null;
    const bins = new Map();
    for (const row of packet.data) {
      const time = stamp(row?.time);
      if (time >= close - 180000 && time < close) {
        if ((row?.symbol && row.symbol !== symbol) || bins.has(time) || time % 60000 || !Number.isFinite(row.net_premium_usd) ||
            sessionDate(time) !== sessionDate(now) || uncertain(row)) return null;
        bins.set(time, row.net_premium_usd);
      }
    }
    if (bins.size !== 3) return null;
    const [a,b,c] = [3,2,1].map(n => bins.get(close - n * 60000));
    return {close, acceleration:c-2*b+a, net:a+b+c};
  }

  function disagreement(flow, cvd, symbol, now) {
    if (!flow || flow.close !== Math.floor(now / 60000)*60000 || !flow.net ||
        cvd?.symbol !== symbol || cvd.mode !== "estimated" || cvd.available !== true || cvd.historical ||
        !Array.isArray(cvd.points) || !Number.isFinite(cvd.last_trade) ||
        !(cvd.last_trade <= now/1000 && now/1000-cvd.last_trade <= 15) ||
        !["full","regular"].includes(cvd.scope)) return false;
    const proxies = symbol === "QQQ" ? ["/NQ","/MNQ"] : ["/ES","/MES"];
    if (cvd.source !== symbol && !proxies.includes(cvd.source)) return false;
    const delta = QDesk.completedDelta(cvd.points,now/1000);
    return delta !== null && flow.net * delta < 0;
  }
  function digest(packet, now) {
    const d = packet?.data;
    if (!valid(packet,now) || !(stamp(d?.time) <= stamp(packet.received_at)) ||
        typeof d.summary !== "string" || !d.summary.trim()) return null;
    return {summary:d.summary.trim().slice(0,600), time:d.time,
      historical:now - stamp(d.time) > 2400000 || sessionDate(stamp(d.time)) !== sessionDate(now)};
  }
  const signed = new Intl.NumberFormat("en-US",{style:"currency",currency:"USD",notation:"compact",
    maximumFractionDigits:2,signDisplay:"always"});
  globalThis.QDeskResearch = {priceAt, dealer, pressure, disagreement, digest, sessionDate,
    stamp, format:n => signed.format(n), valid};
})();
