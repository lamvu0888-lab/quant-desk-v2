# Executor 2.3.1 verification notes

## What changed

The active Vanquish tab can read “Option Chain” while the symbol appears separately in the widget toolbar and the Underlying table. The previous combined title lookup returned no root for that structure. A red test reproduced this in quote discovery and Inspector.

The reader and Inspector now agree on one visible active widget, its Add Symbol field and its rendered Underlying symbol. They reject a partial modern layout, a conflicting root, a hidden, busy or ambiguous region, and changed identity during a read. Legacy inline titles stay within the owning widget. The reader and locator reject displaced numeric strike keys even if all three panes share the same permutation. SPX by itself still cannot establish SPXW or an exact SPX series.

In the active toolbar, Learning can record a confirmed symbol as a verification step. It stores a variable and a sanitized descriptor. It does not type into the website on replay. A symbol change can arrive before the site confirms it. In that case no step is saved. Review recorded steps before saving.

## Original Windows Chrome on December 19, 2026 ET

Read-only page inspection found a detached toolbar and Underlying row for SPY. There were 30 rows in each of the calls, strike and puts tables with 5, 1 and 5 columns. All 30 row keys matched across panes and agreed with the strikes and alignment. Checks on the rendered headings and column geometry located these two displayed prices.

| Displayed contract | Bid | Ask |
| --- | ---: | ---: |
| SPY Dec 18, 2026 722 call | 5.27 | 5.49 |
| SPY Dec 18, 2026 722 put | 0.01 | 0.02 |

The series had expired. Exchange freshness was unverified. These checks inspected the DOM directly. The new build did not run in that signed-in panel. No live QQQ, SPX, SPXW, fresh Paper Mirror event, native draft or order lifecycle was tested. No tab reload, clicks, ticket edits or settings changes were needed.

## Reproduction and scope

- The sanitized fixture reuses only the observed structure and one pair of displayed prices. Other data is synthetic. Run the widget and panel tests with Playwright Chromium using the commands below.
- Exercise both rights, the QQQ fixture, independent SPX and SPXW series evidence, conflicting values, missing or duplicated evidence, hidden UI, switched nodes, changed keys, legacy layouts, saving a workflow and replay without website input.
- Review scope in separate passes for acquisition, recognition, signal handling, permissions and release. The manifest changes only its version. No broker, account or pairing configuration changes. The local diagnostic importer accepts both 2.3.0 and 2.3.1.
- The Chrome for Testing smoke job covers an unpacked extension in an isolated profile. Its file digest can be compared with the ZIP. It does not sign into Vanquish.
- For the signed-in check choose Demo mode, Dashboard, Check site and a visible contract in Executor. In Demo testing choose Vanquish, Use visible selection, then Custom Demo Signal. Compare the exact identifier, displayed prices and read time. Repeat with the other right on the same date and strike. Keep One-Click unchanged and avoid every quote and order control. If the widget differs, stop. The extension never types a ticker into Vanquish, prefills a native ticket or submits an order.

```sh
python -m pytest -q --noconftest tests/test_vanquish_widget.py tests/test_executor_studio.py -k widget
node --test tests/dxtrade_observer.test.cjs tests/flow.test.cjs tests/ledger.test.cjs
python tests/executor_chromium_230.py
```

## Release identity and rollback

| Item | SHA-256 |
| --- | --- |
| Previous 2.3.0 ZIP | 0786a42b505dd3477eefe8485a5e2841d83aa8e22ecec830b26670efdf181dea |
| 2.3.1 ZIP | 36491fe4965abd5f212c1024a412cd5617efa31c780d13a5a78fcb1660d59d42 |
| Unpacked files using the smoke test digest | 0f1c3e1b5014a492c3c4d3d8f1242fbcca21f5a4cf235da43fde7f5e9aca93e2 |

Back up the entire existing unpacked folder. Extract the update to that same path and reload the existing Executor entry. Verify the extension ID, version and REAL ORDERS LOCKED. For rollback restore the backup at the original path and reload the same entry. A temporary session can require private reconnection. Detailed steps are in START_HERE.txt.
