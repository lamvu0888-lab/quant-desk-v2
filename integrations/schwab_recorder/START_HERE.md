# Quant Desk recorder and TradingView extension 0.3.0

## Install on a second Windows PC

1. Transfer this release ZIP and extract it to a permanent, writable local folder, for example Documents/QuantDesk. Use the ZIP itself. A copy of a running project can contain credentials, an interpreter tied to the old drive, old token paths, or a Task Scheduler shortcut bound to the old folder.
2. Install 64-bit Python 3.12 with the Windows Python launcher. Open the extracted folder that contains SETUP_THIS_PC.cmd. Double-click that file once. It builds a new local Python environment. Enter the Schwab app key and secret privately when prompted.
3. Enter the **exact HTTPS loopback callback registered for your Schwab app**. For example, enter https://127.0.0.1 only if that exact address is registered. If the app has only a machine-specific callback, add a loopback callback in Schwab's developer portal and wait for approval where required. The existing approved app can be used if its registered callback and streaming permissions cover this setup.
4. Complete Schwab consent in a browser on **this second PC**. After redirect, copy the **entire** browser address and paste it into the waiting console on this PC. A blank page or connection error at the callback is possible. The helper validates the callback and the authorization state. A previous consent URL expires and belongs to its original attempt.
5. Run START_SCHWAB_HEATMAP.cmd. Visit http://127.0.0.1:8766/recorder on the same PC. The page shows the schedule, stream response codes, last market messages, database writes and gaps. At the weekend the recorder can be healthy and waiting for its schedule.
6. In Chrome or Edge, open the Extensions page, enable Developer mode, click **Load unpacked**, and choose the extracted **tradingview_extension** folder. Enter your Tradytics key in the extension popup if you use its levels. Open a TradingView intraday chart. You should see **v0.3.0** in Quant Desk. The Plan feature uses the extension ID displayed on that machine.

The callback is used during Schwab consent. The address ending in :8766 is the local recorder. Both loopback addresses refer to the PC where they are opened. The second PC creates its own encrypted token file and market-data directory. Its history starts when it begins recording. For earlier history, use the market-data-only backup and restore procedure below.

If setup succeeds but streaming stops on one PC when the other signs in, stop one recorder and test the other alone. Concurrent-stream availability requires confirmation for your Schwab account. A new developer app is not a prerequisite for trying this installation.

## Upgrade the working PC

Stop its old recorder, save a backup of its existing folder privately, then overlay the release files into the same folder. Keep the original private configuration and data there. Run START_SCHWAB_HEATMAP.cmd to reuse its authorization. Reload the existing extension in Chrome/Edge and refresh TradingView. Use SETUP_THIS_PC.cmd only when deliberately creating independent local authorization.

## Start at boot

Stop the manual recorder with Ctrl+C first. Run MANAGE_RECORDER.cmd as the Windows user that owns the folder. Choose **5 Install at boot**. Use an elevated PowerShell window under that account if Windows denies task registration. Enter that Windows account's password in the Windows prompt. The Task Scheduler action and working directory are built from the extracted folder on this PC. Reinstall the task after moving the folder. The task uses an at-startup trigger, ignores duplicate launches and retries a failing process after a minute. Use menu 1 for status, 3 to stop safely, 4 to restart and 6 to disable future starts.

Plug in the recorder PC and set Windows **System → Power & battery → Screen and sleep** to keep the PC awake on AC. The monitor may turn off. A sleeping or powered-off PC cannot receive data. Closing the status page or TradingView leaves the scheduled recorder running.

## Recording schedule and sources

In the local folder's private .env set QD_SCHEDULE=full (default), premarket, or custom. Full follows the CME equity calendar and exchange breaks. Premarket runs 07:00 ET through the NYSE's normal or early close plus 15 minutes. For custom set QD_START_ET=07:00 and QD_STOP_ET=16:15. It intersects the CME calendar. These are recording hours. The analytical premarket window is 04:00–09:30 ET and can contain fewer observations when recording starts later.

SCHWAB_DOM_SYMBOLS=SPY,QQQ is the default background equity set. QD_FUTURES=/ES,/MES,/NQ,/MNQ configures the shared futures subscription. When enabled, the ES map also samples the ES/cash basis during NYSE hours, at most once per 15 seconds across clients. QD_RECORD_BASIS=0 disables the background basis sampler. Collection and local chart queries do not use Tradytics or OpenAI calls.

## Read the chart

Expand Quant Desk and turn on **Show estimated CVD on chart**. On SPX, Auto uses ES, with MES fallback when a fresh eligible reading is available. SPY keeps the ES proxy by default. Select **chart** on SPY or QQQ for observed share flow. You can explicitly select NQ or MNQ for QQQ. The source and contract in the strip identify what was measured.

