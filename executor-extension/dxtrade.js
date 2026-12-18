"use strict";
// The only injected function. No event dispatch, input, network, storage or broker API.
// This is a conservative structural reader, not a verified DXtrade chain selector.
function readDxtradeContract(requested, expectedOrigin = "https://trade.vanquishtrader.com") {
  // Runs in the tab and cannot inherit the side panel scope. Fail closed on navigation.
  const allowed = ["https://trade.vanquishtrader.com", "https://demo-xt.dx.trade"];
  const normalize = (s) => String(s ?? "").trim().toUpperCase().replace(/\s+/g, "");
  const code = normalize(requested);
  const result = (status, extra = {}) => ({ status, ...extra });
  if (!allowed.includes(expectedOrigin) || location.origin !== expectedOrigin) return result("wrong_origin");
  if (!/^(SPXW?|SPY|QQQ)\d{6}[CP]\d{8}$/.test(code)) return result("invalid_contract");
  if (document.querySelector("#submitLogin, input[type=password]"))
    return result("login_required");
  const visible = (e) => {
    if (!e || !e.getClientRects().length || e.closest("[hidden],[aria-hidden=true]")) return false;
    const css = getComputedStyle(e);
    return css.visibility === "visible" && css.display !== "none" && Number(css.opacity) > 0;
  };
  const text = (e) => (e.innerText || "").trim();
  const header = (s) => s.toLowerCase().replace(/\s+/g, " ").trim();
  const price = (s) => /^\$?(?:\d+)(?:\.\d{1,4})?$/.test(s) ? Number(s.replace("$", "")) : NaN;
  const matches = [];
  for (const table of document.querySelectorAll("table,[role=grid],[role=table]")) {
    if (!visible(table)) continue;
    const rows = [...table.querySelectorAll("tr,[role=row]")].filter(
      (r) => visible(r) && r.closest("table,[role=grid],[role=table]") === table
    );
    // Exact header labels only; no positional guessing, combined CALL/PUT chains or account rows.
    const headers = rows.map((r) => [...r.querySelectorAll("th,[role=columnheader]")].filter(visible));
    const candidates = headers.filter((h) => {
      const names = h.map((e) => header(text(e)));
      return names.filter((n) => ["symbol","contract","option symbol","occ symbol"].includes(n)).length === 1 &&
        names.filter((n) => n === "bid").length === 1 && names.filter((n) => n === "ask").length === 1;
    });
    if (candidates.length !== 1) continue;
    const h = candidates[0], names = h.map((e) => header(text(e)));
    if (h.some((e) => e.colSpan > 1 || e.rowSpan > 1 || Number(e.getAttribute("aria-colspan")) > 1)) continue;
    const symbol = names.findIndex((n) => ["symbol","contract","option symbol","occ symbol"].includes(n));
    const bid = names.indexOf("bid"), ask = names.indexOf("ask");
    for (const row of rows) {
      const c = [...row.querySelectorAll("td,[role=cell],[role=gridcell]")].filter(visible);
      if (c.length !== h.length || c.some((e) => e.colSpan > 1 || e.rowSpan > 1 || Number(e.getAttribute("aria-colspan")) > 1)) continue;
      // Match the entire OCC identifier (SPX and SPXW are not interchangeable).
      if (normalize(text(c[symbol])) !== code) continue;
      const b = price(text(c[bid])), a = price(text(c[ask]));
      matches.push({ bid: b, ask: a });
    }
  }
  if (matches.length !== 1) return result(matches.length ? "ambiguous" : "not_found");
  const { bid, ask } = matches[0];
  if (!Number.isFinite(bid) || !Number.isFinite(ask) || bid < 0 || ask <= 0 || bid > ask)
    return result("invalid_quote");
  // Captured time is NOT exchange quote time. Do not mark as fresh or executable.
  return result("observed", { code, bid, ask, capturedAt: Date.now(), quoteTimeVerified: false });
}
const DXTRADE_TARGETS = Object.freeze({vanquish: "https://trade.vanquishtrader.com", demo: "https://demo-xt.dx.trade"});
function isDxtradeUrl(url) {
  try { return Object.values(DXTRADE_TARGETS).includes(new URL(url).origin); } catch { return false; }
}
function formatDxtradeSnapshot(r) {
  const messages = {
    wrong_origin: "Wrong website. Open the DXtrade site selected in this panel.",
    invalid_contract: "Enter an exact SPX/SPXW/SPY/QQQ OCC option identifier.",
    login_required: "Login required. Sign in yourself on the DXtrade XT website.",
    ambiguous: "Multiple exact rows. Open a single matching chain and try again.",
    not_found: "No unambiguous supported row. Open the option chain with Symbol, Bid and Ask columns; this layout may need a verified adapter.",
    invalid_quote: "The visible quote is missing, crossed or invalid."
  };
  if (r?.status !== "observed") return messages[r?.status] || "No verified result. Nothing submitted.";
  return r.code + " | Bid " + r.bid.toFixed(2) + " | Ask " + r.ask.toFixed(2) +
    " | Spread " + (r.ask-r.bid).toFixed(2) + " | Captured " +
    new Date(r.capturedAt).toLocaleTimeString("en-US",{timeZone:"America/New_York"}) +
    " ET. Exchange timestamp unknown. Observation only; not eligible for execution.";
}
let dxReference = null;
function setDxtradeReference(signal) {
  const code = document.getElementById("dx-code");
  code.value = signal.instrument_id;
  dxReference = { code: String(signal.instrument_id).replace(/\s+/g,"").toUpperCase(),
    ask: signal.reference_ask, ceiling: signal.maximum_entry_price };
  document.getElementById("dx-reference").textContent =
    "Quant Desk reference ask " + signal.reference_ask + " / entry ceiling " +
    signal.maximum_entry_price + ". Reference may be expired.";
  document.getElementById("dx-result").textContent = "Scan the visible website quote separately. Real orders locked.";
}
function bindDxtradePanel() {
  const el = (id) => document.getElementById(id);
  const out = el("dx-result");
  if (!out) return;
  const extension = location.protocol === "chrome-extension:";
  el("dx-open").disabled = !extension;
  el("dx-scan").disabled = !extension;
  const target = el("dx-target");
  const selectedOrigin = () => Object.hasOwn(DXTRADE_TARGETS, target.value) ? DXTRADE_TARGETS[target.value] : null;
  target.disabled = !extension;
  let targetRevision = 0;
  target.onchange = () => {
    targetRevision++;
    out.textContent = "Website changed. No current observation. Real trading disabled.";
  };
  el("dx-open").onclick = () => {
    const origin = selectedOrigin();
    if (origin) chrome.tabs.create({url: origin + "/"});
  };
  el("dx-code").oninput = () => { dxReference = null; el("dx-reference").textContent = ""; out.textContent = "No current observation. Real trading disabled."; };
  el("dx-scan").onclick = async () => {
    const requested = el("dx-code").value.trim().toUpperCase().replace(/\s+/g,"");
    const origin = selectedOrigin();
    const rev = targetRevision;
    if (!origin) {
      out.textContent = formatDxtradeSnapshot({status:"wrong_origin"});
      return;
    }
    const onSelectedSite = (url) => isDxtradeUrl(url) && new URL(url).origin === origin;
    const button = el("dx-scan");
    out.textContent = "Checking visible contract only…";
    if (!/^(SPXW?|SPY|QQQ)\d{6}[CP]\d{8}$/.test(requested)) {
      out.textContent = formatDxtradeSnapshot({status:"invalid_contract"});
      return;
    }
    button.disabled = true;
    try {
      // Exact host permission is optional and requested only after the operator presses Scan.
      if (!await chrome.permissions.request({origins:[origin+"/*"]})) {
        out.textContent = "Website permission declined. No page read.";
        return;
      }
      if (targetRevision !== rev) return;
      const tabs = (await chrome.tabs.query({currentWindow:true,url:origin+"/*"}))
        .filter((t) => onSelectedSite(t.url));
      if (tabs.length !== 1) {
        out.textContent = "Open exactly one tab for the selected DXtrade website in this window.";
        return;
      }
      const observed = await chrome.scripting.executeScript({
        target:{tabId:tabs[0].id}, func:readDxtradeContract, args:[requested, origin]
      });
      const current = await chrome.tabs.get(tabs[0].id);
      if (targetRevision !== rev || !onSelectedSite(current.url) || el("dx-code").value.trim().toUpperCase().replace(/\s+/g,"") !== requested) {
        out.textContent = "Context changed. Scan again.";
        return;
      }
      const r = observed[0]?.result;
      out.textContent = formatDxtradeSnapshot(r);
      if (r?.status === "observed" && dxReference?.code === requested &&
          Number.isFinite(dxReference.ask) && Number.isFinite(dxReference.ceiling)) {
        out.textContent += " Displayed ask minus Quant Desk reference: " + (r.ask-dxReference.ask).toFixed(2) +
          "; displayed ask " + (r.ask>dxReference.ceiling ? "above" : "at/below") +
          " reference ceiling. Diagnostic only, no execution authorization.";
      }
    } catch {
      out.textContent = "Website inspection unavailable. Nothing submitted.";
    } finally { button.disabled = false; }
  };
  if (!extension) out.textContent = "Available in the Chrome Executor extension only.";
}
if (typeof document !== "undefined") bindDxtradePanel();
if (typeof module !== "undefined") module.exports = {readDxtradeContract,isDxtradeUrl,formatDxtradeSnapshot};
