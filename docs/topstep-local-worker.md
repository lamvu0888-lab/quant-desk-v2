# Quant Desk Topstep worker (T1/T2 + T3 conformance client)

Scope: independent Windows worker, existing futures rule engine, read-only official ProjectX API, mock lifecycle, separate encrypted/signed research channel and sanitized optional offline dashboard.
No order endpoint is accessible. Existing Topstep observer remains unchanged. The live account response schema and OCO bracket mode must be verified in a selected Practice account before introducing a separate practice-mutation adapter. The published REST account schema does not guarantee a simulated field; the user hub documents it. Require the Practice label plus matching ID/name and affirmative simulated/canTrade hub data. A mere simulated flag is not enough because Combine/Express can also be simulated.
Local engine uses verified exact contracts and same strategy module, not options signals. Missing data, incomplete strategy inputs, gaps or stale quotes fail closed. Local history timestamp semantics must be verified prior to normalization. 15 existing research strategies are reused; blocked strategy inputs remain blocked.

## Isolated research channel (not deployed)
A separate instance of `python -m topstep_lab.research_cloud` may be provisioned after review. It requires dedicated SHA-256 hash env vars `QD_FUTURES_RESEARCH_WRITE_HASH`, `QD_FUTURES_RESEARCH_VIEW_HASH`, and PORT. Only use fresh separate 32-byte keys, never reuse Phase 8 or Vanquish credentials. Enable optional publisher by setting `QD_FUTURES_RESEARCH_EXPORT=1` and private `QD_FUTURES_RESEARCH_URL`, `QD_FUTURES_RESEARCH_WRITE`, `QD_FUTURES_RESEARCH_VIEW`. The read-only Windows observer uses the viewer key and publisher public key. Existing decisions at startup are seeded, not replayed; connect viewer before new sequence begins. Sequence gaps, connection loss, or altered frames stop the consumer; no automatic rejoin. Never publish executable orders or remotely influence the local execution loop. This branch leaves the option mirror and all production configuration unchanged.
The futures dashboard optionally displays a sanitized offline-only summary if QD_TOPSTEP_OFFLINE_REPORT points to a report. Keep Practice account telemetry private; no remote control or cloud order exposure. Live dashboard telemetry integration is deferred until private telemetry destination is verified.

## Reference documentation
https://help.topstep.com/en/articles/11187768-topstepx-api-access
https://gateway.docs.projectx.com/docs/getting-started/authenticate/authenticate-api-key/
https://gateway.docs.projectx.com/docs/api-reference/account/search-accounts/
https://gateway.docs.projectx.com/docs/realtime/
https://gateway.docs.projectx.com/docs/api-reference/market-data/search-contracts/
https://gateway.docs.projectx.com/docs/api-reference/market-data/retrieve-bars/
https://gateway.docs.projectx.com/docs/api-reference/order/order-place/

## Verification
Run `python -m pytest -q tests/test_topstep_local.py tests/test_topstep_readonly.py tests_futures_lab.py`.
Tests are offline/fixture based. No account accessed and no actual trade submitted.
