// Isolated content script. The scheduler creates a dedicated tab per chart.
// Only the chart's own paint layers are eligible. No screen, page or DOM export.
(() => {
  "use strict";
  const symbols = ["SPREADEX:SPX", "AMEX:SPY", "NASDAQ:QQQ"];
  const intervals = ["5", "10", "15", "60", "120", "240", "1D"];
  const eastern = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit"
  });
  const error = reason => ({ok:false, reason});
  const visible = node => {
    if (!node?.isConnected || !node.getClientRects().length) return false;
    const r = node.getBoundingClientRect(), style = getComputedStyle(node);
    return style.display !== "none" && style.visibility === "visible" && Number(style.opacity) > 0 &&
      r.width > 0 && r.height > 0 && r.left < innerWidth && r.right > 0 && r.top < innerHeight && r.bottom > 0;
  };
  const seen = (node, selector) => [...node.querySelectorAll(selector)].filter(visible);
  const near = (a,b) => Math.abs(a-b) <= 4;
  const aligned = (a,b) => ["left","top","right","bottom"].every(k => near(a[k],b[k]));
  const inView = r => r.left >= -1 && r.top >= -1 && r.right <= innerWidth+1 && r.bottom <= innerHeight+1;
  class CaptureError extends Error {}
  const rejected = reason => { throw new CaptureError(reason); };

  function dedicated(request, now) {
    const url = new URL(location.href);
    const q = url.searchParams;
    return window === window.top && url.origin === "https://www.tradingview.com" &&
      url.pathname === "/chart/" && !url.hash && !url.username && !url.password &&
      [...q.keys()].length === 3 && q.get("qd_morning") === "1" &&
      symbols.includes(request.symbol) && q.get("symbol") === request.symbol &&
      intervals.includes(request.interval) && q.get("interval") === request.interval &&
      eastern.format(now) === request.session;
  }

  // Only a currently rendered chart label establishes the symbol and interval.
  // A successful navigation or a selected toolbar button is insufficient.
  function resolution(label) {
    const text = label.trim();
    if (/^(?:1D|D|1 day|daily)$/i.test(text)) return "1D";
    const hour = text.match(/^(\d{1,2})\s*(?:h|hrs?|hours?)$/i);
    if (hour) return String(Number(hour[1])*60);
    // TradingView's uppercase M denotes months.
    if (/M$/.test(text)) return null;
    const minutes = text.match(/^(\d{1,3})(?:\s*(?:m|mins?|minutes?))?$/i);
    return minutes?.[1] || null;
  }

  let switched = false;
  function selectNative(interval) {
    if (switched) return;
    const header = document.querySelector("#header-toolbar-intervals");
    if (!visible(header)) return;
    // Never synthesize keyboard events, open account menus or edit favorites.
    const options = seen(header, 'button[data-value], [role="radio"][data-value], [role="button"][data-value]')
      .filter(node => node.getAttribute("data-value") === interval && !node.disabled &&
        !node.matches('[aria-disabled="true"],[aria-pressed="true"],[aria-checked="true"],[aria-haspopup],a') &&
        !node.closest('a,form,[contenteditable="true"]') && inView(node.getBoundingClientRect()) &&
        resolution(node.getAttribute("aria-label") || node.innerText || "") === interval);
    if (options.length !== 1) return;
    switched = true;
    options[0].click(); // A subsequent request must independently verify the new chart.
  }

  function inspect(request, allowSwitch) {
    if (!dedicated(request, new Date())) rejected("invalid_request");
    if (document.visibilityState !== "visible") rejected("hidden");
    if (seen(document, '#challenge-running, #challenge-stage, iframe[src*="challenges.cloudflare.com"], iframe[src*="recaptcha"], iframe[src*="hcaptcha"]').length ||
        /too many requests|rate limit|access denied|just a moment|verify you are human/i.test(document.title) ||
        seen(document, '[role="alert"], h1').some(n =>
          /too many requests|rate limit|access denied|verify you are human|captcha/i.test(n.innerText))) rejected("blocked");
    if (document.readyState !== "complete" || seen(document, '[role="dialog"], [aria-modal="true"]').length)
      rejected("not_ready");
    const charts = document.querySelectorAll('[aria-label^="Chart for "]');
    if (charts.length !== 1) rejected(charts.length ? "layout" : "not_ready");
    const chart = charts[0];
    if (!visible(chart)) rejected("not_ready");
    const label = chart.getAttribute("aria-label").trim();
    const match = /^Chart for ([A-Z]+:[A-Z]+),\s*([^,]+)$/.exec(label);
    if (!match) rejected("identity");
    const root = chart.closest(".chart-container") || chart.closest(".chart-markup-table") || chart;
    // TradingView can relabel the ETF canvas after feed discovery. Accept a
    // Cboe One alias only for the same ETF with its matching visible venue badge.
    const badges = seen(root,'button[aria-label]').map(n=>n.getAttribute("aria-label"));
    if (badges.some(text=>/data (?:is )?delayed|delayed data|disconnected|replay mode/i.test(text)))
      rejected("not_ready");
    const [venue, ticker] = request.symbol.split(":");
    const cboe = badges.some(text=>text.endsWith(venue+" by Cboe One"));
    if (match[1] !== request.symbol) {
      if (ticker==="SPX" || match[1]!=="BATS:"+ticker || !cboe) rejected("identity");
    } else if (cboe) rejected("not_ready");
    if (seen(root, '[aria-busy="true"], [role="progressbar"], .loading-indicator, [data-name="chart-loading"], [data-replay="true"], [data-delayed="true"], [data-stale="true"]').length ||
        root.matches('[aria-busy="true"],[data-replay="true"],[data-delayed="true"],[data-stale="true"]') ||
        seen(document, '[data-name="replay"][aria-pressed="true"], [data-name="replay-toolbar"]').length ||
        seen(root, '[role="status"], [data-name="legend-status"], [data-name="market-status-icon"]').some(n =>
          /loading|delayed|replay|stale|disconnected|no data|unavailable/i.test(
            [n.innerText,n.title,n.getAttribute("aria-label")].join(" ")))) rejected("not_ready");
    const current = resolution(match[2]);
    if (current !== request.interval) {
      if (allowSwitch && current) selectNative(request.interval);
      rejected("interval");
    }
    const panes = seen(root, ".chart-gui-wrapper");
    if (!panes.length) rejected("not_ready");
    const main = panes[0], r = main.getBoundingClientRect();
    if (!chart.contains(main) && !main.contains(chart)) rejected("layout");
    if (!inView(r) || r.width < 420 || r.height < 190 ||
        panes.slice(1).some(p => p.getBoundingClientRect().top < r.bottom-4)) rejected("layout");
    // Only the first price pane, its price scale and the time scale underneath it.
    const prices = seen(root, ".price-axis").filter(node => {
      const a = node.getBoundingClientRect();
      return inView(a) && a.width >= 20 && a.width <= 180 && near(a.top,r.top) && near(a.bottom,r.bottom) &&
        (near(a.left,r.right) || near(a.right,r.left));
    });
    const bottom = panes.at(-1).getBoundingClientRect().bottom;
    const times = seen(root, ".time-axis").filter(node => {
      const a = node.getBoundingClientRect();
      return inView(a) && a.height >= 12 && a.height <= 80 && near(a.left,r.left) &&
        near(a.right,r.right) && Math.abs(a.top-bottom) <= 10;
    });
    if (prices.length !== 1 || times.length !== 1) rejected("layout");
    const layers = [main, prices[0], times[0]].map(region => {
      const rect = region.getBoundingClientRect();
      // The public time axis wraps its two paint layers in a sizing div.
      const canvases = seen(region, region === times[0]
        ? ":scope > canvas, :scope > div > canvas" : ":scope > canvas");
      if (!canvases.length || canvases.length > 4 || canvases.some(c =>
        !c.width || !c.height || !aligned(rect,c.getBoundingClientRect()))) rejected("not_ready");
      return {region, rect, canvases};
    });
    return {chart, label, layers, source:match[1]};
  }

  // Require distributed ink rather than a uniform background, grid or spinner.
  function painted(context, box, kind) {
    const {max,min,abs,floor} = Math;
    const [x,y,w,h] = box.map(Math.round);
    if (w < 8 || h < 8) return false;
    const px = context.getImageData(x,y,w,h).data;
    const horizontal = new Set(), vertical = new Set();
    let count = 0;
    const edge = (a,b) => max(abs(px[a]-px[b]),abs(px[a+1]-px[b+1]),abs(px[a+2]-px[b+2])) > 37;
    for (let j=2; j<h-2; j++) for (let i=2; i<w-2; i++) {
      const p = 4*(j*w+i);
      if (!(edge(p,p-8) || edge(p,p+8)) || !(edge(p,p-w*8) || edge(p,p+w*8))) continue;
      if (!kind && max(px[p],px[p+1],px[p+2])-min(px[p],px[p+1],px[p+2]) < 35) continue;
      horizontal.add(floor(i*16/w));
      vertical.add(floor(j*16/h));
      count++;
      if (kind===0 && count>=50 && horizontal.size>=6 && vertical.size>=3) return true;
      if (kind!==0 && count>=18 && (kind===1 ? vertical : horizontal).size>=3) return true;
    }
    return false;
  }

  function render(layers) {
    const [pane,price,time] = layers.map(layer => layer.rect);
    const width = pane.width+price.width, height = pane.height+time.height;
    const out = document.createElement("canvas");
    out.width = 960; out.height = 540;
    const context = out.getContext("2d",{willReadFrequently:true});
    if (!context) rejected("unavailable");
    context.fillStyle = "#131722";
    context.fillRect(0,0,out.width,out.height);
    const scale = Math.min(out.width/width,out.height/height);
    const x = (out.width-width*scale)/2, y = (out.height-height*scale)/2;
    const left = Math.min(price.left,pane.left);
    for (const [kind,{canvases,rect}] of layers.entries()) {
      const box = [x+(rect.left-left)*scale, y+(kind===2 ? pane.height*scale : 0),
        rect.width*scale, rect.height*scale];
      for (const c of canvases) context.drawImage(c,...box);
      if (!painted(context,box,kind)) rejected("empty");
    }
    for (const quality of [.86,.74,.62,.5]) {
      const image = out.toDataURL("image/jpeg",quality);
      if (!image.startsWith("data:image/jpeg;base64,/9j/")) rejected("encode");
      if (image.length <= 23 + 4*Math.floor(220000/3)) return image;
    }
    rejected("too_large");
  }

  async function capture(request) {
    const before = inspect(request,true);
    await new Promise(resolve => setTimeout(resolve,1500));
    const after = inspect(request,false);
    if (before.chart !== after.chart || before.label !== after.label ||
      before.layers.some(({region,rect,canvases},i) => {
        const next = after.layers[i];
        return region !== next.region || !aligned(rect,next.rect) || canvases.length !== next.canvases.length ||
          canvases.some((c,j) => c !== next.canvases[j]);
      })) rejected("not_ready");
    const stamp = new Date();
    if (!dedicated(request,stamp)) rejected("invalid_request");
    const image = render(after.layers);
    return {ok:true, image, source:after.source, capturedAt:stamp.toISOString()};
  }

  let busy = false;
  chrome.runtime.onMessage.addListener((request,sender,reply) => {
    if (request?.type !== "QD_MORNING_CAPTURE") return;
    if (sender?.id !== chrome.runtime.id || sender.tab || (sender.url && sender.url !== chrome.runtime.getURL("background.js"))) {
      reply(error("invalid_request"));
      return;
    }
    if (busy) { reply(error("not_ready")); return; }
    busy = true;
    capture(request).catch(e => error(e instanceof CaptureError ? e.message :
      e?.name === "SecurityError" ? "tainted" : "unavailable"))
      .then(result => { busy=false; reply(result); });
    return true;
  });
})();
