"use strict";
const $ = (id) => document.getElementById(id),
  esc = (v) =>
    String(v ?? "—").replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
const options = (xs) =>
  xs.map((x) => "<option>" + esc(x) + "</option>").join("");
const money = (n) =>
  Number(n).toLocaleString("en-US", { style: "currency", currency: "USD" });
const et = (t) =>
  new Date(t).toLocaleTimeString("en-US", {
    timeZone: "America/New_York",
    hour12: false,
  });
const cards = (o) =>
  '<div class="cards">' +
  Object.entries(o)
    .map(
      ([k, v]) =>
        '<div class="card"><small>' +
        esc(k) +
        "</small><b>" +
        esc(v) +
        "</b></div>",
    )
    .join("") +
  "</div>";
const table = (heads, rows) =>
  rows.length
    ? '<div class="scroll"><table><thead><tr>' +
      heads.map((h) => "<th>" + esc(h) + "</th>").join("") +
      "</tr></thead><tbody>" +
      rows
        .map(
          (row) =>
            "<tr>" + row.map((v) => "<td>" + v + "</td>").join("") + "</tr>",
        )
        .join("") +
      "</tbody></table></div>"
    : "<p>No records yet.</p>";
const btn = (op, id, label) =>
  '<button data-op="' +
  op +
  '" data-id="' +
  esc(id) +
  '">' +
  esc(label) +
  "</button>";
const tabs = [
  "Overview",
  "Signals",
  "Execution",
  "Positions",
  "Orders",
  "Accounts",
  "Risk",
  "History",
  "Diagnostics",
  "Settings",
];
const ext = location.protocol === "chrome-extension:";
let send,
  port,
  conn,
  state,
  tab = "Overview",
  chart = {},
  localKey,
  attempts = 0,
  localEpoch = 0;
function offline() {
  if (ext) globalThis.PAD?.observe(null);
  if (ext) {globalThis.QDStudio?.frame(null);updateDxtradeSignals(null);}
  state = null;
  $("pair").hidden = false;
  $("app").hidden = true;
  $("error").textContent =
    "Disconnected. Verify pairing, controller and gateway. Entries blocked.";
}
function bind() {
  port = chrome.runtime.connect({ name: "mock-panel" });
  send = (m) => port.postMessage(m);
  port.onMessage.addListener(frame => {
    globalThis.PAD?.observe(frame);
    update(frame);
  });
  port.onDisconnect.addListener(() => {
    offline();
    setTimeout(bind, 1200);
  });
}
function local() {
  const epoch = ++localEpoch;
  conn?.close();
  conn = connectMock(
    localKey,
    update,
    (code, ok) => {
      if (epoch !== localEpoch) return;
      offline();
      if (ok) attempts = 0;
      if (code !== 1008 && localKey && attempts++ < 8)
        setTimeout(() => {
          if (epoch === localEpoch) local();
        }, 1500);
    },
    "terminal",
  );
  send = (m) => conn.send(m);
}
if (ext) bind();
$("connect").onclick = () => {
  const key = $("key").value.trim();
  $("key").value = "";
  if (!/^[a-zA-Z0-9+/]{43}=$/.test(key)) {
    $("error").textContent = "Check the temporary session key.";
    return;
  }
  if (ext) send({ op: "connect", key });
  else {
    localKey = key;
    local();
  }
};
$("disconnect").onclick = () => {
  if (ext) send({ op: "disconnect" });
  else {
    localKey = null;
    conn.close();
  }
  offline();
};
$("expand").onclick = () => {
  if (ext) chrome.tabs.create({ url: chrome.runtime.getURL("index.html") });
  else document.documentElement.requestFullscreen();
};
$("mode").onchange = () => send({ op: "mode", value: $("mode").value });
$("account").onchange = () => layout();
document.querySelector("nav").innerHTML = tabs
  .map((t) => btn("view", t, t))
  .join("");
