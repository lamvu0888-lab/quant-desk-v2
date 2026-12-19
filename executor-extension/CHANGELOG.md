# Executor 2.4.0 · 2026-12-19 · Experimental PAD lab

- Adds the compact default mock lab. Original tools remain accessible through Executor tools.
- Adds optional Native Messaging with an installed per-user test host. No trading host access was added. The Windows bridge requires its own setup and validation.
- Adds one-shot synthetic and Observer projection gates, explicit terminal readback, isolated result charts and an emergency stop. The previous website readers, session connection, worker, rules and route locks remain in place.
- The separate mock opens one contract. It stops on unknown state, mismatch or missing input evidence. A submission is outside every lab workflow. No Windows deployment is implied.

# Executor 2.3.3 · 2026-12-19 · Test candidate

- Adds Test Bid and Test Ask for a selected option. The demo reads a quote for the exact contract and preserves the user-entered limit. The two price buttons in the result rerun a read with the displayed terms.
- The side panel reports whether the chosen price button is separately visible. The spread button and ticket diagnostics describe the layout only. One-Click Trading cannot be verified from styling alone.
- Website ticket editing and order submission remain disabled. Pairing, external routing locks and Chrome permissions are unchanged.
- Diagnostic exports use version 2.3.3. The matching optional importer update is provided in the review materials. Older importers may reject that version.

# Executor 2.3.2 · 2026-12-19

- Supports the adaptive chain toolbar with no ARIA selection. Both the outer widget and inner tab kit markers must be unique and nested. The active ticker, chain field and Underlying row must agree. The Order Entry symbol field is excluded.
- Verifies matching ticker captions and nested sibling headers on the multi-tab Vanquish layout. A sibling header requires a shared owner, a selected tab and corroborating ticker evidence.
- Stops on conflicting tab selection, labels, panel links, duplicated elements, obstruction or changed identity. A rejected widget blocks fallback to other grids. A standalone watchlist still works.
- Check site identifies which widget check failed. Save sanitized sample adds counts, status flags and a fixed reason without collecting raw tab labels or DOM identifiers.
- Keeps the existing permissions, pairing, Observer behavior and manual ticket boundary. The original Windows session still needs a signed-in check.

# Executor 2.3.1 · 2026-12-19

- Matches the Vanquish layout with a separate symbol box and Underlying table. Both must name the same root inside one active Option Chain widget. A conflicting or changing widget blocks the scan.
- Keeps legacy inline titles within their widget. Rejects displaced strike IDs in the reader and strike locator. SPX and SPXW still require separate series evidence.
- Lets Inspector recognize the confirmed symbol field. Learning records a verification step and never retypes a symbol into Vanquish.
- Preserves the 2.3.0 permissions, manual order boundary and pairing flow. Diagnostics remain readable by the updated offline importer.

# Executor 2.3.0 · 2026-12-19

- Adds Dashboard, Profiles, Inspector, Workflows, Demo testing and Diagnostics to the existing panel. The gateway and website mode selectors are separate.
- Adds user-started inspection and recording on the Vanquish origin. Sanitized profiles and workflows are versioned locally. Exact-strike scrolling requires explicit consent. Unverified controls stop replay.
- Adds nine demo actions. Only the isolated local adapter can change synthetic fields or complete a synthetic lifecycle. Vanquish still requires manual ticket entry and final confirmation.
- Adds durable first results, timing breakdowns, duplicate protection, Emergency Stop and explicit diagnostic export. Reconnection starts with a historical baseline.
- Preserves the 2.2.1 quote scanner, demo exercises, assisted copy card, follow controls, pairing protocol and Tradovate diagnostics. Private browsing is disabled. No new permissions or external services.

See START_HERE.txt for installation, verification and rollback.
