# Executor 2.3.0 side panel

The operator should be able to make three decisions at a glance. Which mode is active? Which contract did Executor find? Is the result a local simulation or an observation of a website? Emergency stop and the external order lock stay in view while scrolling.

## First use and return visits

Open Executor beside the active tab. Start in Observer and use **Check site** on the Dashboard to request access to the selected website. Sign in on the site itself. Select an already visible contract to take a new observation. If the bid, ask or exact contract cannot be verified, stop and check the displayed chain. The Paper Mirror link jumps to the existing gateway controls. Website quote checks can run independently of pairing.

The six view buttons change the panel content. The mode selector separately determines which actions can run. Opening Demo testing or a saved workflow cannot switch modes. Saved profiles and workflows can be reviewed on return. Save edits before leaving the panel. Unsaved steps and live operations should never restart automatically.

| View | Main action | Expected result |
| --- | --- | --- |
| Dashboard | Check site | See the active platform, Paper Mirror status, current step, latest signal and any observed match, quote comparison or timing. |
| Profiles | Review a saved definition | See platform capabilities and saved selector versions. Choose Inspector mode to test a definition again. |
| Inspector | Inspect element | After Check site, hover over a supported Vanquish control for one second. Review the sanitized properties and test the selector before saving. Cancel ends the observation. |
| Workflows | Start recording | In Learning mode, explicitly record supported navigation. Pause or stop, review each step, name the workflow without private data, then save. |
| Demo testing | Test Buy Call | In Demo mode, use Local simulation for synthetic tests or select Vanquish to read an exact displayed option. Opt in separately to scroll an expanded series to the exact strike. MES and MNQ exercises remain local. |
| Diagnostics | Review recorded results | Distinguish paper observations from demos and local simulation. Export sanitized timing rows, clear history or remove profiles and workflows. |

## Safety and failure states

| Condition | Display and recovery |
| --- | --- |
| No signal or no samples | Keep the empty state explicit. Missing prices, timing and match data are unknown. |
| Site access denied, revoked or unsupported | Keep controls restricted. Check the active origin, return to Dashboard and use Check site if access is intended. Local simulation remains independent. |
| Signed out, session expired or incomplete chain | Ask the operator to verify sign-in and the chain on the website. A layout failure alone cannot diagnose authentication. |
| Gateway offline | Show disconnected state. Reconnect through the existing gateway controls. A local demo can still use synthetic values. |
| Inspection or recording in progress | Announce progress, expose Cancel or Pause and Stop, and keep the safety warning visible. Recording cannot prevent a user's own site actions. |
| Exact match, partial read or mismatch | Retain the signal limit. Keep visible bid and ask separate from the signal and mark missing exchange freshness unverified. Stop on uncertainty, including SPX versus SPXW. |
| Assisted execution | A separate opt-in allows a saved workflow to check fresh signals and scroll to an exact strike. All native editing and order submission remain manual. |
| Storage limit or concurrent edit | Show the failure. Remove an obsolete saved entry or reopen the latest revision before trying again. There is no billing or quota purchase flow. |
| Emergency lock | Stop active work, block queued actions, leave external routing locked and require **Return to Observer** for a deliberate reset. |

## Appearance and accessibility

The reference side panel is 355 CSS pixels wide. The layout uses a single content column, a three-column view switcher, two fields per row where space allows and wrapped values for long contracts or selectors. At 285 pixels and below, fields stack and the switcher uses two columns. At 610 pixels and above, the view switcher fits on one line. A larger window can accommodate the existing simulator and gateway.

| Token | Value |
| --- | --- |
| Surface and card | `#09121e` and `#101c2c` |
| Primary and secondary text | `#e9f2fb` and `#b3c6db` |
| Active, warning and error | `#74e1cc`, `#ffd28d` and `#ffbcb8` |
| Typography | System UI, 13 px base, 17 px section headings, 12 px labels and tabular figures |
| Spacing | 8 px groups, 6 px on narrow panels, 9–20 px outer padding |
| Keyboard focus | 2 px aqua outline with 2 px offset |

Use native buttons, labels, form controls and disclosures. Mark the selected view with pressed state, border, fill and an underline. Focus the named region on a view change. Keep disabled actions visibly distinct and announce results through status regions. Use explanatory text alongside color. The panel has no animation or remote assets.

Acceptance checks include single visible view, keyboard access to mode and emergency controls, no horizontal clipping of results, preserved warning text and visible lock recovery. The hover picker requires a pointing device. Keyboard-only page-element selection, screen-reader behavior, native Chrome side-panel docking, Windows scaling and signed-in Vanquish behavior need separate manual verification.
