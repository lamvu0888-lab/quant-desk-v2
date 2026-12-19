# Test evidence and unperformed checks

Local Linux, Chromium headless shell 158.0.8127.0. Test logs and per-trial measurements are attached in the review kit. Each count is its own cohort. Repeated canaries, independent review tests and exploratory attempts are excluded from totals.

| Scope | Evidence |
|---|---|
| JavaScript | 87 passed. Includes the prior domain, quote and ledger tests and 30 new Observer projection cases. |
| Python | 161 passed. Includes 60 protocol tests, 73 isolated terminal tests, 23 panel tests, four loopback integration tests and one local learning import. A third-party pytest deprecation warning remains. |
| Classic regressions | Separate review ran 33 original Studio and Bid/Ask cases successfully against the updated interface. |
| End-to-end component tests | Synthetic SPXW put through the original ledger, mapper, framed companion process, authenticated local server, exact browser input and independent readback reached the requested limit. The terminal’s hypothetical Buy response was explicitly selected before the test. A conflicting side blocked editing. Emergency stop between Bid and edit cleared the lease and disabled the input. Wrong origins, keys, paths, content types and stale sessions were rejected. |
| Benchmarks | 1,200 A segment trials, 400 B proxy and 400 C proxy trials. See the performance report for boundaries. |
| Chrome extension installation | Unverified. The available headless shell did not register the extension worker. Tests used bundle scripts, intercepted documents and mocked Chrome APIs. |
| Windows, physical input and operator testing | No Windows session, PAD flow execution, real extension installation, authentic post-update signal, cloud write or hardware behavior was observed. |

The negative suite covers hidden and replaced controls, duplicate strikes, virtual rows, SPX/SPXW confusion, incorrect terms, old IDs, focus loss, disabled inputs, emergency lock, order type, moving prices and unexpected popups. The only mock lifecycle counter is intentionally exercised in an isolated idle-only test. No workflow can increment that counter. No test includes a broker order target.

## Reproduce in a clean local test checkout

Use a supported Python 3.11+ interpreter, pytest, Playwright with Chromium, psutil and Node 22+. For the one importer test also provide a full Quant Desk checkout with its Python dependencies on PYTHONPATH. Supply QD_CHROMIUM_PATH only to select an installed compatible Chromium binary. Use port 8775 exclusively. Keep production closed. Run from the extracted kit root.

```powershell
node --test tests/flow.test.cjs tests/ledger.test.cjs tests/dxtrade_observer.test.cjs tests/paper.cjs
python -m pytest -q tests --ignore=tests/test_learning_import.py
python -m pytest -q tests/test_learning_import.py
python tests/baseline.py --inputs inputs
python tests/bench.py --warm 300 --cold 100
python tests/report.py
```

The benchmark commands deliberately replace output files. Use a fresh copy. The inputs folder in the kit is for baseline reproduction only. The gateway and user accounts are not required. Dates are fixed historical fixtures. After the January 2027 test expiries the current-clock host will reject these cases. Use newly dated synthetic fixtures for future runs without removing expiry validation.

## Repairs during verification

A port reuse failure on Linux was resolved with test-platform socket reuse. Windows keeps exclusive binding. A test initially tried to evaluate a wait expression blocked by the mock page's CSP. It now waits for an observed DOM state without weakening CSP. The learning fixture renewed the mock heartbeat after cold imports. An independent review identified missing per-signal result binding, ambiguity around imported statistics and launcher handling of the optional parent handle. The candidate corrects all three. See the independent report and panel tests.
