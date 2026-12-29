"""Offline, real Streamlit desktop/mobile smoke for after-close research."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

from playwright.sync_api import sync_playwright
from test_futures_time_performance import create_fixture

ROOT = Path(__file__).resolve().parents[1]
APP = """
import os
import runpy
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
import streamlit as st
import research_schedule

# Retain the real exchange-calendar decision; only substitute its clock.
if not hasattr(research_schedule, '_browser_clock_gate'):
    research_schedule._browser_clock_gate = research_schedule.research_allowed
hour = 17 if st.query_params.get('phase') == 'closed' else 10
frozen = datetime(2026, 12, 29, hour, 15, tzinfo=ZoneInfo('America/New_York'))
research_schedule.research_allowed = lambda now=None: research_schedule._browser_clock_gate(frozen)
root = Path(os.environ['QD_BROWSER_REPO'])
if st.query_params.get('page') == 'desk':
    st.session_state.setdefault('desk_page', 'Labs')
    st.session_state.setdefault('lab_choice', 'Learning')
    st.session_state.setdefault('learning_view', 'Time-of-Day Learning')
    st.session_state.setdefault('desk_mode', 'Live')
    runpy.run_path(str(root / 'terminal.py'), run_name='__main__')
else:
    st.session_state.setdefault('paper_market', 'MES')
    runpy.run_path(str(root / 'paper_dashboard.py'), run_name='__main__')
"""


def wait_for_server(base, proc):
    for _ in range(120):
        if proc.poll() is not None:
            raise RuntimeError("Offline Streamlit server exited")
        try:
            with urlopen(base + "/_stcore/health", timeout=1) as response:
                if response.status == 200:
                    return
        except OSError:
            time.sleep(0.5)
    raise RuntimeError("Offline Streamlit server not healthy")


def smoke(browser, base, width, height, kind, phase):
    page = browser.new_page(viewport={"width": width, "height": height})
    try:
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(base + "/")
                   else route.abort())
        page.set_default_timeout(45000)
        page.goto(f"{base}/?page={kind}&phase={phase}")
        title = "Time-of-Day Learning" if kind == "desk" else "Performance by Time"
        page.get_by_role("heading", name=title, exact=True).first.wait_for()
        if phase == "open":
            page.get_by_text("Historical research calculations run only when both",
                             exact=False).first.wait_for()
            assert page.get_by_text("Best and worst 30-minute entry windows", exact=True).count() == 0
            assert page.get_by_text("Best and worst fixed 30-minute windows", exact=True).count() == 0
            assert page.get_by_text("Show after-close time research", exact=True).count() == 0
        elif kind == "paper":
            page.get_by_text("Show after-close time research", exact=True).click()
            page.get_by_text("Best and worst 30-minute entry windows", exact=True).wait_for()
        else:
            page.get_by_text("Best and worst fixed 30-minute windows", exact=True).wait_for()
        assert page.locator('[data-testid="stException"]').count() == 0
        print(f"PASS {kind} {phase} {width}x{height}", flush=True)
    finally:
        page.close()


def main():
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        fixture = create_fixture(folder / "journal.sqlite")
        wrapper = folder / "offline_research.py"
        wrapper.write_text(APP)
        # Deliberately do not inherit provider credentials or a production DSN.
        env = {k: v for k, v in os.environ.items()
               if k in ("PATH", "HOME", "LANG", "LC_ALL", "VIRTUAL_ENV", "SYSTEMROOT",
                        "LD_LIBRARY_PATH", "PLAYWRIGHT_BROWSERS_PATH")}
        env.update(PYTHONPATH=str(ROOT), QD_BROWSER_REPO=str(ROOT),
                   MONITOR_JOURNAL_PATH=str(fixture), MONITOR_JOURNAL_DSN="",
                   PAPER_HIDE_DEMO="1")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        with (folder / "streamlit.log").open("w+") as log:
            proc = subprocess.Popen([sys.executable, "-m", "streamlit", "run", str(wrapper),
                "--server.headless=true", "--server.address=127.0.0.1",
                f"--server.port={port}", "--browser.gatherUsageStats=false"],
                cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                wait_for_server(base, proc)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch()
                    for width, height in ((1440, 900), (390, 844)):
                        for kind in ("paper", "desk"):
                            for phase in ("open", "closed"):
                                smoke(browser, base, width, height, kind, phase)
                    browser.close()
            except Exception:
                log.seek(0)
                print(log.read(), file=sys.stderr)
                raise
            finally:
                proc.terminate()
                proc.wait(timeout=15)


if __name__ == "__main__":
    main()