Select full, overnight, premarket or regular, or choose a 1/3/5/15-minute rolling delta. Choose a recorded date and pan TradingView to that date to see the line over its candles. A rolling reading needs consecutive minutes. The strip shows the signed value, units, coverage, ET timestamp and latest completed three-minute change when available. Hover a recorded point for its signed number and time. Fit visible, panel height and opacity change the display. Restoring the same browser tab session restores its profile when the browser restores session storage. A newly opened tab gets an independent profile.

For example, SPX retests a GEX level and holds. If ES CVD rises from −420 to −110 over the same three completed minutes, the observed change is +310 contracts. That supports increasing buyer aggression even though the total is negative. If price loses the level or coverage drops, that reading provides weaker confirmation. Use the same contract, time window and uninterrupted recording segment for the comparison.

**Schwab DOM** draws reported share-book intervals for eligible stocks/ETFs. ES uses best bid/ask sizes. SPX draws ES best bid/ask only over periods with a fresh matched cash/futures basis and the same contract. Existing levels can disappear when orders are canceled or resized before price reaches them. Source gaps end projection. Adjust lookback and pan/zoom to the relevant chart time and price. The 20,000-interval response cap can require a narrower chart window.

Turn on **Profile on price chart** for the selected instrument's POC, VAH, VAL and volume nodes. Profile is based on observed trades. A proxy profile is labeled with its own instrument in the CVD strip. Profile levels on the price chart require matching price units. A historical profile describes the selected interval as recorded. Its final levels should not be used as if they were available earlier in that interval.

## Backup, restore and export

The live SQLite files belong on local storage. Set QD_BACKUP_DIR to a local backup folder or writable QNAP UNC share. The Windows task account must have share access. Every six hours the recorder makes online snapshots, checks SQLite integrity, compresses them, and verifies SHA-256 before publishing the backup directory. Each database represents its own committed snapshot. Only market databases are backed up. The credentials and OAuth database stay private.

Run the following commands in PowerShell from the recorder folder. Adjust paths for your own destination.

~~~powershell
$python = ".\.recorder-venv\Scripts\python.exe"
& $python recorder_archive.py check
& $python recorder_archive.py sessions
# Optional, sends one test message to your configured Discord webhook
& $python recorder_archive.py test-discord
& $python recorder_archive.py test-backup-dir "\\NAS\MarketBackups"
& $python recorder_archive.py backup "\\NAS\MarketBackups"
& $python recorder_archive.py restore "\\NAS\MarketBackups\schwab-REPLACE_WITH_BACKUP_NAME" ".\restored-market-data"
~~~

To import the restored history on another PC, stop its recorder. Back up its existing market files. Copy the restored market databases into monitor_data/runtime in a clean installation with no existing market databases or their WAL/SHM sidecars. Keep its own authorization file. This procedure replaces a market history. Independent recordings are not automatically merged.

For Parquet, install the optional encoder once with the recorder Python, then set QD_ARCHIVE_DIR to the desired archive directory. Completed sessions are exported one at a time at ten-minute checks, after the regular futures close plus a one-hour grace period. Outputs partition by trading date, full session, type, source symbol and contract. Minute timestamps support narrower analytical sessions. The default keeps all local data. QD_RAW_KEEP_DAYS optionally removes old raw messages only after the archived records match the local contents. Aggregates and historical depth remain local. Keep disk space available. Deleting SQLite rows makes pages reusable.

~~~powershell
& $python -m pip install pyarrow
& $python recorder_archive.py export "\\NAS\MarketParquet" 2026-12-04
~~~

## Optional QNAP recorder

On a NAS with Container Station, use a private container on the NAS's own local filesystem. Build with `docker build -f Dockerfile.recorder -t quant-desk-recorder .`. Initialize independent consent on that host with the registered callback and manual redirect handoff. The command for a container with a persistent, private writable configuration file is `docker run --rm -it -e QD_CONFIG_FILE=/config/.env -v /private/config:/config -v /local/quant-data:/recorder/monitor_data quant-desk-recorder python schwab_depth_bridge.py --setup-this-pc`. The helper prints the consent link if no desktop browser is available. Complete consent on your trusted computer and paste the new redirect into that private console. Keep the .env writable through authorization.

For continuous collection use the same mounts with `--restart unless-stopped` and the image's default command. This is a collection/archive deployment. The desktop extension connects to its own loopback. A NAS dashboard requires an intentional local tunnel to the NAS recorder's loopback. The process binds loopback inside its own network namespace. Use supported host networking on a compatible Linux NAS for an SSH loopback tunnel; publishing a container port alone will not reach that bind. Run one primary recorder unless simultaneous streams have been verified. NAS/container startup and host networking require validation on your QNAP.

## Diagnose and roll back

Run `.\START_SCHWAB_HEATMAP.cmd --check` for a one-time OAuth and streamer-preferences check. If consent expires, use `.\START_SCHWAB_HEATMAP.cmd --authorize` on the recorder PC. See SCHWAB_DOM_SETUP.md for response codes. For rollback, safely stop and disable the scheduled task, back up market history, restore the previous extension/recorder code from your private backup and reload the extension. Preserve a separate copy of the new market databases before launching an older build with shorter retention.
