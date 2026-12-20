# Quant Desk Topstep local conformance worker — T1/T2
Independent Windows install, preserving all previous QD/Vanquish environments. Python 3.10+ with the existing Quant Desk dependencies recommended; tested on Python 3.12. Never install dependencies globally or change the existing Python environment without Vu's permission.

This release has **no real ProjectX order mutation transport**. Practice order endpoints remain locked pending a verified Practice account, exact API/SignalR schema, market quote freshness, contract identity, and confirmation of protective-bracket settings in the actual platform. All eight orders in the simulator are fixtures, not real Practice orders. It is intentionally impossible for the research channel to trigger an order endpoint.

- Run Check.cmd or python -I Check.py to verify manifest and offline tests.
- Run Run-Simulation.cmd for fresh eight-case synthetic evidence.
- Run Run-Observer.cmd with Vu's private credentials (never paste them in chat). Official API is read-only. If market is closed or simulated account callback absent, preserve INCOMPLETE evidence.
- Run Run-Local-Strategies.cmd only after verified server bar timestamp semantics. It uses existing exact futures engine, not remote events. The local decisions are research only.
- Run Run-Research.cmd only when a distinct Futures Research relay is configured. The options Phase 8 relay is not compatible or permitted.
- Run Run-Practice.cmd to verify that execution is locked.
- Run Review.cmd. Do not return account identifiers/credentials or SQLite private files. Return sanitized Summary.json only.

The publisher/relay and optional Streamlit offline summary are development-branch components, not deployed. Program does not save credentials, change platform settings, modify account, or autostart. API key entry is done with getpass. Market/user hub subscriptions are fixed, read-only, and stop on errors.

Latency results are fixture processing measurements and do not measure real Topstep API acknowledgements or fills. The eight-case benchmark uses exact existing rule risk checks against synthetic quotes and a durable SQLite simulation. Comparison with Phase 4/5 browser benchmarks is not apples-to-apples.

Source revision (existing strategy, read-only observer and futures modules): a58b2b3373a4a1f94b59308a54ae93d7fdfe2f33.
