"use strict";
importScripts("link.js");
const panels = new Set();
let conn,
  latest,
  retry,
  epoch = 0;
chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
function show(data) {
  latest = data;
  for (const p of panels) p.postMessage(data);
}
async function start() {
  clearTimeout(retry);
  const id = ++epoch;
  conn?.close();
  conn = null;
  const { pair, until, client } = await chrome.storage.session.get([
    "pair",
    "until",
    "client",
  ]);
  if (!pair || Date.now() >= until || epoch !== id) return;
  conn = connectMock(
    pair,
    (state) => {
      if (epoch === id) show(state);
    },
    (code) => {
      if (epoch !== id) return;
      conn = null;
      show({ offline: true });
      if (code !== 1008) retry = setTimeout(start, 1800);
      else chrome.storage.session.remove(["pair", "until"]);
    },
    client,
  );
}
chrome.runtime.onConnect.addListener((port) => {
  if (port.sender?.id !== chrome.runtime.id || port.name !== "mock-panel")
    return;
  panels.add(port);
  if (latest) port.postMessage(latest);
  port.onDisconnect.addListener(() => panels.delete(port));
  port.onMessage.addListener(async (m) => {
    if (m.op === "connect" && /^[a-zA-Z0-9+/]{43}=$/.test(m.key)) {
      await chrome.storage.session.set({
        pair: m.key,
        until: Date.now() + 7200000,
        client: crypto.randomUUID().slice(0, 12),
      });
      start();
    } else if (m.op === "disconnect") {
      await chrome.storage.session.clear();
      ++epoch;
      conn?.close();
      conn = null;
      show({ offline: true });
    } else conn?.send(m);
  });
});
chrome.alarms.create("recover", { periodInMinutes: 1 });
chrome.alarms.onAlarm.addListener(() => {
  if (!conn) start();
});
start();
