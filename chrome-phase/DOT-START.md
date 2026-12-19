# Dot and Vu • Windows Chrome mock trial

This separate native build uses only a dedicated Chrome app window and a local HTTP host. The old Windows Forms preview, PAD and original Executor remain untouched. The source package builds locally on Windows x64. No precompiled Windows executable was verified here. Do not run this experimental input driver unattended. Windows sends mouse and key events through the desktop. Focus and target checks reduce risk but cannot eliminate the interval between checking and sending input.

## First run on the original PC

1. Extract to an empty local folder. Check SHA256SUMS.txt with Get-FileHash. Use the ordinary Windows account, same privileges as Chrome. Close brokerage tabs and other apps with sensitive inputs. Use a US decimal-point keyboard layout. Leave existing services and security settings unchanged.
2. Run Start-Chrome-Mock.cmd. This compiles a separate QDChromeMock.exe using .NET Framework 4.x and Windows UI Automation. It opens an isolated Chrome profile on http://127.0.0.1:8776/ with a fresh session. No PAD or extension needed. If Windows denies the loopback listener, UI Automation, or Chrome launch, stop and return the exact error. Do not elevate, add URL reservations, disable browser protections or use another window.
3. Keep the page foreground, maximized and unobscured. Verify MOCK ONLY, strict input checked, one-click unchecked and standard chain. Leave the gateway key blank. Click Buy ASK once. Hands off while active. SPY CALL 722 should open at 1.26, then change to 1.20. Read all ten draft fields. Confirm the pointer moved, the price was selected, entry and Tab occurred, and the status says verified. Export CSV before closing. No confirmation or submission. Escape stops future input. Close both the isolated Chrome window and console to end a session. Never refresh or restart an uncertain attempt.
4. Start a fresh session for Sell BID. Verify 1.23 to 1.20. In separate fresh batch runs test Escape and loss of focus. The expected result is a stop. Keep interrupted CSVs separate. If any unexpected effect occurs, stop and return evidence. Do not use the dedicated Chrome window for other browsing. The random temporary profile directory printed in the console can be removed after its Chrome process fully exits.
5. After both successes and stop checks, start a fresh session and click 300 trials. Supervise throughout. Synthetic runs cycle SPY, QQQ, SPX and SPXW calls and puts, quantity one and ten prices. Each verified trial resets the synthetic ticket before the next. Export CSV using the visible button after completion. Return the CSV and observed physical proof to Vu. Run python Summarize.py "path-to-export.csv" if Python is available. No Python needed for the Windows input test.

## Optional Quant Desk paper signal test

Use a separate session. Only use the existing authorized local Quant Desk Python environment with its configured paper database and full project dependencies including exchange_calendars. The ordinary gateway uses port 8769 and excludes the mock origin. Do not terminate an existing gateway or disconnect any active client. If occupied, defer this test. The generated module uses a separate mock journal name in the configured database and reads qd_paper_trade. The mock gateway writes its own simulation journal. This is an opt-in local server change. No Render deployment.

From the extracted package in Command Prompt with the project's Python environment active, run the following after checking that the path points to the correct checkout.

    python prepare_gateway.py "E:\Webull autotrade\github\quant_options_agent"
    cd /d "E:\Webull autotrade\github\quant_options_agent"
    set QD_PAPER_MIRROR=1
    python -m execution_lab.native_mock_gateway

The generator creates execution_lab/native_mock_gateway.py once, refuses overwrite and leaves gateway.py unchanged. It restricts the new server to the loopback Chrome mock origin, Observer mode, hello and ping. No signal acknowledgement or execution command. Never enter real brokerage credentials. Start the Windows Chrome mock in a separate console. Enter the temporary local gateway key privately into the password field and choose Observe one. Keep the mock foreground. The first frame establishes a baseline. The next eligible fresh LIMIT can open one synthetic draft within 120 seconds. No new event means no measurement. Existing policy, quote age, side, position and score checks still apply. The current gateway normally projects buys at Ask and exits as MARKET. A matching limit is verified without editing and marked VERIFIED_UNCHANGED. Market exits are rejected. Use synthetic Sell BID to test that path. Do not reinterpret a market exit as a limit.

After the test export the CSV, close the new Chrome app and console, and stop only the new gateway using Ctrl+C. Close its shell. Remove the generated module and extracted folder to roll back. Preserve existing software and private diagnostics. Never send pairing keys, session URLs or database secrets.

## Evidence

Report Windows and Chrome versions, compilation, target/focus checks, physical observations, stops and CSV. The CSV measures creation to gateway send, send to receiver, contract matching, input and readback, receipt to verified, and creation to verified. Publication includes paper recording and polling, not upstream strategy computation before the trade timestamp. Synthetic signals have blank publication/delivery. The batch excludes its 60 ms between trials. No actual brokerage or order latency is measured. For a failure include the sanitized console and page reason. A trial with an interruption is not a clean batch.

Local development evidence in browser-only.csv used an automated Chromium driver to respond to the four input requests instead of the Windows host. The 300 signals all verified. An encrypted QD1 fixture passed for edited and unchanged prices. The full Quant Desk gateway runtime stopped in the development environment because exchange_calendars was unavailable. Windows compilation, Windows input and actual paper events remain unverified. Development tests use Python Playwright, websockets and cryptography and a Chromium path in QD_CHROMIUM_PATH. Run test.py and test_observer.py only in a separate clean development folder with unused ports. The fixture is disconnected from the real paper database.
