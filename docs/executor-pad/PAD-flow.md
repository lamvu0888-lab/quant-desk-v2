# Build the attended Bid test in Power Automate for desktop

For Dot and Vu • Windows test pending • Local mock only

These are designer steps for the classic PAD console on Windows. No PAD flow export or Windows test result is included here. The only browser target is the isolated Quant Desk terminal. Never capture controls from Vanquish, use brokerage credentials, enable routing or add a submission action. Use the same flow definition for B and C. Only the source of the local mock intent changes.

## Prepare the test station

1. Verify the installed Windows edition, CPU architecture, Chrome version and PAD version. Use an eligible PC with a keyboard and an unlocked desktop. If PAD is absent, follow the [Microsoft Store installation option](https://learn.microsoft.com/en-us/power-automate/desktop-flows/install). Ask Vu to complete sign-in on the PC. Skip trials, premium prompts, machine registration, cloud scheduling and elevated operation. See [account and cost details](research/research.md).
2. Use a dedicated test profile with the [official Microsoft Power Automate browser extension](https://learn.microsoft.com/en-us/power-automate/desktop-flows/install-browser-extensions). Keep production profiles and all broker windows closed during physical automation. Close apps with sensitive input fields. Work locally at matching normal user privileges. Check the PAD console's instant stop hotkey first on an idle flow. Maintain supervision for the entire run.
3. After the local code and checksum checks, start the companion in one mode. Open its dedicated terminal once from that session. The tab title must be exactly `Quant Desk | Isolated Bid Lab` and the final URL exactly `http://127.0.0.1:8775/`. Any remaining fragment, other origin or second terminal blocks the run. Keep the terminal visible with no overlays. The page must show **MOCK ONLY**, an empty ticket, trusted input required, one-click simulation off, normal fixture and Bid opening **SELL TO CLOSE**. Leave the confirmation test closed.
4. In the local PAD console create **QuantDesk Bid Lab** with [Power Fx off](https://learn.microsoft.com/en-us/power-automate/desktop-flows/power-fx). The examples use classic PAD `%Variable%` notation. Set an attended time limit appropriate to the session, for example 10 minutes, and an initial success count limit of 1. Later, after the negative tests, use a bounded batch if the local source can supply fresh signals and reset the terminal between cases.
5. Build **Main** plus the subflows below with shared flow variables. Set action and block retries to zero. On error transfer to the stop path. No repeating a click, keystroke, claim or result post. Never accept popup defaults that press a button. Disable automatic selector repair, alternate selectors and action fallbacks. If this installation cannot guarantee these controls, stop.

## Select one source

| Mode | Start and open the mock | Generate the first signal only after the PAD loop is polling |
|---|---|---|
| C • hybrid | In the test extension's **Hybrid lab**, choose **Connect companion**, permit the local native application if approved, and select **Open mock terminal**. | Check all four connection indicators. Select **Run one demo** with the SPY 722 Call, Jan 15 2027, Sell to close, quantity 1, limit 1.20. Leave **Use next paper signal** untouched in synthetic testing. |
| B • direct | Run `python host.py --direct` from the companion folder in a dedicated test session whose default browser is already the isolated Chrome profile. If Windows would open another profile, stop this variant. | In the local companion console, inspect `status`, then use `demo` for the first success and `buy` for a separate mismatch trial. This variant serves fixtures from the local process. |

Only one process can own port 8775. Close the previous session before switching modes. Each new process requires a new flow run to read its session key. Return focus to the mock immediately after selecting a source, before any automated input, and keep all other software untouched. If the operator's focus handoff delays the first case, label it a manual canary and report that delay separately. Do not extend the expiry.

## Local transport subflows

**Initialize** runs once, with no network call to any external service.

- Use **Get Windows environment variable** for `LOCALAPPDATA` into `LocalDir`, then **Read text from file** from `%LocalDir%\QuantDeskPAD\pad.key` as one UTF-8 string into `PadKey`. Use the current session only. Use **Parse text** and require the full 64-hex-character match `\A[a-f0-9]{64}\z`. Stop if missing or malformed. Never paste a real value into a flow, log, URL, screenshot or chat. Mark the key and all derived header, lease and response variables sensitive in the variables pane. Flow definitions may sync to OneDrive. Ensure localhost is reached directly with no proxy.
- **Launch new Chrome** → **Attach to running instance** → **Browser extension** → **By URL** with the exact loopback URL above. Set a short timeout, for example 3 seconds. Save the browser instance as `Browser`. Attachment can fall back to partial matching. Always verify exact title and URL independently.
- Allow a short startup delay if needed for the operator to foreground only the mock window. Use **Get window** → **Foreground window** into `LabWindow`, automatic foregrounding off. Use **Get details of window** to verify the Chrome process and the expected title for this profile. Bind this instance once. Never rediscover or switch targets after a failure.

**PostNext**, **PostCheck**, **PostFinish**, **PostAbort** and **PostStop** each use their own fixed URL under `http://127.0.0.1:8775`. Do not build URLs from a signal or server response.

| PAD action or option | Set to |
|---|---|
| Invoke web service | POST, with Accept and Content type both `application/json` |
| Custom headers | `Authorization: Bearer %PadKey%` |
| Request body | Exact JSON below, UTF-8, **Encode request body off** |
| Advanced | Follow redirection off, fail on error status on, HTTP authentication off, no attachments, no untrusted certificates |
| Connection timeout | 1 second to connect. This does not extend the intent expiry. |
| Response | Require status 200 and expected JSON, then **Convert JSON to custom object**. Preserve the original claim separately from subsequent state checks. |

| Subflow | Path | Body | Save response as |
|---|---|---|---|
| PostNext | `/next` | `{}` | `Claim` |
| PostCheck | `/check` | `{"lease":"%Lease%"}` | `Seen` |
| PostFinish | `/finish` | `%FinishJson%` | `Result` |
| PostAbort | `/abort` | `{"lease":"%Lease%"}` | `AbortResult` |
| PostStop | `/stop` | `{}` | `StopResult` |

The lease is valid only for the current intent. Restrict it to 32 lowercase hex characters before interpolating. A timeout, malformed result or non-200 ends the run. In particular, a lost response to `/next` may mean a claim already happened. Never request the same work again.

## Capture the elements in the designer

Capture the idle terminal's existing Bid, Limit and readback fields while no signal is active. Use the default visible SPY strike 722 Call to check the base Bid selector with the case-sensitive exact data-code and data-column attributes. The ticket contains blank inputs even when idle. Create the action definitions by adding the runtime stage and target constraints to separate copies of these selectors. Expect zero matches for an action selector at idle. Never use the base selector for input. Use a read-only dry run to validate dynamic attributes before activating the physical subflow. Taking focus away during an active case can itself block the case. Discard that signal and use a fresh one.

Use the browser action's **Add UI element** picker. Capture web elements in Chrome and the Chrome window separately as a desktop UIA element. Adapt the captured hierarchy using **Equal to** attribute constraints with variables. The following are CSS descriptions of the required elements. PAD's selector editor can serialize the hierarchy differently. Use **Test selector** with the sample code `SPY270115C00722000`. Require exactly one matching visible element at the correct stage and zero for an absent code. PAD may otherwise use the first match. Do not use a row number, bid amount, strike alone or screen position.

| Element | Required identity | Attribute to read |
|---|---|---|
| Stage | `body` | `data-stage` |
| Signal | `#signal-id` | Own Text |
| Reason | `#reason` | Own Text |
| Bid | `body[data-stage="ready"] button[data-column="bid"][data-code="%Code%"][data-target="yes"]` | `aria-label` exactly `Bid premium %Code%` |
| Limit | `body[data-stage="draft"] input#limit[aria-label="Limit Price"][data-code="%Code%"]` | Current value and editable state |
| Ticket | `#ticket` with the exact input IDs below, independent of draft or verified stage | Current value of each field |
| Modal | `dialog[open]` | Must be absent |

**Guard** takes an expected stage. Set a short bounded timeout for every lookup. Keep the full terminal in the foreground at a scale large enough to display both the Bid and Limit field together. Use **If window** → **By window instance/handle** → **Is focused** for `LabWindow`. Use **Get details of web page** twice on `Browser` for the exact URL and title. Use **Get details of element on web page** for signal ID and stage. Abort on any mismatch, popup, mode change, obscured target or lost focus. The mock verifies target identity and stability on interaction. A partial URL, matching premium or similar-looking element is never sufficient. Recheck immediately before every input.

## Main loop

1. Run **Initialize**. Assign `IdleSeconds` a numeric 1 for the initial run. Use **Loop condition** while the operator's bounded test session is active and the success limit is not reached. Run **PostNext** once per iteration. For `idle`, **Wait** for `%IdleSeconds%` seconds then **Next loop**. For `stopped`, stop. Continue only on `ready`.
2. Set `Lease` to `%Claim['lease']%`, `Intent` to `%Claim['intent']%`, `Code` to `%Intent['code']%` and `PriceText` to `%Claim['price']%`. Check environment MOCK, source Demo for synthetic tests, order type LIMIT, side BUY TO OPEN or SELL TO CLOSE, quantity 1 or 2, and an allowed option root. Require a new ID and all terms. Keep paper projection tests separate and explicitly attended. Never treat an arbitrary payload as keystrokes.
3. Use **Parse text** with .NET regular expressions, case-sensitive, requiring a full match. The contract must match `\A(?:SPY|QQQ|SPXW|SPX)[0-9]{6}[CP][0-9]{8}\z`. The only permitted price text matches `\A(?:0|[1-9][0-9]{0,4})\.[0-9]{2}\z`, is positive and equals the signal limit in cents. Use a dot-decimal test locale or stop on conversion ambiguity. Retain the original two-decimal string. Never derive it from the premium. The companion independently validates the canonical code against every term and checks freshness at each exchange.
4. Run **Guard** for ready. Verify one marked Bid with the exact code and accessible label and no existing ticket. Run **PostCheck** and require ready with an empty ticket. Recheck focused window and exact Bid. Use **Click link on web page** on that Bid with a single left click, **Send physical click** on, wait for page load off, popup action **Do nothing**. No Ask or plus action exists.
5. Run **PostCheck** to observe draft. A previous state can persist briefly during browser-to-host propagation. For observations only, allow up to five checks at 100 ms intervals where supported, bounded by the original deadline. Stop immediately on blocked, stopped, unexpected state or expiry. If the interaction produced Sell for a Buy request or a different open/close side, leave the draft untouched and report the mismatch. Do not reverse it, edit it or click another cell.
6. Run **Guard** for draft and **ReadTicket** below. Require all non-price fields to match the intent, an editable fixed limit, and the initial value to match the observed draft from **PostCheck**. Recheck draft via **PostCheck** and **Guard**. Physically left-click the exact Limit field once with the same options as the Bid. The mock should select the existing text on focus. Read the same input's `data-selected` attribute and require `yes` before typing. If selection, target, visibility or focus cannot be verified, abort without typing.
7. Repeat **PostCheck**, require draft, repeat **Guard**, and check the input's `data-selected` is still `yes`. Use **Send keys** → **By window instance/handle** → `%LabWindow%`, **Send Text as hardware keys** on, a 10 ms inter-key delay and just `%PriceText%`. Repeat **Guard** for draft and require `data-focused` on the same Limit input to equal `yes`. Check its current value equals `PriceText`. If any check fails, abort. Then use the same window-targeted **Send keys** with just `{Tab}` to blur the field. Never press Enter, send global keys, paste, select all by shortcut, or type when any dialog exists. Stop immediately on unexpected state.
8. Observe verified with **PostCheck** using only the bounded observation policy above. Run **Guard** for verified. Run **ReadTicket** again, including the exact two-decimal price. Collect browser evidence of one Bid, actual mouse and keyboard events, blur/change, and zero submissions. Only then perform **PostFinish** once. Require stage `complete`, Boolean `ok=true` and a corresponding host evidence row. Leave the result visible. Clear the active lease. Return to idle only if the supervised batch allows it and the prior ticket has been explicitly reset by the mock test harness or operator.

## ReadTicket subflow and result

Read each **Get details of element on web page** value as text from the native mock input. Require the same signal ID and stage before and after the group. Abort if an attribute reads an old default value, lacks precision or is unavailable. Never populate a readback property from the claim or companion ticket. Compare that independently returned ticket to all ten reads too.

| Under `#ticket` | Store in | Required value |
|---|---|---|
| `input#account` | `ReadAccount` | `MOCK-1` |
| `input#code` | `ReadCode` | Exact `Code` |
| `input#symbol` | `ReadSymbol` | `Intent['symbol']` including W when present |
| `input#expiration` | `ReadExpiry` | Exact ISO `Intent['expiration']` |
| `input#strike` | `ReadStrike` | Exact numeric `Intent['strike']` with up to three decimals |
| `input#option_type` | `ReadRight` | Exact CALL or PUT from intent |
| `input#order_side` | `ReadSide` | Full `Intent['order_side']`, including open or close |
| `input#quantity` | `ReadQty` | Exact `Intent['quantity']` |
| `input#order_type` | `ReadType` | LIMIT |
| `input#limit` | `ReadPrice` | Positive initial fixed price before edit, exact `PriceText` after edit |

For the final read, use **Set variable** to construct a custom object in classic PAD syntax. Preserve all ten input values as text. Then **Convert custom object to JSON** into `FinishJson`. Enter these expressions in individual designer actions.

```
ReadTicketObj
%{ 'account': ReadAccount, 'code': ReadCode, 'symbol': ReadSymbol, 'expiration': ReadExpiry, 'strike': ReadStrike, 'option_type': ReadRight, 'order_side': ReadSide, 'quantity': ReadQty, 'order_type': ReadType, 'limit_price': ReadPrice }%

FinishObj
%{ 'lease': Lease, 'ticket': ReadTicketObj }%
```

For the sample sell-to-close, verify the output includes strings `"strike":"722"`, `"quantity":"1"` and `"limit_price":"1.20"`. The initial 1.23 Bid must not be copied into the requested limit. If the desired limit already equals the opening Bid, a missing change event causes the strict test to stop with NO_CHANGE. Record it as unproven. Never enter an intermediate price to manufacture an event.

## Stop and recovery

- On error, capture only a fixed reason code and stage. If a current lease is known and transport is healthy, issue **PostAbort** once. Stop the flow. Do not clear an occupied draft during recovery or retry an uncertain action. A terminal fault may already have closed the lease. Inspect the first companion reason if a later read reports LEASE.
- In an emergency, stop PAD immediately with the operator stop hotkey, then lock Executor or stop the companion. A deliberate stop branch in the designer can issue **PostStop** once. Never rely on a network call to interrupt keys already in flight. For a new run, inspect the mock, reinitialize the session and use a new signal. No automatic restart.
- If a control is unavailable, use the **Test selector** dialog afresh with the mock idle and check the Microsoft extension's status in this profile. If a policy prevents attachment, report the exact error and stop. Do not bypass policy, change the default profile or enable a fallback click method.

## What was checked here

An independent offline Playwright check in Chromium 158.0.8127.0 exercised these DOM constraints on the terminal development snapshot with the bridge replaced by an inert test stub. Eight of eight synthetic Jan 15, 2027 cases passed across SPY, QQQ, SPX and SPXW calls and puts. Each found one exact Bid, detected full text selection and focus, typed 1.20, sent Tab and matched all ten actual value attributes using the companion's string comparator. The test recorded zero submissions. It used browser-generated inputs. Windows, the PAD designer's attribute mapping, physical hardware mode, the live host transport and other applications were outside that check. Treat those eight cases as supplemental selector checks only.

## Evidence to collect

1. Record Windows, Chrome and PAD versions, input method, desktop scale, public test case, cold or warm condition, requested idle delay and observed cadence. Keep host identifiers, raw PAD logs and screenshots private.
2. First cover one successful Sell to Close, then one Buy to Open against a Sell-producing Bid. Require zero modifications after the side conflict. Exercise unknown one-click, occupied ticket, disabled limit, hidden or duplicate strike, wrong expiry, SPX versus SPXW, changed prices, stale and duplicate signals, modal, focus loss and emergency stop. Set **Fixture case** while idle, then launch a fresh demo for each condition. Preflight faults can block before a lease exists. Check the page and companion reason, stop the idle flow and exclude that failed trial from success counts. The Duplicate signal fixture is separate from server-side replay rejection. Exercise both.
3. For a separate **negative** control, copy the flow and turn off **Send physical click** for one isolated trial. Keep trusted input required. Record whether the button rejects it. For an independent keyboard comparison, start a new mock trial with physical Bid and use **Populate text field on web page** in place of the Send keys step. Test browser emulation and physical keystrokes separately with trusted input still required. A rejected shortcut, missing pointer, unavailable trusted change or unsupported selection is a failure. Never fall back within a trial.
4. Only after successful canaries, run the main physical flow using observed idle intervals of 1, 0.5, 0.25 and 0.1 seconds where fractional waits work. Measure inter-request gaps including HTTP and JSON processing. Log unsupported cadences as unrun. Gather at least 100 warm cases for each viable method, preferably 300, plus cold starts as a separate cohort. Use matching inputs and fixture behavior, browser event evidence, host readback and timeouts. Separate synthetic and paper projection cohorts. Include idle CPU, active CPU, private memory and perceived browser stalls under the same workload. Exclude operator review and reset time.
5. Compare event counts and timestamps against the host result. A browser's trusted-event flag alone cannot establish PAD as the source. A verified run requires PAD operator evidence, exact readback by both observers and zero submissions. Retain only sanitized timing exports and aggregate resource metrics for the handoff. Use [Microsoft references and limitations](research/research.md) for version-specific troubleshooting.
