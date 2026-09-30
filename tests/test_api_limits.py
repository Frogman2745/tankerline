"""Auth, rate limiting and the request budget.

These exist because the service was about to be deployed with none of them. An allocator
behind an open HTTP endpoint is a CPU-bound solver anyone can run as often as they like,
and "it is only a portfolio demo" is not a property the internet respects.

The counters are per-process and in-memory by necessity -- the container contract forbids
new runtime dependencies, so there is no Redis. That is correct for the single-container
deployment described in the README and wrong behind a multi-replica load balancer, which
`limits.py` says in its module docstring rather than leaving to be discovered.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tankerline.api.app import create_app
from tankerline.api.limits import Budgets, Limits

TOKEN = "test-token-not-a-real-secret"

#: Any `/api/` path exercises the guard, which runs before routing. This one is used for
#: the rate and budget tests because `/api/meta` costs about eight seconds on a freshly
#: built app -- each one rebuilds per-instance service state -- and these tests build a new
#: app per case. Using it everywhere turned this file into two minutes of waiting for
#: something none of these tests are about.
GUARDED = "/api/scenario/13"


class _Clock:
    """A clock the test moves by hand.

    The rate-limit tests used wall-clock and three of them failed intermittently because of
    it: a rolling window empties after sixty seconds, so "the next request is refused" stops
    being true whenever the suite is slow enough for a minute to pass mid-test. Freezing
    time makes the assertions about the LIMIT rather than about how fast the machine is.
    """

    def __init__(self) -> None:
        self.t = 1_000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def _frozen(client) -> _Clock:
    clock = _Clock()
    client.app.state.budgets._now = clock
    return clock


def _app(monkeypatch, **env):
    for key in (
        "TANKERLINE_API_TOKEN",
        "TANKERLINE_RATE_PER_MINUTE",
        "TANKERLINE_PLANS_PER_HOUR",
        "TANKERLINE_MAX_BODY_BYTES",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, str(value))
    return TestClient(create_app())


# ------------------------------------------------------------------------ auth


def test_without_a_token_a_non_loopback_client_is_refused(monkeypatch) -> None:
    """The property that makes an unconfigured deploy safe rather than open."""
    client = _app(monkeypatch)
    response = client.get(GUARDED, headers={"host": "example.com"})
    # TestClient presents as loopback, so drive the check directly for a real address.
    from starlette.requests import Request

    from tankerline.api.limits import GuardMiddleware

    limits = Limits.from_env()
    guard = GuardMiddleware(app=None, limits=limits, budgets=Budgets(limits))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/meta",
        "headers": [],
        "client": ("203.0.113.9", 51234),
        "query_string": b"",
    }
    refusal = guard._authorize(Request(scope))
    assert refusal is not None and refusal.status_code == 401
    assert b"TANKERLINE_API_TOKEN" in refusal.body

    # And loopback still works, or local development and CI break.
    assert response.status_code == 200


def test_with_a_token_configured_an_unauthenticated_request_is_refused(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_API_TOKEN=TOKEN)
    response = client.get(GUARDED)
    assert response.status_code == 401
    assert response.headers.get("WWW-Authenticate") == "Bearer"


def test_a_wrong_token_is_refused(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_API_TOKEN=TOKEN)
    response = client.get(GUARDED, headers={"Authorization": f"Bearer {TOKEN}-wrong"})
    assert response.status_code == 401


def test_the_right_token_is_accepted(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_API_TOKEN=TOKEN)
    response = client.get(GUARDED, headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200


def test_health_stays_open_so_an_orchestrator_can_probe_it(monkeypatch) -> None:
    """A probe holds no credential, and health runs no solver and returns no scenario."""
    client = _app(monkeypatch, TANKERLINE_API_TOKEN=TOKEN)
    assert client.get("/api/health").status_code == 200


def test_the_page_and_its_assets_stay_open(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_API_TOKEN=TOKEN)
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200


# ---------------------------------------------------------------- rate limiting


def test_requests_beyond_the_per_minute_limit_are_refused(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=3)
    _frozen(client)
    codes = [client.get("/api/health").status_code for _ in range(5)]
    assert codes == [200] * 5, "health is exempt and must not consume the budget"

    codes = [client.get(GUARDED).status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200], codes
    assert codes[3] == 429, codes
    assert codes[4] == 429, codes


def test_a_refusal_says_when_to_come_back(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=1)
    _frozen(client)
    client.get(GUARDED)
    response = client.get(GUARDED)
    assert response.status_code == 429
    retry = int(response.headers["Retry-After"])
    assert retry == 61, retry  # a frozen clock makes this exact rather than a range
    assert "per minute" in response.json()["detail"]


def test_the_window_reopens_once_it_has_rolled_past(monkeypatch) -> None:
    """Refusal is temporary. Nothing asserted this, because waiting a minute is not a test."""
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=1)
    clock = _frozen(client)
    assert client.get(GUARDED).status_code == 200
    assert client.get(GUARDED).status_code == 429
    clock.advance(61)
    assert client.get(GUARDED).status_code == 200


def test_the_plan_budget_is_separate_from_the_request_rate(monkeypatch) -> None:
    """Browsing the page must not exhaust the expensive path, and vice versa."""
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=50, TANKERLINE_PLANS_PER_HOUR=2)
    _frozen(client)
    assert client.post("/api/plan", json={"seed": 13}).status_code == 200
    assert client.post("/api/plan", json={"seed": 13}).status_code == 200

    third = client.post("/api/plan", json={"seed": 13})
    assert third.status_code == 429
    assert "plan solves per hour" in third.json()["detail"]

    # The cheap endpoints are still available: the budget bounded solving, not reading.
    assert client.get(GUARDED).status_code == 200


# ------------------------------------------------------------------ body size


def test_an_oversized_body_is_refused_before_it_is_parsed(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_MAX_BODY_BYTES=512)
    response = client.post("/api/plan", json={"seed": 13, "dispatcher_message": "x" * 4000})
    assert response.status_code == 413
    assert "exceeds" in response.json()["detail"]


# ---------------------------------------------------------------- the counters


def test_the_window_is_rolling_rather_than_a_fixed_bucket() -> None:
    """A fixed bucket allows double the advertised rate across its boundary."""
    from tankerline.api.limits import _Window

    window = _Window(span_seconds=10.0)
    now = 1000.0
    assert all(window.allow(3, now + i * 0.1) for i in range(3))
    assert not window.allow(3, now + 0.4)
    # Past the span, the earliest hits expire and capacity returns gradually.
    assert window.allow(3, now + 10.2)


def test_idle_clients_are_evicted_so_the_map_does_not_grow_forever() -> None:
    budgets = Budgets(Limits.from_env())
    budgets.check("ip:198.51.100.1", is_plan=False)
    assert budgets._seen

    import time as _time

    # Age every entry past the eviction horizon without sleeping for an hour.
    aged = _time.monotonic() - (Budgets.IDLE_EVICTION_SECONDS + 1)
    budgets._seen = {k: aged for k in budgets._seen}
    budgets.check("ip:198.51.100.2", is_plan=False)
    assert "ip:198.51.100.1" not in budgets._seen


def test_a_forwarded_header_cannot_reset_a_clients_counters(monkeypatch) -> None:
    """X-Forwarded-For is caller-supplied. Honouring it would make the limit optional."""
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=2)
    _frozen(client)
    assert client.get(GUARDED).status_code == 200
    assert client.get(GUARDED).status_code == 200
    blocked = client.get(GUARDED, headers={"X-Forwarded-For": "198.51.100.77"})
    assert blocked.status_code == 429, "a spoofable header bought more requests"


# -------------------------------------------------------------------- published


def test_meta_publishes_the_limits_a_client_is_held_to(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=7, TANKERLINE_PLANS_PER_HOUR=11)
    limits = client.get("/api/meta").json()["limits"]
    assert limits["requests_per_minute"] == 7
    assert limits["plan_solves_per_hour"] == 11
    assert "loopback" in limits["auth"]


@pytest.mark.parametrize("value", ["0", "-5", "not-a-number", ""])
def test_a_nonsense_limit_falls_back_to_the_default_rather_than_disabling_the_guard(
    monkeypatch, value
) -> None:
    """`TANKERLINE_RATE_PER_MINUTE=0` must not mean "unlimited".

    Read straight off `Limits`, not through HTTP: the value being tested is resolved there,
    and routing four cases through `/api/meta` cost thirty seconds to re-test the web stack.
    """
    monkeypatch.setenv("TANKERLINE_RATE_PER_MINUTE", value)
    assert Limits.from_env().per_minute == 60


# ------------------------------------------------------- the page's board picker


def test_the_board_picker_offers_exactly_the_committed_boards() -> None:
    """A picker offering a board with no situation file sends a reader to a missing page.

    app.js carries the list because the page is zero-dependency and does no templating.
    That is fine as long as something fails when the two drift, which is this.
    """
    import re
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    from write_situations import SEEDS

    source = (root / "src" / "tankerline" / "api" / "static" / "app.js").read_text(encoding="utf-8")
    block = re.search(r"const BOARDS = \[(.*?)\];", source, re.S)
    assert block, "app.js no longer declares a BOARDS list"
    offered = [int(m) for m in re.findall(r"seed:\s*(\d+)", block.group(1))]

    assert offered == list(SEEDS), (
        f"the page offers {offered} and scripts/write_situations.py writes {list(SEEDS)}; "
        "a board in the picker with no docs/seed<N>_situation.txt is a dead end"
    )

    for seed in offered:
        assert (root / "docs" / f"seed{seed}_situation.txt").exists(), (
            f"the picker offers seed {seed} with no committed situation file"
        )


# ------------------------------------------------------------ the shape of the guard


def test_the_guard_is_pure_asgi_and_not_a_basehttpmiddleware() -> None:
    """Structural, because the symptom was a timing one and timing tests are flaky.

    The first version subclassed `BaseHTTPMiddleware`, which wraps every request in an anyio
    task group and a pair of memory-object streams. Measured on a fresh app each time, the
    first request cost 24s, then 55s, then 125s, then 126s -- the cost GREW with every app
    the process had built. The suite went from 110 seconds to 27 minutes and three
    rate-limit tests began failing intermittently, because a rolling sixty-second window had
    genuinely expired while a test waited.

    Pure ASGI flattened that to a constant, and `/api/plan` from 0.387s to 0.063s.
    """
    import inspect

    from starlette.middleware.base import BaseHTTPMiddleware

    from tankerline.api.limits import GuardMiddleware

    assert not issubclass(GuardMiddleware, BaseHTTPMiddleware), (
        "GuardMiddleware is a BaseHTTPMiddleware again; its per-request task group made "
        "the suite 15x slower and grew with each app built in the process"
    )
    assert inspect.iscoroutinefunction(GuardMiddleware.__call__), (
        "a pure ASGI middleware is an async __call__(scope, receive, send)"
    )


def test_the_sop_corpus_is_warmed_at_startup_not_by_the_first_visitor() -> None:
    """`/api/meta` reads one boolean off the retriever, and building it takes ~8 seconds.

    Before this, that cost landed on whoever loaded the page first. The lifespan pays it
    while nothing is waiting, so a running server answers meta immediately.
    """
    from tankerline.api.app import create_app

    app = create_app()
    services = app.state.services
    assert not services._retriever_tried, "the corpus is built before startup even runs"

    with TestClient(app):  # entering the context manager runs the lifespan
        assert services._retriever_tried, (
            "startup did not touch the SOP corpus, so the first request still pays for it"
        )
