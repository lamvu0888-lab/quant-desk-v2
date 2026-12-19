# Executor 2.3.0 frontend handoff

The side panel uses packaged HTML, CSS and JavaScript. The files are in `executor-extension/`. Open `index.html` through the extension in an isolated authorized test profile. The controller requires an extension origin. Opening an ordinary web page does not exercise the new views.

## UI contracts

- `style.css` retains the terminal and quote display. `studio.css` follows it and provides responsive layouts, focus styles, mode controls, step editor styles and long-value wrapping. Neither stylesheet is injected into Vanquish. The brand and lock icons use local inline SVG. No inline script, third-party stylesheet or downloaded font is needed.
- Keep the original script order through `ui.js`, then load `flow.js`, `inspect.js` and `studio.js`. The legacy gateway still owns the first `nav`, the `mode` select and the simulator account controls. The new workflow selector uses `qd-mode`. Keep the two modes independent. `qd-lock` retains the gateway stop marker.
- Extension-only controls carry the `qd-studio` class and start hidden. The original Dashboard remains visible independently. Use `[data-view]` buttons with `aria-pressed` and `aria-controls` linked to the corresponding `[data-pane]` regions. Show one region at a time. Focus its heading region, scroll to the top and announce the current mode or error with `qd-status`.
- `qd-summary` and `qd-metrics` use `qd-stat` rows containing a short label and a value. `qd-item` groups saved definitions, results or suggestions. `qd-row` groups a radio selector, step settings in a disclosure, branch choices and reorder controls. Render untrusted values as text. Use `qd-bad` and `qd-good` only alongside explicit status text.
- `qd-workflow-auto` is in **Dashboard → Assisted workflows**. `qd-reveal` is under **Demo testing → Test environment**. Both start unchecked. A site scroll requires an eligible environment and an exact verified series. Native order-entry controls remain unavailable. The earlier Dashboard demo alert controls still exercise the visible quote reader separately.
- The Paper Mirror link targets `qd-gateway` and preserves keyboard focus order into the existing pairing controls. Keep simulator keys and account labels out of workflow names, element profiles and diagnostic exports. The new UI contains no credential field.

## QA evidence and repeat checks

The layout check used Chromium 158.0.8127.0 headless with a synthetic, offline DOM and the two packaged stylesheets. It substituted representative summary, step, selector and timing data. It did not access any website. Before the change the baseline had no six-view navigation. After the change the structural check retained all 90 original IDs, verified unique IDs, matched the six view buttons to their regions and found nine demo actions. Script order and the absence of inline handlers were checked.

| Check | Outcome |
| --- | --- |
| Six views at 240, 280, 300, 320, 355, 420, 620 and 960 CSS px | 48 normal layouts and 48 simulated emergency-lock layouts passed without page-level horizontal overflow. Header remained pinned after scrolling. |
| Keyboard order | Tab reached mode, emergency stop, all six view buttons, then Paper Mirror. Enter moved to the gateway. The next Tab reached its paired input. Focus outline measured 2 px. |
| Keyboard demo | A separate intercepted page ran the packaged workflow, inspector and panel scripts with synthetic Chrome storage and ledger replies. Keyboard navigation selected Demo and Test Buy Call, returned a synthetic SPY quote, confirmed that local lifecycle remained disabled, applied emergency lock, returned to Observer and showed a timing result in Diagnostics. |
| Demo controls | The same synthetic harness exercised all nine local demo actions, including replay. The Vanquish scroll option started unchecked and cleared on switching back to local. Six views at eight widths fit with demo history and again under lock. No native website controls were exercised. |
| Step editor | With the same synthetic APIs, a three-step workflow was built and saved. A forward branch exposed separate destinations for match and mismatch. The expanded editor fit all eight tested widths. |
| Narrow screenshots | Reviewed synthetic Dashboard, Inspector, Workflows and Demo testing views. Adjusted the header to keep the selected mode legible and the emergency button visible. |

For controller and domain coverage, run `python -m pytest -q tests/test_executor_studio.py tests/test_vanquish_demo.py` and `node --test tests/flow.test.cjs` from the repository root with the project test dependencies. For a real extension-origin test, use `python tests/executor_chromium_230.py` in a compatible test environment. These are independent checks. The layout fixture cannot certify Chrome installation, toolbar behavior, a live Vanquish session or an order path.

On the target Windows system, inspect keyboard navigation in the docked panel, focus after view changes, zoom, high contrast, assistive technology announcements and denial of optional site access. Use only synthetic local signals or authorized read-only checks. Capture no real account labels or site images.
