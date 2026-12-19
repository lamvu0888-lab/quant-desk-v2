function ExecuteScript() {
    "use strict";
    // PAD "Run JavaScript function on web page" action body for the
    // isolated 2.4.0 idle fixture only. Never a signal, claim or input.
    if (window !== window.top || location.href !== "http://127.0.0.1:8775/") {
        return "STOP_TARGET";
    }
    if (document.title !== "Quant Desk | Isolated Bid Lab" ||
        document.hidden || !document.hasFocus()) return "STOP_WINDOW";

    const one = (selector) => {
        const nodes = document.querySelectorAll(selector);
        return nodes.length === 1 ? nodes[0] : null;
    };
    const visible = (el) => {
        if (!el || el.closest("[hidden],[inert],[aria-hidden=true]")) return false;
        const rect = el.getBoundingClientRect();
        const css = getComputedStyle(el);
        const x = rect.x + rect.width / 2;
        const y = rect.y + rect.height / 2;
        return rect.width > 0 && rect.height > 0 && css.visibility === "visible" &&
            css.display !== "none" && Number(css.opacity) > 0 &&
            document.elementFromPoint(x, y) === el;
    };
    const textIs = (selector, expected) => {
        const el = one(selector);
        return visible(el) && el.textContent.trim() === expected;
    };
    if (!textIs("header .pill", "MOCK ONLY") || !textIs("#status", "Local session") ||
        !textIs("#root", "SPY") || document.body.dataset.stage !== "idle" ||
        !textIs("#stage", "idle") || !textIs("#signal-id", "—") ||
        document.querySelector("dialog[open],[role=dialog],[aria-modal=true],form")) {
        return "STOP_CONTEXT";
    }
    const strict = one("#strict"), sw = one("#switch");
    if (![strict, sw].every(el => visible(el) && el.type === "checkbox" &&
        !el.disabled && !el.indeterminate) || !strict.checked || sw.checked ||
        one("#fault")?.value !== "none" || one("#behavior")?.value !== "SELL TO CLOSE") {
        return "STOP_GUARDS";
    }
    const fields = ["account","code","symbol","expiration","strike","option_type",
        "order_side","quantity","order_type","limit"];
    if (!one("#ticket") ||
        document.querySelectorAll("#ticket input,#ticket select,#ticket textarea,#ticket button").length !== fields.length ||
        !fields.every(name => {
            const input = one("#ticket input#" + name);
            return input && input.type === "text" && input.value === "" && !input.form &&
                (name === "limit" ? input.disabled : input.readOnly);
        })) return "STOP_TICKET";

    function matches(right, column, price) {
        const id = "SPY270115" + right + "00722000";
        const btn = one('#chain button[data-code="' + id + '"][data-column="bid"]');
        if (!visible(btn) || !btn.disabled || btn.dataset.target ||
            btn.type !== "button" || btn.getAttribute("aria-label") !== "Bid premium " + id ||
            btn.textContent.trim() !== price) return false;
        const tr = btn.closest("tr");
        const table = btn.closest("table");
        return table && tr && table.dataset.root === "SPY" &&
            table.dataset.expiry === "2027-01-15" &&
            table.caption?.textContent === "SPY  ·  2027-01-15" &&
            table.tHead?.rows[0]?.cells[column]?.textContent === (right === "C" ? "Call Bid" : "Put Bid") &&
            tr.dataset.key === "2027-01-15.722" && tr.dataset.strike === "722" &&
            tr.cells.length === 5 && tr.cells[2].textContent === "722" &&
            tr.cells[column] === btn.parentElement;
    }
    if (!matches("C", 0, "1.23") || !matches("P", 3, "2.07")) return "STOP_FIXTURE";
    return "MOCK_IDLE_READ_OK";
}
