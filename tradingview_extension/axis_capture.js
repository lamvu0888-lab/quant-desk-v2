// Observe labels as the chart paints its visible price axis. This script runs
// in the page world so it can observe the chart's own canvas calls.
(() => {
  if(new URL(location.href).searchParams.get("qd_morning")==="1")return;
  const prototype = CanvasRenderingContext2D.prototype;
  const labels = new WeakMap();
  const eventName = "quant-desk-axis";
  const axis = canvas => canvas instanceof HTMLCanvasElement &&
    canvas.parentElement?.classList.contains("price-axis");

  function observe(method, callback) {
    const original = prototype[method];
    prototype[method] = function (...args) {
      const result = Reflect.apply(original, this, args);
      try { if (axis(this.canvas)) callback(this, args); } catch {}
      return result;
    };
  }

  observe("fillText", (ctx, [text, x, y]) => {
    if (typeof text !== "string" || text.length > 18 || !/[0-9]/.test(text)) return;
    const canvas = ctx.canvas;
    const transform = ctx.getTransform();
    if (transform.b || transform.c || transform.d <= 0) return;
    const center = y + (ctx.textBaseline === "middle" ? 0 :
      (parseFloat(ctx.font.match(/[\d.]+px/)?.[0]) || 12) *
      (ctx.textBaseline === "top" || ctx.textBaseline === "hanging" ? 0.5 : -0.34));
    const pixelY = transform.d * center + transform.f;
    if (!Number.isFinite(pixelY) || pixelY < 0 || pixelY > canvas.height) return;
    let frame = labels.get(canvas);
    if (!frame || frame.width !== canvas.width || frame.height !== canvas.height) {
      frame = {width:canvas.width, height:canvas.height, ticks:new Map()};
      labels.set(canvas, frame);
    }
    if (frame.ticks.size > 100) frame.ticks.clear();
    frame.ticks.set(Math.round(pixelY), {text, y:pixelY});
  });

  for (const method of ["clearRect", "fillRect"]) {
    observe(method, (ctx, [x, y, width, height]) => {
      const t = ctx.getTransform();
      if (y * t.d + t.f <= 1 && (y + height) * t.d + t.f >= ctx.canvas.height - 1 &&
          x * t.a + t.e <= 1 && (x + width) * t.a + t.e >= ctx.canvas.width - 1) {
        labels.delete(ctx.canvas);
      }
    });
  }

  document.addEventListener(eventName + "-read", event => {
    const canvas = event.target;
    if (!axis(canvas)) return;
    const frame = labels.get(canvas);
    if (!frame || frame.width !== canvas.width || frame.height !== canvas.height) return;
    canvas.dispatchEvent(new CustomEvent(eventName + "-result", {
      detail: JSON.stringify([...frame.ticks.values()])
    }));
  }, true);

  function timeReader() {
    const root = window.TradingViewApi;
    const active = root?._activeChartWidgetWV?.value?.();
    const api = root?.activeChart?.() ?? active;
    const resolution = String(api?.resolution?.() ?? active?.resolution?.() ?? "");
    const match = resolution.match(/^(\d+)(S)?$/i);
    if (!match || Number(match[1]) < 1) return null;
    const seconds = Number(match[1]) * (match[2] ? 1 : 60);
    const publicScale = api?.getTimeScale?.();
    if (typeof publicScale?.coordinateToTime === "function") {
      return {seconds, at: x => publicScale.coordinateToTime(x)};
    }
    const model = active?._chartWidget?.model?.();
    const scale = model?.timeScale?.() ?? model?.model?.()?.timeScale?.();
    if (typeof scale?.coordinateToIndex !== "function") return null;
    if (typeof scale.indexToTimePoint === "function") {
      return {seconds, at: x => scale.indexToTimePoint(scale.coordinateToIndex(x))};
    }
    const bars = model?.mainSeries?.()?.bars?.();
    if (typeof bars?.valueAt === "function") {
      return {seconds, at: x => bars.valueAt(scale.coordinateToIndex(x))?.[0]};
    }
    return null;
  }

  function unixTime(value) {
    const raw = typeof value === "number" ? value : value?.timestamp ?? value?.time;
    if (!Number.isFinite(raw) || raw <= 0) return null;
    return raw > 1e12 ? raw / 1000 : raw;
  }

  document.addEventListener("quant-desk-time-read", event => {
    const pane = event.target;
    if (!pane?.classList?.contains("chart-gui-wrapper") ||
        document.querySelectorAll('[aria-label^="Chart for "]').length !== 1) return;
    try {
      const reader = timeReader();
      const width = Math.floor(pane.getBoundingClientRect().width);
      if (!reader || width < 1 || width > 10000) return;
      const bars = [];
      let previous = null;
      for (let x = 0; x < width; x++) {
        const stamp = unixTime(reader.at(x));
        if (stamp === null) continue;
        if (previous && previous[0] === stamp) previous[2] = x;
        else {
          if (previous && stamp < previous[0]) return;
          previous = [stamp,x,x];
          bars.push(previous);
        }
      }
      if (bars.length) pane.dispatchEvent(new CustomEvent("quant-desk-time-result", {
        detail:JSON.stringify({bars,seconds:reader.seconds})
      }));
    } catch {}
  }, true);
})();
