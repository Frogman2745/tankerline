"""Browser tests: the page, loaded in a real browser, against a real server.

WHY THESE EXIST. Every other test reads the API or the source. None of them loads the
page, so none of them could see the failure where a stale app.js met a new index.html:
the shell rendered, the solver answered "OPTIMAL", and not one panel drew -- with nothing
in the console. Nearly seven hundred tests passed through that. These look at what a
visitor sees.

ONE SUITE, THREE TARGETS, chosen by TANKERLINE_E2E_URL:

  - unset: start a local server on a free port (development).
  - http://127.0.0.1:<port>: the built container, in CI -- the exact artifact deployed.
  - https://tankerline.fly.dev: the live site, on a schedule.

Expected values are DERIVED from the API rather than written into the tests. The page and
the test request the same board, and the solver is deterministic (one worker), so the
assertion is "the page shows what the server computed" -- which keeps holding when the
model legitimately changes, and fails when the page stops reflecting it.

FRUGAL BY DESIGN. The service allows 60 API calls a minute and 120 plans an hour per
client. Read-only checks share one page load; only tests that must re-plan do. A full run
is about twenty calls, so it can point at production without tripping the limits it is
also there to protect.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, sync_playwright

REPO = Path(__file__).resolve().parents[1]

#: How long a plan may take to appear. Generous on purpose: against the live site the
#: first request can include a machine starting.
READY_TIMEOUT_MS = 60_000

#: The board the page opens on, and the one the SME judged blind.
OPENING_SEED = 100


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_health(base_url: str, timeout_s: float) -> None:
    deadline = time.monotonic() + timeout_s
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(base_url + "/api/health", timeout=5) as response:
                if response.status == 200:
                    return
        except Exception as error:  # noqa: BLE001 -- retried until the deadline
            last_error = error
        time.sleep(0.5)
    raise RuntimeError(f"{base_url} never became healthy: {last_error}")


@pytest.fixture(scope="session")
def base_url():
    configured = os.environ.get("TANKERLINE_E2E_URL", "").rstrip("/")
    if configured:
        _wait_for_health(configured, timeout_s=90)
        yield configured
        return

    port = _free_port()
    env = dict(os.environ)
    # A local server only: generous limits so a developer re-running the suite is not
    # throttled. CI and production runs keep the real limits.
    env.setdefault("TANKERLINE_RATE_PER_MINUTE", "1000")
    env.setdefault("TANKERLINE_PLANS_PER_HOUR", "1000")
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "tankerline.api.app:create_app",
            "--factory",
            "--port",
            str(port),
        ],
        cwd=REPO,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        _wait_for_health(url, timeout_s=90)
        yield url
    finally:
        server.terminate()
        server.wait(timeout=30)


@pytest.fixture(scope="session")
def api(base_url):
    """Call the service directly, to derive what the page ought to show.

    Cached per (path, body): the solver is deterministic, so asking twice for the same
    plan only spends the rate budget this suite has to share with the page it tests.
    """
    cache: dict[str, dict] = {}

    def call(path: str, body: dict | None = None) -> dict:
        key = path + json.dumps(body, sort_keys=True)
        if key not in cache:
            cache[key] = _fetch(path, body)
        return cache[key]

    def _fetch(path: str, body: dict | None) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            base_url + path,
            data=data,
            headers={"Content-Type": "application/json"} if data else {},
        )
        with urllib.request.urlopen(request, timeout=90) as response:
            return json.load(response)

    return call


@pytest.fixture(scope="session")
def browser() -> Browser:
    channel = os.environ.get("TANKERLINE_E2E_CHANNEL") or None
    with sync_playwright() as p:
        launched = p.chromium.launch(channel=channel)
        yield launched
        launched.close()


class Problems:
    """Everything that went wrong in a page that a visitor would never see reported."""

    def __init__(self, page: Page) -> None:
        self.items: list[str] = []
        # The source URL is recorded with the message because the browser's own "Failed to
        # load resource" error does not name the resource in its text -- and a test that
        # expects one particular failure has to be able to tell it apart from the rest.
        page.on(
            "console",
            lambda m: (
                self.items.append(f"console.{m.type}: {m.text} @ {m.location.get('url', '')}")
                if m.type == "error"
                else None
            ),
        )
        page.on("pageerror", lambda e: self.items.append(f"uncaught: {e}"))
        page.on(
            "response",
            lambda r: self.items.append(f"HTTP {r.status} {r.url}") if r.status >= 400 else None,
        )


def wait_until_planned(page: Page) -> None:
    """The plan has rendered: a terminal status, and the replay panel has answered."""
    page.wait_for_function(
        """() => {
            const s = document.querySelector('#status');
            const r = document.querySelector('#replay');
            const done = s && /OPTIMAL|FEASIBLE|No lawful plan|Failed/.test(s.innerText);
            return done && r && r.innerText.trim().length > 0;
        }""",
        timeout=READY_TIMEOUT_MS,
    )


def open_page(browser: Browser, base_url: str, **context_options):
    context = browser.new_context(**context_options)
    page = context.new_page()
    problems = Problems(page)
    page.goto(base_url + "/", wait_until="domcontentloaded")
    wait_until_planned(page)
    return context, page, problems


@pytest.fixture(scope="module")
def loaded(browser, base_url):
    """One desktop page load, shared by every read-only check in a module."""
    context, page, problems = open_page(browser, base_url, viewport={"width": 1440, "height": 1000})
    yield page, problems
    context.close()
