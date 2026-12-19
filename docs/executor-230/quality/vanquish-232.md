# Executor 2.3.2 · Vanquish multi-tab repair

## Status

The installed Windows build 2.3.1 stopped at Check site with an unverified chain symbol. Dot reported a visible SPY Add Symbol field and matching Underlying value, plus SPX and QQQ tabs. The latest sanitized observation identified two nested active markers, no role or aria-selected, a separate adaptive toolbar and one 18-row triplet. A blank Order Entry symbol field was also present.

The 2.3.1 reader required exact plain title text and a search field below the active tab’s closest legacy header. It missed the new arrangement and failed to check contradictory selection or label evidence in two other fixtures. The exact first failure from the installed 2.3.1 scan was not recoverable from its generic message.

## Contract

The new reader and Inspector verify a single visible chain and its owner. For the adaptive toolbar, both the active widget class and the nested active kit class must agree on one enabled tab. The inner marker must display the ticker itself. The caption must identify the exact ticker. Matching a field value alone cannot establish ownership. Explicit tab state, labels, panel links, Underlying and the scoped symbol field must agree. A hidden mirror can be ignored. A rendered duplicate outside the viewport is still ambiguous.

A failed modern widget blocks a fallback match from another grid. Standalone exact-symbol watchlists and prior supported layouts retain their own checks. SPX and SPXW require separate series evidence. The existing expiry, strike key, side, bid, ask, stability and freshness checks still apply. No order entry, account selection, quote clicks, routing, pairing, permissions, TradingView or paper worker changes are part of this repair.

## Verification boundary

The new tests execute packaged functions on intercepted synthetic documents. They cover the 13 earlier layouts and the adaptive structure supplied by Dot, including no ARIA, 18 rows per pane, inactive siblings, a blank ticket input, contradictory classes, the last tab selected, and a retained hidden chain. Layout and prices in the fixture are illustrative. Tests also check the actual panel controller with intercepted Chrome APIs, both directions of the SPX versus SPXW mismatch, collector privacy, switched markers and a conflicting watchlist. Independent test authoring and source review were used. No real website interaction was performed to generate these tests.

Signed-in verification remains open. Work could not read the attached Windows tab in this session. No update has been installed on the original PC. No real signal, native draft or order test was performed.

## Windows verification after a separately authorized upgrade

1. Leave the existing signed-in tab, account and One-Click settings alone. Confirm version 2.3.2, Observer and REAL ORDERS LOCKED in Executor.
2. Use Check site in Executor. Compare the selected ticker, exact expiration and strike in its picker with the existing visible chain. Read a call and put at that strike using only the extension controls. Compare both bid and ask at read time. The exchange timestamp remains unverified.
3. If a check stops, use the reason displayed on the panel. Save sanitized sample includes the first failed widget check in `groups[].widget.reason` for a rejected widget, with counts and status flags. No raw titles or element identifiers are exported. A successful sample can include public option quotes. Inspect locally before sharing.
4. Test other tickers separately when already displayed. No quote clicks or ticket changes are required. Do not infer SPXW from SPX.

For rollback, close the panel, restore the prior complete unpacked directory at its original path, reload the same extension entry and check the ID, version, Observer and order lock. See START_HERE.txt for details. The prior build retains the documented multi-tab issue.

## Reproducibility

| Artifact | SHA-256 |
| --- | --- |
| Original 2.3.1 ZIP | 36491fe4965abd5f212c1024a412cd5617efa31c780d13a5a78fcb1660d59d42 |
| Candidate 2.3.2 ZIP | 38b4cda7608d7ff9e8e74b3b059832c7721c07bca1a40a56bf6a184e87b713ee |
| Unpacked 2.3.2 Chrome smoke test digest | 19a6721508e31b1ab6cfa09c7bc8ce0348af8b25e1244c5cebf452aa280f5836 |

```sh
python -m pytest --noconftest -q tests/test_vanquish_multitab.py tests/test_vanquish_adaptive.py tests/test_vanquish_widget.py tests/test_executor_studio.py
node --test tests/dxtrade_observer.test.cjs tests/flow.test.cjs tests/ledger.test.cjs
python tests/executor_chromium_230.py
```
