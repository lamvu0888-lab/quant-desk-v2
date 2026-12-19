# Dot handoff • Quant Desk Executor 2.4.0

**Windows installation and PAD behavior are pending.** The kit is a review candidate. The existing 2.3.3 production folder, pairing and Chrome profile must stay intact. This test runs in a dedicated local Windows session with all brokerage sites closed. Never point a PAD action at Vanquish. No cloud flow, always-on service, machine registration, paid trial or purchase is needed for this design.

## Authorization and prerequisites

1. Dot should confirm the original Windows machine, its version and architecture, locally available Chrome, Python and Power Automate for desktop versions, and whether desktop control and installer access are available. Report the precise missing capability if any. Ask Vu locally before installing the companion, permitting Native Messaging or installing software. Vu handles sign-in and any OS prompt. Do not request passwords, account numbers, keys, codes or screenshots.
2. Check Windows Settings → Apps first. If PAD is already installed, use that installation. If absent and Vu approves, use the [Microsoft Store option](https://learn.microsoft.com/en-us/power-automate/desktop-flows/install) as a standard user. Avoid a second MSI installation. The Store version does not require machine runtime for this experiment. If personal or organizational policy blocks an action or asks for payment, stop and record the specific message with private data removed.
3. Confirm a trusted local Python 3.11 or later is available. The companion uses only the standard library. Use a local non-synced ASCII path on the user’s PC, for example a new folder under the user's local application data. Do not use Downloads as the permanent installation location. Close all broker windows, unrelated profiles and applications with sensitive inputs. Use standard privileges and an unlocked keyboard and display. Check the PAD immediate-stop hotkey on an idle test loop first.

## Files and configuration

Use the individual extension and companion ZIPs listed in the checksum file. The larger review kit also contains their source, original inputs, results, detailed PAD designer instructions and offline tests. Never load the test suite, the companion, the review kit or the rollback ZIP as a Chrome extension. Save packages together and in that directory run these PowerShell checks. Stop on any mismatch.

```powershell
Get-FileHash .\Quant_Desk_Executor_2.4.0_PAD_Lab.zip -Algorithm SHA256
Get-FileHash .\Quant_Desk_PAD_Companion_2.4.0.zip -Algorithm SHA256
Get-FileHash .\Quant_Desk_PAD_Review_2.4.0.zip -Algorithm SHA256
python --version
$lab = Join-Path $env:LOCALAPPDATA 'QD-PAD-Test-240'
if (Test-Path $lab) { throw 'Choose a new test directory' }
Expand-Archive .\Quant_Desk_Executor_2.4.0_PAD_Lab.zip -DestinationPath "$lab\extension"
Expand-Archive .\Quant_Desk_PAD_Companion_2.4.0.zip -DestinationPath "$lab\companion"
Expand-Archive .\Quant_Desk_PAD_Review_2.4.0.zip -DestinationPath "$lab\review"
```

1. In a new dedicated Chrome test profile, enable the official Microsoft Power Automate extension from the PAD designer's Tools menu. Verify it is active in this profile. Do not transfer profile data, grant brokerage site permissions to Executor or change the primary profile. In chrome://extensions enable Developer mode only for the isolated profile as permitted. Choose **Load unpacked** → the extracted extension folder containing manifest.json. Verify **Quant Desk Executor • PAD Lab**, 2.4.0 and **REAL ORDERS LOCKED**. If the candidate fails, stop here.
2. Review the Python sources. The registration script requires the test extension’s exact 32-character ID from this profile. It writes a current-user host record, a launcher and a host manifest in the extracted companion directory. It refuses to replace an existing record. No admin rights, scheduled task, background service or dependencies are required. In the same PowerShell session run the following after approval.

```powershell
Set-Location "$lab\companion"
$testId = Read-Host 'Test extension ID shown in chrome://extensions'
python .\register.py $testId
```

3. Open the Executor side panel in the same test profile. Click **Connect companion**, review Chrome’s request to communicate with native apps and approve only for this reviewed test build if Vu agrees. Choose **Open mock terminal** once. Expect one tab titled **Quant Desk | Isolated Bid Lab**, exact local origin and path `http://127.0.0.1:8775/`, no remaining fragment, and **MOCK ONLY**. Disconnect if the binding, title, path or number of tabs is wrong. No live page should be visible. The terminal connection can be ready before the PAD poller is ready.
4. Build the attended flow using **review/docs/PAD-flow.md**. It is a reproducible designer guide, not an importable desktop binary. Capture the idle base controls as described in the guide. Verify the additional constraints during a read-only dry run. Never record against a broker. Require unambiguous custom selector validation and an independent foreground check before each input. PAD must use the loopback URL directly without a proxy or redirects. Keep secrets out of the flow definition and diagnostics. The per-session key file is read by PAD locally. It is never copied to chat. Host restart rotates that key.
5. Run the PAD desktop flow from the console in the foreground. Keep a strict cap on time and number of iterations. Verify Chrome, companion, terminal and poller readiness. A recent poll proves transport activity only. It does not certify physical input, platform identity or a real trading account. Close anything that might steal focus. A side panel can draw focus away from Chrome content. Before a claim, the operator can focus the blank header of the **isolated mock**. Never focus an order, price or account control as a shortcut. The host leaves the job pending until the page has focus or the signal expires.
6. In Hybrid lab select **Run one demo** using the initial SPY Jan 15 2027 722 call, Sell to Close, one contract, Limit 1.20. Expect an initial synthetic 1.23 Bid, a 1.20 final text value, exact account and contract readback, trusted pointer and input evidence, a completed host result, a matching panel result and zero unintended submissions. A browser-only match is provisional. Stop on any uncertainty. Review the draft before a deliberate reset. Never send.
7. For a separate Buy to Open case keep the independent mock Bid on Sell to Close. Require SIDE_MISMATCH before any price edit. Test all four roots, duplicate strikes in different expiries, the other option side, pending and completed duplicates, stale signals, obscured and replaced rows, occupied ticket, disabled input, focus loss, one-click on or unknown, market ticket, wrong price and emergency lock. Switch to a hypothetical Buy-producing fixture only before a new demo and label it synthetic. The mock starts with one contract. Quantity two is a rejection case. An unchanged bid and desired limit block strict change verification. Never use Enter or force a second action.
8. After the successful canary and negatives, use the matrix in the guide for supervised timing. The current release requires deliberate reset between drafts. Do not add autonomous clearing to speed up the run. Keep confirmation out of the measured interval. Record 100–300 warm runs per viable path and cold starts separately. B is a local fixture only. End C and disconnect before B. Start B only in a dedicated session where the default browser is already the isolated profile. Record actual poll spacing and CPU and memory for Chrome, PAD and Python. Stop each batch at the first unexpected effect.
9. Optional later Observer check, only with Vu present. Use **Executor tools** in the test profile and the existing privately paired Paper Mirror in Observer. Do not disconnect an active production session or share pairing information. Do not run the classic Follow workflow at the same time. Select one active mock target and return to Hybrid lab. **Use next paper signal** reserves one new eligible event. Do not replay an old event. If no fresh event occurs report zero observed. The original short expiry applies. A Buy signal facing a Sell draft must stop. The legacy exit market order is unsupported by the Limit workflow.

## Evidence to return

Stop the flow and disconnect before exporting. Use a new directory for each export.

```powershell
Set-Location "$lab\companion"
python .\collect.py "$lab\evidence-001"
```

Use the lab panel’s Export log before closing the panel if T11 is needed. The companion’s SQLite journal is independent. Keep raw output private. Return a sanitized summary for each mode with Windows/Chrome/PAD versions, actual physical vs emulated method, trial counts, exact-match counts, no-edit stops, failures, duplicates, unintended submissions, requests, CPU, memory, timing percentiles, clock uncertainty, unsupported steps and the exact sanitized blocker. No identifying details or session information. A real server receipt remains unmeasured. See review/docs/implementation/backend-handoff.md for the opt-in local learning export.

## Stopping and rollback

Use PAD’s independent stop hotkey first for any unsafe input. Lock Executor, end the desktop flow and disconnect the companion. A stop cannot recall Windows events already queued. Do not resume an unknown action. Close the local tab. In the same folder that performed registration run the following.

```powershell
Set-Location "$lab\companion"
python .\register.py --remove
```

Remove only the experimental unpacked extension from the test profile. Retain the primary 2.3.3 profile and folders unchanged. Verify the primary version and locks. The review kit contains the original 2.3.3 ZIP if its files must be restored to the original path. Never overwrite a working copy. The private local evidence folder %LOCALAPPDATA%\QuantDeskPAD is retained. No change to the Paper Mirror gateway, Chrome production profile, Render or PostgreSQL is required.

## Troubleshooting

| Symptom | Safe check |
|---|---|
| Companion unavailable | Check exact test profile ID, optional permission, host manifest, Python path and current-user registration. Windows policy may prevent native messaging or Python. Do not bypass policy. |
| Terminal offline | Check for another local session using port 8775. Close only your test session. Never change the binding to a network interface. Reopen the terminal from the panel after reconnecting. |
| PAD offline, HTTP 403 or lease error | Stop the flow. Confirm local key rotation, exact URL, no redirects or proxy and correct JSON header. Never paste the key. A consumed or stale lease needs a fresh test. |
| No action or blocked click | Check one empty visible ticket, exact foreground title and URL, single matching selector, machine-readable off, input availability, expiry and overlays. Missing proof means stop. |
| Browser matched but no panel success | Review the independent input strings, the lease, trusted event sequence and final response. Do not repeat a click, switch side, try Ask or use a hotkey to submit. |
| Controller cannot reach Windows | Report missing desktop control or OS permission. Vu can complete the same steps locally. Browser-only access cannot register a host, start PAD or prove a physical mouse event. |
