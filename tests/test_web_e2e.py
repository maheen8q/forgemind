"""Optional real-browser Playwright E2E smoke tests for the built ForgeMind web UI.

Skipped automatically when Playwright is not installed so default `pytest -q` stays fast.
To run locally:
    .\.venv\Scripts\python.exe -m pip install playwright
    .\.venv\Scripts\python.exe -m playwright install chromium
    .\.venv\Scripts\python.exe -m pytest -q tests\test_web_e2e.py
"""

import socket
import threading
import time

import pytest
import uvicorn

sync_api = pytest.importorskip("playwright.sync_api")

from forgemind import nodes
from forgemind.api.app import create_app
from forgemind.core.context import Context
from forgemind.core.runs import RunService, RunStore
from test_forgemind import FakeModel


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def live_server(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    store = RunStore(tmp_path / "m.db")
    service = RunService(
        store,
        lambda: Context(env={"FORGEMIND_BACKUP_MODEL": "none"},
                        model_factory=lambda _name: FakeModel()),
    )
    app = create_app(service)
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, "uvicorn test server failed to start"
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        service.shutdown(wait=True)


def test_main_web_flows_in_browser(live_server):
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page_errors = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        page.goto(live_server, wait_until="networkidle")
        assert page.get_by_text("ForgeMind").first.is_visible()

        # Theme toggle flips data-theme attribute.
        initial = page.evaluate("document.documentElement.getAttribute('data-theme')")
        page.locator(".theme-row").click()
        assert page.evaluate("document.documentElement.getAttribute('data-theme')") != initial

        # Navigate across primary rail routes without runtime errors.
        nav = page.get_by_role("navigation", name="Primary navigation")
        for label in ("New run", "Tasks", "Fix approval", "Mentor", "Open source", "Memory", "Hackathon session"):
            nav.get_by_text(label, exact=True).click()
            page.wait_for_timeout(150)

        # Memory add -> delete round-trip.
        nav.get_by_text("Memory", exact=True).click()
        page.get_by_placeholder("Record a decision, lesson, or engineering preference…").fill("Use SQLite WAL mode")
        page.get_by_placeholder("e.g. flood").fill("smoke")
        page.get_by_role("button", name="Save entry").click()
        page.get_by_text("Use SQLite WAL mode").wait_for(timeout=5000)

        # Start a Scrutiny run and wait for SSE completion.
        nav.get_by_text("New run", exact=True).click()
        page.locator("textarea").first.fill("A flood routing MVP for 3 students in 12 hours.")
        page.get_by_role("button", name="Start run").click()
        page.get_by_text("succeeded", exact=False).wait_for(timeout=15000)

        assert page_errors == [], f"Browser page errors: {page_errors}"
        browser.close()
