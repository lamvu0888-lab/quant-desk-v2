# Experimental architecture

The existing vanilla Manifest V3 side panel and authenticated worker remain the trusted Chrome boundary. The update has no framework runtime, cloud service or new website grant. A new initial view reduces the visible controls. Incompatible environments can continue using the original controls. The universal engine still has no signing or external order path.

```mermaid
flowchart TD
    J[Private paper journal] -->|Original projection| G[Paired local gateway]
    G -->|Authenticated Observer frames| W[Existing Executor worker and ledger]
    W -->|One new reservation| M[Hybrid panel]
    D[Explicit demo] --> M
    D --> A[Original in-memory baseline]
    M -->|C · optional Chrome Native Messaging| H[Windows companion]
    B[B · local fixture publisher] --> H
    H -->|Single expiring lease| P[Locally started attended PAD loop]
    H -->|Separate local session| T[Isolated browser fixture]
    P -->|Exact Bid then limit and Tab| T
    T -->|Typed DOM evidence| H
    P -->|Independent field readback| H
    H -->|Result| M
    H --> L[Private SQLite]
    L -->|Opt-in export| R[Offline research importer]
```

**A** preserves the original 2.3.3 fallback and baseline. Its draft, read-only quote reader and standalone Bid rehearsal have separate endpoints. No new broker privileges exist.

**B** is an independent local, attended HTTP polling exercise with fixtures. There is no documented authenticated HTTP subscription in the examined Quant Desk gateway. Its authenticated WebSocket supports one paired client. The local B producer uses the same strict projection schema and companion. It does not connect to the upstream journal, export a pairing secret or pretend to be a second authenticated client. Adding a supported read-only signal interface would require a separate gateway change.

**C** consumes only new validated frames in the existing Observer. The side panel must stay open. Connectors request the optional nativeMessaging capability only from the connect gesture. The native host registers exactly one Chrome extension origin in the current user registry. Chrome starts it on a port and stops it on disconnect. No new native process per signal. Tightly scoped HTTP serves only the original synthetic terminal and PAD flow on a fixed IPv4 loopback port. No arbitrary paths, macros, selector instructions or order operations cross the channel.

**Design decision.** Native Messaging confines the Chrome-to-host bridge to the registered origin without adding any broad local host permissions. PAD still needs a supported interface. A session-authenticated HTTP service supports one-time leases and verified results using desktop actions. Atomic files are used only for the rotating private PAD session key. File queues require additional ownership, crash cleanup, partial-write protection and polling. A remote service, a permanent local automation listener or a global keyboard driver would add unnecessary reach. The actual local HTTP and stdio transports were exercised on Linux. Registration and PAD remain Windows gates.

**Deployment units.** The extension, source-only companion and locally authored attended flow are independent. A clean dedicated test Chrome profile isolates settings and permissions from the production profile. Classic extension storage remains in the original profile. Never copy its pairing state. Cloud deployment and unattended execution are outside this experiment.