function targets() {
  return Array.from(document.querySelectorAll(".target:checked")).map(
    (x) => x.value,
  );
}
function listTargets() {
  return Object.keys(state.accounts)
    .map(
      (k) =>
        '<label><input class="target" type="checkbox" value="' +
        k +
        '" ' +
        (k === $("account").value || (state.targets.includes(k) && state.paper)
          ? "checked"
          : "") +
        ">" +
        k +
        "</label>",
    )
    .join("");
}
function orderFields() {
  return (
    '<div class="line"><label>Order<select id="type">' +
    options(["LIMIT", "MARKET", "STOP", "STOP_LIMIT"]) +
    '</select></label><label>Qty<input id="qty" type="number" value="1" min="1" max="2"></label><label>Limit<input id="price" type="number" step=".01" placeholder="Protected"></label><label>Stop trigger<input id="trigger" type="number" step=".01"></label></div>'
  );
}
function layout() {
  if (!state) return;
  document
    .querySelectorAll("nav button")
    .forEach((b) => b.classList.toggle("active", b.dataset.id === tab));
  const a = state.accounts[$("account").value];
  let html = "";
  if (tab === "Execution" && !state.paper) {
    html =
      '<section><h2>Order ticket · Synthetic</h2><div class="line"><label>Underlying<select id="symbol">' +
      options(["SPX", "SPY", "QQQ"]) +
      '</select></label><label>Expiration<select id="expiry"></select></label><label>Scenario<select id="scenario">' +
      options([
        "Normal",
        "Thin",
        "Wide",
        "Outage",
        "Surge",
        "Collapse",
        "Chop",
      ]) +
      '</select></label></div><label>Contract · OCC<input id="code" size="25"></label>' +
      orderFields() +
      listTargets() +
      '<p><button class="go" data-op="ticket">Prepare mock entry</button> ' +
      btn("info", "", "Send WAIT") +
      "</p><small>Manual mode requires confirmation in Signals. Automatic mode submits after receipt. Market entries are capped.</small></section>";
  }
  if (tab === "Positions" && !state.paper)
    html = "<section>Close ticket" + orderFields() + "</section>";
  if (tab === "Accounts")
    html =
      '<section><h2>Add simulated account</h2><select id="plan">' +
      options(state.plans) +
      '</select> <select id="size">' +
      options(state.sizes) +
      '</select> <select id="stage">' +
      options(["Evaluation", "Performance"]) +
      "</select> " +
      btn("add", "", "Create") +
      "<p>Research profiles only. $25K is a custom scenario. Payout results are preliminary.</p>" +
      listTargets() +
      btn("targets", "", "Apply mirror targets") +
      "</section>";
  if (tab === "Risk")
    html =
      "<section>" +
      btn("stop", a.id, "Stop account") +
      " " +
      btn("resume", a.id, "Resume flat account") +
      " " +
      btn("reconcile", "", "Reconcile") +
      '<p><input id="strategy" placeholder="Exact strategy name"> ' +
      btn("pause", "", "Pause / resume") +
      "</p></section>";
  if (tab === "Orders")
    html =
      '<section><input id="newlimit" type="number" step=".01" placeholder="New limit"> ' +
      btn("cancel", "", "Cancel working orders") +
      "</section>";
  if (tab === "Settings")
    html =
      '<section><h2>Risk and execution controls</h2><p>Price fields are premium dollars. Times are milliseconds. pct and adverse are percentages. Account and strategy controls can only tighten global limits.</p><select id="scope">' +
      options(["Global", "Account", "Strategy"]) +
      '</select> <input id="strategy" placeholder="Strategy name"><textarea id="limits">' +
      esc(JSON.stringify(state.policy, null, 2)) +
      '</textarea><p>Allowed symbols and order types for the selected account</p><input id="symbols" value="' +
      a.symbols.join(",") +
      '"><input id="types" value="' +
      a.types.join(",") +
      '"> ' +
      btn("save", "", "Save controls") +
      "</section>";
  $("panel").innerHTML = html;
  if ($("symbol")) {
    $("scenario").value = state.scenario || "Normal";
    $("scenario").onchange = () =>
      send({ op: "scenario", value: $("scenario").value });
    $("symbol").onchange = chain;
    $("expiry").onchange = () => chain(true);
    chain();
  }
  draw();
}
function chain(keep = false) {
  const rows = Object.values(state.book).filter(
    (q) => q.underlying === $("symbol").value,
  );
  if (!keep)
    $("expiry").innerHTML = options([
      ...new Set(rows.map((q) => q.contract.expiration)),
    ]);
  const series = rows.filter(
    (q) => q.contract.expiration === $("expiry").value,
  );
  $("code").value = series[4]?.instrument_id || series[0]?.instrument_id || "";
  draw();
}
function update(s) {
  if (s.offline) return offline();
  if (ext) {globalThis.QDStudio?.frame(s);updateDxtradeSignals(s);}
  const first = !state;
  state = s;
  $("pair").hidden = true;
  $("app").hidden = false;
  $("banner").textContent =
    (s.source_ok ? "● Connected" : "● Source stale") +
    "   /   " +
    (s.paper ? "Paper mirror" : "Synthetic market") +
    "   /   " +
    et(s.now) +
    " ET" +
    (s.halt ? "   •   HALTED" : "");
  if (document.activeElement !== $("mode")) $("mode").value = s.mode;
  if (first || Object.keys(s.accounts).length !== $("account").length) {
    const old = $("account").value;
    $("account").innerHTML = options(Object.keys(s.accounts));
    if (s.accounts[old]) $("account").value = old;
    layout();
  }
  const a = s.accounts[$("account").value];
  $("stats").innerHTML = cards({
    "Net equity": money(a.equity),
    "Daily P/L": money(a.today),
    Positions: Object.keys(a.positions).length,
    "Loss tolerance": money(a.room),
  });
  for (const sym of ["SPX", "SPY", "QQQ"]) {
    const q = Object.values(s.book).find((q) => q.underlying === sym);
    if (q) {
      const pts = (chart[sym] ??= []);
      if (pts.at(-1)?.at !== q.at) pts.push(q);
      if (pts.length > 240) pts.shift();
    }
  }
  const last = s.events
    .filter((x) =>
      [
        "DECLINED",
        "REJECTED",
        "EXPIRED",
        "EXIT BLOCKED",
        "EMERGENCY",
        "FILLED",
        "CANCELLED",
        "CONNECTED",
      ].includes(x.event),
    )
    .at(-1);
  $("notice").textContent = last
    ? [et(last.at), last.account, last.event, last.reason].join(" ")
    : "";
  draw();
}
function draw() {
  const s = state,
    a = s.accounts[$("account").value];
  if (!a) return;
  const positions = Object.values(a.positions),
    orders = s.orders.filter((o) => o.account === a.id).reverse();
  let out = "",
    sym = $("symbol")?.value || "SPX";
  const sig = [...s.seen].reverse();
  function signal(x) {
    const q = s.book[x.instrument_id];
    const active = s.now - x.created <= x.signal_validity_seconds * 1000;
    return (
      "<section><h2>" +
      esc(x.action) +
      " · " +
      esc(x.score) +
      "/100</h2>" +
      esc(x.strategy) +
      " · " +
      esc(x.instrument_id) +
      " × " +
      x.quantity +
      "<p>" +
      esc(x.accounts.join(", ")) +
      " · " +
      (active ? "Within TTL" : "Expired") +
      "</p>" +
      cards({
        "Reference ask": x.reference_ask,
        "Book ask": q?.ask,
        Maximum: x.maximum_entry_price,
        "Quote age": q ? s.now - q.at + " ms" : "Missing",
      }) +
      "<p>" +
      esc(x.rationale) +
      "</p>" +
      (ext && x.instrument_id ? btn("dx-observe", x.signal_id, "Compare on DXtrade XT") : "") +
      (x._manual &&
      !x._handled &&
      active &&
      s.mode === "Mock Manual" &&
      !["WAIT", "GET_READY", "AVOID"].includes(x.action)
        ? btn("execute", x.signal_id, "Execute mock order")
        : "") +
      "</section>"
    );
  }
  if (tab === "Overview" || tab === "Execution") {
    out =
      "<h2>" +
      sym +
      " · " +
      esc(chart[sym]?.at(-1)?.spot) +
      '</h2><div class="graph"><canvas width="900" height="180" id="plot"></canvas></div>';
    if (tab === "Overview")
      out +=
        "<h2>" +
        esc(a.plan) +
        " · " +
        a.status +
        "</h2>" +
        cards({
          Cash: money(a.cash),
          "Buying power": money(a.buying_power),
          Realized: money(a.realized),
          "Open P/L": money(a.unrealized),
        }) +
        (sig.length
          ? signal(sig[0])
          : "<p>Choose Execution to test a synthetic signal or launch the gateway in paper mirror mode.</p>");
    else {
      let qs = Object.values(s.book).filter(
        (q) =>
          s.paper ||
          (q.underlying === sym && q.contract.expiration === $("expiry").value),
      );
      out +=
        "<h2>Option chain</h2>" +
        table(
          [
            "Strike",
            "Right",
            "Bid",
            "Ask",
            "Mark",
            "Delta",
            "Gamma",
            "Theta",
            "Vega",
            "Vol",
            "OI",
          ],
          qs.map((q) => [
            s.paper
              ? esc(q.instrument_id)
              : btn("pick", q.instrument_id, q.contract.strike),
            q.contract.option_type,
            q.bid,
            q.ask,
            ((q.ask + q.bid) / 2).toFixed(3),
            q.delta ?? "—",
            q.gamma ?? "—",
            q.theta ?? "—",
            q.vega ?? "—",
            q.volume ?? "—",
            q.oi ?? "—",
          ]),
        );
    }
  }
  if (tab === "Signals") out = sig.map(signal).join("") || "Awaiting signals";
  if (tab === "Positions")
    out = table(
      ["Position", "Qty", "Paid", "Bid", "Manage"],
      positions.map((p) => [
        esc(p.code),
        p.qty,
        p.entry,
        p.mark,
        s.paper
          ? "Mirror managed"
          : btn("exit", p.id, "Close qty") +
            " " +
            btn("full", p.id, "Exit all"),
      ]),
    );
  if (tab === "Orders")
    out = table(
      ["Contract", "Status", "Type", "Remaining", "Limit", "Manage"],
      orders.map((o) => [
        esc(o.code),
        o.status,
        o.type,
        o.left,
        o.limit,
        ["WORKING", "SUBMITTED", "PARTIAL"].includes(o.status) && !o.protective
          ? btn("modify", o.id, "Modify") + btn("void", o.id, "Cancel")
          : "",
      ]),
    );
  if (tab === "Accounts")
    out = table(
      ["Account", "Profile", "Equity", "Room", "Status", "Review", ""],
      Object.values(s.accounts).map((b) => [
        b.id,
        esc(b.plan + " · " + b.stage),
        money(b.equity),
        money(b.room),
        b.status,
        b.passed ? "Target met" : b.eligible ? "Check payout" : "Pending",
        btn("reset", b.id, "Reset"),
      ]),
    );
  if (tab === "Risk" || tab === "Settings")
    out =
      cards({
        "High water": money(a.high),
        "Loss floor": money(a.floor),
        Drawdown: money(a.drawdown),
        Profile: a.ratchet,
      }) +
      "<p>Paused strategies · " +
      esc(s.paused.join(", ") || "None") +
      "</p><p>" +
      esc(a.symbols.join(" / ")) +
      " · " +
      esc(a.types.join(" / ")) +
      "</p><small>" +
      esc(JSON.stringify(a.limits)) +
      "</small>";
  if (tab === "Diagnostics" || tab === "History") {
    const rec = s.events.filter((x) => x.event === "RECEIPT").at(-1);
    if (tab === "Diagnostics")
      out = cards({
        Client: s.client,
        Reconnects: s.connections - 1,
        "Receipt RTT": rec ? rec.returned - rec.sent + " ms" : "—",
        Cursor: s.cursor,
        Connected: Math.round((s.wall - s.since) / 1000) + " s",
      });
    out += table(
      ["ET", "Account", "Event", "Details", "Order"],
      [...s.events]
        .reverse()
        .map((x) => [
          et(x.at),
          esc(x.account),
          esc(x.event),
          esc(
            [x.code, x.qty, x.price, x.pnl, x.reason]
              .filter((v) => v != null)
              .join(" · "),
          ),
          esc(x.order?.slice(0, 8)),
        ]),
    );
  }
  const box = $("live"),
    prev = box.querySelector(".scroll"),
    top = prev?.scrollTop || 0,
    left = prev?.scrollLeft || 0;
  if (box.matches(":active")) return;
  box.innerHTML = out;
  box.querySelector(".scroll")?.scrollTo(left, top);
  const canvas = $("plot");
  if (canvas) {
    const ctx = canvas.getContext("2d"),
      xs = (chart[sym] || []).map((x) => x.spot),
      lo = Math.min(...xs),
      hi = Math.max(...xs);
    ctx.strokeStyle = "#62d8cc";
    ctx.lineWidth = 3;
    ctx.beginPath();
    xs.forEach((x, i) =>
      ctx.lineTo(
        (i * 890) / Math.max(1, xs.length - 1) + 5,
        166 - ((x - lo) * 149) / Math.max(0.01, hi - lo),
      ),
    );
    ctx.stroke();
  }
}
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-op]");
  if (!b || !state) return;
  const { op, id } = b.dataset,
    a = $("account").value;
  try {
    if (op === "view") {
      tab = id;
      layout();
      return;
    }
    if (op === "dx-observe") {
      const signal = state.seen.find((s) => s.signal_id === id);
      if (signal && $("dx-code")) {
        setDxtradeReference(signal);
        $("dxtrade").scrollIntoView({block:"start"});
      }
      return;
    }
    if (op === "pick") {
      $("code").value = id;
      return;
    }
    if (["ticket", "info", "exit", "full"].includes(op)) {
      const p = state.accounts[a].positions[id];
      send({
        op: "ticket",
        accounts: p ? [a] : targets(),
        code: p ? p.code : $("code").value,
        qty: +$("qty").value,
        action:
          op === "info"
            ? "WAIT"
            : op === "exit"
              ? "SELL_TO_CLOSE"
              : op === "full"
                ? "FULL_EXIT"
                : null,
        type: op === "full" ? "MARKET" : $("type").value,
        limit: +$("price").value || null,
        trigger: +$("trigger").value || null,
        position: p?.id,
      });
      tab = "Signals";
      layout();
      return;
    }
    if (op === "targets") send({ op: "accounts", value: targets() });
    else if (op === "save")
      send({
        op: "limits",
        value: JSON.parse($("limits").value),
        account: $("scope").value === "Account" ? a : null,
        strategy: $("scope").value === "Strategy" ? $("strategy").value : null,
        symbols: $("symbols").value.split(","),
        types: $("types").value.split(","),
      });
    else if (op === "pause") send({ op, strategy: $("strategy").value });
    else if (op === "add")
      send({
        op,
        plan: $("plan").value,
        size: +$("size").value,
        stage: $("stage").value,
      });
    else if (op === "modify" || op === "void")
      send({
        op: "amend",
        id,
        limit: op === "void" ? null : +$("newlimit").value,
      });
    else if (op !== "reset" || confirm("Archive and reset " + id + "?"))
      send({ op, id, account: id || null });
  } catch {
    $("notice").textContent = "Check input or reconnect.";
  }
});
