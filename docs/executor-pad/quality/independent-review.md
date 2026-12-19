# Independent review of the attended mock candidate

December 19, 2026 ET • Development review • Windows acceptance pending

This review covered the proposed Executor 2.4.0 overlay, Python companion, isolated web page and attended designer guide. I examined the source and used in-memory fixtures. I did not bind the HTTP port, contact a broker, access an account, install software, execute a Windows flow or authorize a deployment.

## Findings and corrections

| Priority | Finding at first review | Disposition in reviewed revision |
|---|---|---|
| High for evidence integrity | In the original panel receiver a successful paper result was compared by contract and price without checking its signal identity. Two signals can share those fields. | The receiver now compares the worker ledger digest prefix or demo ID, requires mode C and rejects sequence gaps. An independent message fixture rejected a wrong ID and a wrong mode, and accepted the matching C result. |
| Medium | Imported rows could replace the latest verified run in the display. | The importer marks comparison rows, the latest outcome and verified fields filter imported rows out, and export excludes them. Imported data remains visible in aggregate charts. Use a new session without imports for acceptance measurements. |
| Medium | The Windows launcher passed an empty second argument if Chrome supplied no parent window. The host rejects that argument. | The revised launcher branches on presence of the optional argument. This was checked in source only. Confirm path quoting, origin and startup on Windows. |

## Independent checks

- The Manifest V3 checker returned zero errors and zero warnings. Its results cover static heuristics. The only added manifest capability is optional Native Messaging. No new trading host grants, automatic injection or broad website access appeared in the diff.
- The Python validator rejected 13 malformed fixtures spanning identity, right, expiry, unsupported market type, type-confused quantity, price precision, empty strategy, environment, extra routing field, crossed quote, expiration and invalid timestamps. The parser rejected four malformed frames and a valid frame round-tripped.
- An in-memory SQLite exercise rejected a duplicate ID, offered a single claim, refused a wrong lease and a premature finish, and left no active work after a stop.
- Only the local mock receives native-bridge data. The HTTP server binds to IPv4 loopback, checks Host, limits paths, separates browser and PAD bearer credentials, checks Origin and forbids framing and forms. No external recipient or executable command is selected by a signal.
- The strict terminal compares an exact option code with root, expiry, strike, right and column, verifies the actual side before editing and checks the final ticket. The host requires the terminal event record and a second readback. Browser stage “verified” means browser readback only. Require a correlated completed host result and a successful flow result before counting the case.

## Remaining gates

1. **Windows and Chrome.** Test the current-user host registration, ID matching, permission denial and revocation, dedicated foreground Chrome profile, dynamic selector availability and key handling. PAD's physical input can outlive a stop request already in transit. Test the independent PAD hotkey before the first canary. Keep unrelated applications, sensitive fields and every trading tab closed. Stop on a focus or identity change.
2. **Local trust.** The session keys rely on a trusted Windows user and a private local application-data folder. A same-user process with filesystem access falls outside this isolation model. Avoid shared folders and cloud-synced copies. Discard raw logs containing keys or leases. The local hostname and a trusted browser event alone do not establish physical input by PAD.
3. **Signal scope.** The supplied direct polling mode consumes fixtures. The paper feed projects limit entries and market closes. Market exits do not become limit orders. A Sell-producing Bid must stop a Buy signal. The successful synthetic one-contract Sell case cannot establish success on an actual paper event. Keep mock, paper, proxy and Windows data separate.
4. **Acceptance.** Physical click and typing, Windows account licensing, original PC attachment, all three full latency paths and server receipt remain unverified in this review. No result here authorizes native Vanquish writes or real or funded routing.

## Source identification

These SHA-256 prefixes identify the source snapshot independently reviewed after corrections. Use the release checksums to verify final artifacts. Newer changes need their own relevant tests.

| File | SHA-256 prefix |
|---|---|
| executor-extension/manifest.json | 310b7409c16ba16c |
| executor-extension/pad.js | b42d0745fb0f6ef3 |
| executor-extension/pad-ui.js | 490746c1242226ff |
| executor-extension/pad-intent.js | e9b717d4f089361d |
| companion/core.py | 44af0bb767894645 |
| companion/host.py | cd97f058aee68c1d |
| companion/register.py | 5a7efc6be726a330 |
| companion/static/terminal.js | 54f5c7ac79e27d3e |
| companion/static/bridge.js | 100ec91defe5721b |
