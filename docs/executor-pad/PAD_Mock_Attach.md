# First read-only PAD check

Use the separate Executor 2.4.0 test profile, with only its isolated mock terminal open. Leave the working launcher and registration in place. Do not reconnect a brokerage account, arm a signal, start the polling flow, select any quote or touch an order control. This check has no input or submission step.

## What is available

The [Microsoft-supported copy route](https://learn.microsoft.com/en-us/power-automate/desktop-flows/how-to/share-export-desktop-flows) works one subflow at a time. In a trusted source flow, select the actions inside the subflow on the designer canvas and copy them. Save the copied block unchanged as plain text. In the receiving classic designer, open the corresponding subflow and paste that block onto the canvas. Create the named subflows before copying Main if Main calls them. Match [designer versions](https://learn.microsoft.com/en-us/power-automate/desktop-flows/designer-workspace). Review every action before running. Copied blocks can contain parameters, stored UI elements and images. Do not copy secrets, session links, account information or unrelated screen data.

This is local attended authoring without a cloud trigger or paid solution import. Personal accounts can still store their flow definitions in OneDrive. No PAD-generated action blocks were in the release archives. A blank flow therefore requires a first local setup. The companion/templates/QD_Mock_ReadOnly.js file on the lab branch contains the text of one JavaScript action. The handoff copy QD_Mock_ReadOnly.txt contains the same function. It is not a complete desktop flow or Designer clipboard block. Do not paste the guide or JavaScript onto the action canvas.

## Minimum check on the test PC

1. Keep only the **Quant Desk | Isolated Bid Lab** tab open in the test Chrome profile. Check that the address is exactly `http://127.0.0.1:8775/` without a fragment, the header says **MOCK ONLY** and **Local session**, and the page is idle. It must have a blank mock ticket, initial SPY fixture, strict input checked and one-click simulation unchecked. Do not change any trading settings. The poller can remain offline.
2. In the blank classic flow, the operator can make the initial selection directly on Windows if remote inputs are unavailable. Add **Launch new Chrome**. Choose **Browser extension**, **Attach to running instance**, **By URL** and the exact address above. Do not use the default new-instance mode. Save the produced browser variable. Reopen the action to confirm the selection persisted. If it reverted or the selection cannot be made locally, stop. Do not run a new instance to work around the problem.
3. Add **Get details of web page** for the browser variable twice. Select **Web browser's current URL address** and **Web page title**, respectively. Use separate result variables. Stop here and run only these read actions first. Check both outputs in the variables pane. Require the precise address and title in step 1. [Microsoft documents partial URL fallback](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/webautomation#launch-new-chrome), so attachment alone does not identify the correct tab. A missing or different output ends the check.
4. After the first check, if the [JavaScript action](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/webautomation#run-javascript-function-on-web-page) is available under existing policy, add **Run JavaScript function on web page** with the same browser variable. Open the supplied text file in a text editor. Copy its entire function into the action's **JavaScript function** field, replacing the example function. Save and leave this as the final action. If unavailable or policy-blocked, retain the two ordinary read actions as a narrower check. Do not enable developer access or weaken [browser policy](https://learn.microsoft.com/en-us/power-automate/desktop-flows/manifest).
5. Keep the mock foregrounded when the check runs. If necessary, use a short designer **Wait** before the read steps to let the operator bring only the isolated mock window forward. Do not record a click. Inspect the action's Result variable. The only positive result is **MOCK_IDLE_READ_OK**. Every other output, empty value or error is a stop. A positive result is a point-in-time match of the idle fixture only. It is never a prefill or trade authorization.
6. After the operator verifies the read-only flow in the local designer, use the supported copy route above to make a same-version reusable action block. Keep the saved flow local to the authorized user. The separate PAD polling and physical input flow is outside this check.

| Output | What to check without sending input |
|---|---|
| STOP_TARGET | Wrong URL, frame, query, fragment or tab |
| STOP_WINDOW | Window title or foreground visibility |
| STOP_CONTEXT | Header, local session marker, idle stage, SPY identity or dialog |
| STOP_GUARDS | Fixture defaults or strict and one-click state, including controls outside the viewport |
| STOP_TICKET | Missing, populated or unexpected ticket fields |
| STOP_FIXTURE | January 15, 2027 SPY 722 call and put must show unique disabled Bid cells at 1.23 and 2.07. The probe also checks their headers, expiry group, row identity, visibility and labels. |

Report only the PAD version, whether the attach choice persisted, whether both values matched and the exact result or sanitized error. No screenshots, credentials, URL fragments, keys or account details.

## Evidence boundary

The [Windows Server regression](https://github.com/lamvu0888-lab/quant-desk-v2/actions/runs/50501965248) passed six tests at commit d2db624, including the old failure, exact argument forwarding, origin rejection and clean framed status. It used a temporary manifest, no installed host and no PAD.

The supplied function passed five browser tests with the original 2.4.0 mock on Linux Chromium 158. The test exercised a good session and negative fixtures. It observed no click, input, change or submit events from the probe and no PAD work claim. The test used byte-identical copies of the release's server and mock assets. Actual PAD action parsing, UI attachment, copy/paste, Chrome extension interaction and desktop input remain unverified. No installation, merge, release or deployment is included.
