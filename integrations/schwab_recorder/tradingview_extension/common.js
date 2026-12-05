(() => {
  const scopes = [[0,"0 DTE"], [1,"≤ 1 DTE"], [2,"≤ 2 DTE"], [3,"≤ 3 DTE"], [5,"≤ 5 DTE"],
    [7,"≤ 7 DTE"], [14,"≤ 14 DTE"], [30,"≤ 30 DTE"], [null,"All DTE"]];
  const filterDefaults = {dte:0, expiry:null, minPremium:100000, heatMode:"depth"};
  const snapshotRefreshMs = 10000;
  const modes = {depth:"Schwab DOM", flow:"Options flow", off:"Heat off"};
  const isES = s => typeof s === "string" && /^ES(?:1!|[HMUZ]20[0-9]{2})$/.test(s);
  const validSymbol = s => typeof s === "string" && (isES(s) || /^[A-Z][A-Z0-9.-]{0,11}$/.test(s));
  const cashIndex = s => ["SPX","SPXW","NDX","DJI","RUT","VIX","XSP","OEX"].includes(s);
  const validFilters = (dte, minimum) => scopes.some(([v])=>v === dte) &&
    Number.isSafeInteger(minimum) && minimum >= 25000;
  const validExpiry = s => typeof s === "string" && /^\d{4}-\d\d-\d\d$/.test(s) &&
    Number.isFinite(Date.parse(s+"T00:00:00Z")) && new Date(s+"T00:00:00Z").toISOString().slice(0,10)===s;
  const scopeLabel = (dte,expiry) => validExpiry(expiry) ? "Exp "+expiry : scopes.find(([n])=>n===dte)?.[1] ?? "All DTE";
  function sideOf(raw) {
    const side = String(raw ?? "").toLowerCase().trim().replaceAll("_"," ");
    if (["buy","bought","at ask","above ask","ask"].includes(side)) return "bought";
    if (["sell","sold","at bid","below bid","bid"].includes(side)) return "sold";
    return side === "mid" ? "mid" : "unknown";
  }
  function glyph(type, raw) {
    const side = sideOf(raw);
    const known = side === "bought" || side === "sold";
    const green = (type === "call" && side === "bought") || (type === "put" && side === "sold");
    return {side, color: known ? (green ? "#00864f" : "#c73145") : "#717c89",
      fill: side === "bought", dotted: !known};
  }
  const et = new Intl.DateTimeFormat("en-US", {timeZone:"America/New_York",year:"numeric",month:"2-digit",day:"2-digit"});
  function printDte(time, expiry) {
    if (!/^\d{4}-\d\d-\d\d$/.test(expiry)) return null;
    const parts = Object.fromEntries(et.formatToParts(new Date(time)).map(p=>[p.type,p.value]));
    const days = Math.round((Date.parse(expiry+"T00:00:00Z")-Date.UTC(+parts.year,+parts.month-1,+parts.day))/86400000);
    return Number.isInteger(days) ? days : null;
  }
  const usd = new Intl.NumberFormat("en-US",{style:"currency",currency:"USD",maximumFractionDigits:2});
  function money(n) {
    if(n>=1e6) return "$"+Number((n/1e6).toFixed(2))+"m";
    if(n>=1e3) return "$"+Number((n/1e3).toFixed(1))+"k";
    return usd.format(n);
  }
  // Difference between four consecutive minute-end samples spanning three completed minutes.
  function completedDelta(points,now){
    const end=Math.floor(now/60)*60-60;
    const recent=points.filter(p=>p.t>=end-180&&p.t<=end);
    if(recent.length!==4||recent.some((p,i)=>p.epoch!==recent[0].epoch||p.t!==end-180+i*60||!Number.isFinite(p.value)))return null;
    return recent[3].value-recent[0].value;
  }
  globalThis.QDesk = {completedDelta, isES, scopes, filterDefaults, snapshotRefreshMs, modes, validSymbol, cashIndex, validFilters, validExpiry, scopeLabel, sideOf, glyph,
    printDte, money, usd};
})();
