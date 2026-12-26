"""Auth, rate limiting and the request budget.

These exist because the service was about to be deployed with none of them. An allocator
behind an open HTTP endpoint is a CPU-bound solver anyone can run as often as they like,
and "it is only a portfolio demo" is not a property the internet respects.

THE POSTURE CHANGED DELIBERATELY. The guard first shipped requiring a token or loopback,
which made the demo page unusable on any public deployment -- the page calls the API from
the visitor's browser, so the only ways to satisfy it were to ship the token in JavaScript,
which is not a token, or to accept that the page was decoration. The project owner chose to
make the read-only endpoints public and let the rate limit and request budget carry the
whole security posture. Every route is a pure computation over synthetic data that reaches
nothing, so the exposure is CPU, and CPU is what the budgets bound.

The counters are per-process and in-memory by necessity -- the container contract forbids
new runtime dependencies, so there is no Redis. That is correct for the single-container
deployment described in the README and wrong behind a multi-replica load balancer, which
`limits.py` says in its module docstring rather than leaving to be discovered.
"""

from __future__ import annotations

import json
import secrets
import time

import pytest
from fastapi.testclient import TestClient

from tankerline.api.app import create_app
from tankerline.api.limits import Budgets, Limits

#: GENERATED, NOT LITERAL, and the difference is not cosmetic.
#:
#: This was a hardcoded string literal whose own text asserted it was not a secret, and
#: scripts/scan_secrets.py flagged it
#: four times -- the working tree plus three history blobs -- as a hardcoded credential
#: assignment. It was not a secret and the string said so, which is exactly the reasoning
#: that makes a scanner useless: once "it is obviously fine" is an accepted answer, the
#: finding that matters gets the same answer. Generating it removes the pattern instead of
#: arguing with it, and a fresh value per run also proves the tests never depend on a
#: particular token.
TOKEN = "test-" + secrets.token_urlsafe(16)

#: Any `/api/` path exercises the guard, which runs before routing. This one is used for the
#: rate and budget tests because `/api/meta` costs about eight seconds on a freshly built app
#: -- each one rebuilds per-instance service state -- and these tests build a new app per
#: case. Using it everywhere turned this file into two minutes of waiting.
GUARDED = "/api/scenario/13"

ENV_KEYS = (
    "TANKERLINE_API_TOKEN",
    "TANKERLINE_REQUIRE_AUTH",
    "TANKERLINE_RATE_PER_MINUTE",
    "TANKERLINE_PLANS_PER_HOUR",
    "TANKERLINE_GLOBAL_RATE_PER_MINUTE",
    "TANKERLINE_GLOBAL_SOLVE_SECONDS_PER_HOUR",
    "TANKERLINE_MAX_BODY_BYTES",
    "TANKERLINE_MAX_BODY_SECONDS",
    "TANKERLINE_CLIENT_IP_HEADER",
)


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


def _env(monkeypatch, **env):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, str(value))


def _app(monkeypatch, **env):
    _env(monkeypatch, **env)
    return TestClient(create_app())


# ---------------------------------------------------- public by default, read-only


@pytest.mark.parametrize(
    "path",
    ["/api/health", "/api/meta", "/api/scenario/13", "/api/sop/search?q=reload"],
)
def test_read_only_endpoints_need_no_token(monkeypatch, path) -> None:
    """The decision this file was rewritten for."""
    client = _app(monkeypatch)
    assert client.get(path).status_code in (200, 503), (
        f"{path} is read-only and must not require a credential "
        f"(503 is allowed only for the SOP corpus being absent)"
    )


def test_planning_needs_no_token(monkeypatch) -> None:
    """The expensive route is public too, which is what the budgets are for."""
    client = _app(monkeypatch)
    assert client.post("/api/plan", json={"seed": 13}).status_code == 200


def test_the_page_and_its_assets_stay_open(monkeypatch) -> None:
    client = _app(monkeypatch)
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_every_route_is_classified_as_read_only_or_write(monkeypatch) -> None:
    """A new endpoint cannot become public by being forgotten.

    WRITE_PATHS is empty today and that is a claim, not an oversight: none of the six routes
    has an effect outside the process. This test is what keeps the claim true -- add a route
    and it fails until somebody decides which list it belongs in.
    """
    from tankerline.api.limits import READ_ONLY_PATHS, WRITE_PATHS
    from tankerline.api.routes import router

    classified = READ_ONLY_PATHS | WRITE_PATHS
    unclassified = []
    for route in router.routes:
        full = "/api" + getattr(route, "path", "")
        # /api/scenario/{seed} is listed by its prefix; match either form.
        if full in classified:
            continue
        if any(full.startswith(known + "/") for known in classified):
            continue
        unclassified.append(full)

    assert not unclassified, (
        f"these routes are in neither READ_ONLY_PATHS nor WRITE_PATHS: {unclassified}. "
        "A route nobody classified is a route that inherits public access by default."
    )


def test_read_only_and_write_never_overlap() -> None:
    from tankerline.api.limits import READ_ONLY_PATHS, WRITE_PATHS

    assert not (READ_ONLY_PATHS & WRITE_PATHS), "a path cannot be both"


# ------------------------------------------------------- the token path still works


def test_required_auth_refuses_an_unauthenticated_request(monkeypatch) -> None:
    """Re-enablable by configuration, with no code change."""
    client = _app(monkeypatch, TANKERLINE_REQUIRE_AUTH=1, TANKERLINE_API_TOKEN=TOKEN)
    response = client.get(GUARDED)
    assert response.status_code == 401
    assert response.headers.get("WWW-Authenticate") == "Bearer"


def test_required_auth_refuses_a_wrong_token(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_REQUIRE_AUTH=1, TANKERLINE_API_TOKEN=TOKEN)
    assert (
        client.get(GUARDED, headers={"Authorization": f"Bearer {TOKEN}-wrong"}).status_code == 401
    )


def test_required_auth_accepts_the_right_token(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_REQUIRE_AUTH=1, TANKERLINE_API_TOKEN=TOKEN)
    assert client.get(GUARDED, headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200


def test_health_stays_open_even_when_auth_is_required(monkeypatch) -> None:
    """A probe holds no credential, and health runs no solver and returns no scenario."""
    client = _app(monkeypatch, TANKERLINE_REQUIRE_AUTH=1, TANKERLINE_API_TOKEN=TOKEN)
    assert client.get("/api/health").status_code == 200


def test_requiring_auth_without_a_token_refuses_to_start(monkeypatch) -> None:
    """Fail loudly rather than fall back to public.

    A deployment that asked for auth and silently got none would be open while believing
    itself closed, which is worse than either honest state.
    """
    _env(monkeypatch, TANKERLINE_REQUIRE_AUTH=1)
    with pytest.raises(RuntimeError, match="TANKERLINE_API_TOKEN"):
        create_app()


# ---------------------------------------------------------------- per-client limits


def test_requests_beyond_the_per_minute_limit_are_refused(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=3)
    _frozen(client)
    codes = [client.get("/api/health").status_code for _ in range(5)]
    assert codes == [200] * 5, "health is exempt and must not consume the budget"

    codes = [client.get(GUARDED).status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200], codes
    assert codes[3] == 429, codes
    assert codes[4] == 429, codes


def test_a_per_client_refusal_is_429_and_says_when_to_come_back(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=1)
    _frozen(client)
    client.get(GUARDED)
    response = client.get(GUARDED)
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) == 61
    assert "per minute per client" in response.json()["detail"]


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


# ------------------------------------------------------------------- global limits


def test_the_global_rate_limit_answers_503_not_429(monkeypatch) -> None:
    """A saturated service is not the caller's fault, and the status code should say so.

    429 tells a client to slow down. When the instance as a whole is full, slowing down is
    not the remedy and the client did nothing wrong, so it gets 503.
    """
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=100, TANKERLINE_GLOBAL_RATE_PER_MINUTE=2)
    _frozen(client)
    assert client.get(GUARDED).status_code == 200
    assert client.get(GUARDED).status_code == 200
    refused = client.get(GUARDED)
    assert refused.status_code == 503
    assert "across all callers" in refused.json()["detail"]
    assert int(refused.headers["Retry-After"]) >= 1


def test_the_global_rate_limit_binds_every_client_not_just_one(monkeypatch) -> None:
    """The property a per-client limit cannot give you.

    Driven through Budgets rather than HTTP because the test client is always one address,
    and the whole point is what happens when the callers are different.
    """
    _env(monkeypatch, TANKERLINE_RATE_PER_MINUTE=100, TANKERLINE_GLOBAL_RATE_PER_MINUTE=3)
    clock = _Clock()
    budgets = Budgets(Limits.from_env(), now=clock)

    results = [budgets.check(f"ip:198.51.100.{i}", is_plan=False) for i in range(5)]
    allowed = [r for r in results if r[0]]
    refused = [r for r in results if not r[0]]

    assert len(allowed) == 3, "the global ceiling did not bind across distinct clients"
    assert len(refused) == 2
    assert all(r[3] == 503 for r in refused)


def test_one_caller_over_its_own_limit_cannot_lock_everyone_else_out(monkeypatch) -> None:
    """A refused request must not spend the allowance everybody shares.

    It did. The global counter was charged before the per-client check, so one address
    sending 600 requests in a minute was correctly refused 540 times and still used up all
    600 shared requests: every other visitor got 503 until the minute rolled. Run at the
    shipped defaults, 60 per client and 600 overall, because those are the live numbers.
    """
    _env(monkeypatch)
    budgets = Budgets(Limits.from_env(), now=_Clock())

    flood = [budgets.check("ip:198.51.100.1", is_plan=False)[3] for _ in range(600)]
    assert flood.count(200) == 60
    assert flood.count(429) == 540, "a caller over its own limit is told so, not 503"

    allowed, reason, _, status = budgets.check("ip:198.51.100.2", is_plan=False)
    assert allowed, f"one caller locked out another: {status} {reason}"


def test_plans_refused_for_the_hourly_budget_do_not_spend_the_shared_rate(monkeypatch) -> None:
    """The same lockout by the other per-client limit, which is checked later still."""
    _env(
        monkeypatch,
        TANKERLINE_RATE_PER_MINUTE=100,
        TANKERLINE_PLANS_PER_HOUR=1,
        TANKERLINE_GLOBAL_RATE_PER_MINUTE=5,
    )
    budgets = Budgets(Limits.from_env(), now=_Clock())

    codes = [budgets.check("ip:198.51.100.1", is_plan=True)[3] for _ in range(10)]
    assert codes == [200] + [429] * 9

    assert budgets.check("ip:198.51.100.2", is_plan=False)[0]


def test_a_full_service_does_not_spend_the_callers_own_allowance(monkeypatch) -> None:
    """The other direction: nobody is charged for somebody else's load."""
    _env(monkeypatch, TANKERLINE_RATE_PER_MINUTE=2, TANKERLINE_GLOBAL_RATE_PER_MINUTE=2)
    clock = _Clock()
    budgets = Budgets(Limits.from_env(), now=clock)

    for i in (1, 2):
        assert budgets.check(f"ip:198.51.100.{i}", is_plan=False)[0]
    clock.advance(30)
    for _ in range(5):
        assert budgets.check("ip:198.51.100.3", is_plan=False)[3] == 503

    clock.advance(31)  # the two served requests roll off; the five refusals would not have
    codes = [budgets.check("ip:198.51.100.3", is_plan=False)[3] for _ in range(2)]
    assert codes == [200, 200], "refusals for a full service used up the caller's own limit"


def test_the_global_solve_budget_is_spent_in_seconds_not_solves(monkeypatch) -> None:
    """A count of solves is not a bound on work; a six-fire board costs more than a three."""
    _env(monkeypatch, TANKERLINE_GLOBAL_SOLVE_SECONDS_PER_HOUR=10)
    clock = _Clock()
    budgets = Budgets(Limits.from_env(), now=clock)

    allowed, _, _, _ = budgets.check("ip:a", is_plan=True)
    assert allowed

    budgets.charge_solve(9.0)
    assert budgets.check("ip:b", is_plan=True)[0], "9s of a 10s budget must still allow one"

    budgets.charge_solve(2.0)
    allowed, reason, retry, status = budgets.check("ip:c", is_plan=True)
    assert not allowed
    assert status == 503
    assert "planning time for the hour" in reason
    assert retry >= 1


def test_the_solve_budget_frees_up_as_the_hour_rolls(monkeypatch) -> None:
    _env(monkeypatch, TANKERLINE_GLOBAL_SOLVE_SECONDS_PER_HOUR=10)
    clock = _Clock()
    budgets = Budgets(Limits.from_env(), now=clock)

    budgets.charge_solve(11.0)
    assert not budgets.check("ip:a", is_plan=True)[0]

    clock.advance(3601)
    assert budgets.check("ip:a", is_plan=True)[0], "the hour rolled and nothing was released"


def test_an_exhausted_solve_budget_still_serves_the_cheap_endpoints(monkeypatch) -> None:
    """Running out of planning time must not take the page down with it."""
    client = _app(monkeypatch, TANKERLINE_GLOBAL_SOLVE_SECONDS_PER_HOUR=1)
    _frozen(client)
    client.app.state.budgets.charge_solve(5.0)

    assert client.post("/api/plan", json={"seed": 13}).status_code == 503
    assert client.get(GUARDED).status_code == 200
    assert client.get("/").status_code == 200


def test_a_plan_request_charges_the_global_budget_what_it_cost(monkeypatch) -> None:
    """Charged after the fact with the real elapsed time, not a guessed reservation."""
    client = _app(monkeypatch)
    budgets = client.app.state.budgets

    # The raw accumulator, not the rounded snapshot: a warm solve costs well under a tenth
    # of a second and the operator-facing figure is rounded for humans.
    before = budgets._global_solve.total
    for _ in range(3):
        assert client.post("/api/plan", json={"seed": 13}).status_code == 200
    after = budgets._global_solve.total

    assert after > before, "three solves cost the global budget nothing"
    assert after - before < 60, f"three solves charged {after - before:.1f}s, which is not right"
    assert budgets.snapshot()["plan_seconds_budget_per_hour"] == 600


def test_a_cheap_request_does_not_charge_the_solve_budget(monkeypatch) -> None:
    client = _app(monkeypatch)
    budgets = client.app.state.budgets
    before = budgets.snapshot()["plan_seconds_used_this_hour"]
    client.get(GUARDED)
    assert budgets.snapshot()["plan_seconds_used_this_hour"] == before


def _post_slowly(app, chunks: list[bytes], *, pause: float, headers=()) -> int:
    """POST /api/plan straight through ASGI, one chunk at a time, waiting between chunks.

    The test client reads a whole body before the app sees it, so it cannot show what a
    caller who uploads slowly costs. This drives the app the way a server does: the guard
    asks for the body and the caller decides how long each piece takes to arrive.
    """
    import asyncio

    pending = list(chunks)
    status: list[int] = []

    async def receive():
        if not pending:
            return {"type": "http.disconnect"}
        if len(pending) < len(chunks):
            await asyncio.sleep(pause)
        body = pending.pop(0)
        return {"type": "http.request", "body": body, "more_body": bool(pending)}

    async def send(message):
        if message["type"] == "http.response.start":
            status.append(message["status"])

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/plan",
        "raw_path": b"/api/plan",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", b"application/json"), *headers],
        "client": ("198.51.100.50", 4000),
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))
    return status[0]


# ------------------------------------------------------------------------ body size


def test_a_slow_upload_is_not_charged_as_planning_time(monkeypatch) -> None:
    """The hour's planning budget pays for solving, not for waiting on a caller's upload.

    It paid for both. The clock started before the body was read, so ten plans each
    trickled in over a minute spent the whole 600 s and refused planning to everyone for
    the rest of the hour. A real pause, because the defect was in what the clock measured.
    """
    client = _app(monkeypatch)
    budgets = client.app.state.budgets
    assert client.post("/api/plan", json={"seed": 13}).status_code == 200  # warm the solver

    body = json.dumps({"seed": 13}).encode()
    before = budgets._global_solve.total
    assert _post_slowly(client.app, [body[:4], body[4:]], pause=1.5) == 200
    charged = budgets._global_solve.total - before

    assert charged < 1.0, f"a 1.5 s upload was charged {charged:.2f} s of planning time"


def test_a_body_without_a_declared_length_is_still_held_to_the_size_limit(monkeypatch) -> None:
    """Chunked uploads declare no Content-Length, and the limit only read the declaration."""
    client = _app(monkeypatch, TANKERLINE_MAX_BODY_BYTES=512)
    padding = json.dumps({"seed": 13, "dispatcher_message": "x" * 4000}).encode()
    halves = [padding[:2000], padding[2000:]]
    assert _post_slowly(client.app, halves, pause=0) == 413


def test_a_body_that_trickles_in_is_given_up_on(monkeypatch) -> None:
    """The limit is on the whole body, so a byte now and then does not extend it."""
    client = _app(monkeypatch, TANKERLINE_MAX_BODY_SECONDS=1)
    body = json.dumps({"seed": 13}).encode()
    pieces = [body[i : i + 1] for i in range(len(body))]
    started = time.monotonic()
    assert _post_slowly(client.app, pieces, pause=0.3) == 408
    assert time.monotonic() - started < 2.0


def test_a_body_inside_the_time_limit_is_planned(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_MAX_BODY_SECONDS=5)
    body = json.dumps({"seed": 13}).encode()
    assert _post_slowly(client.app, [body[:4], body[4:]], pause=0.5) == 200


def test_a_server_hangs_up_on_a_caller_who_stops_sending(monkeypatch) -> None:
    """Over a real socket, because the point is that the connection is released.

    Forty of these held open would fill the live machine's request limit, and nothing ever
    ended them. A GET counts too: it can declare a body and never send it.
    """
    import socket
    import threading

    import uvicorn

    client = _app(monkeypatch, TANKERLINE_MAX_BODY_SECONDS=1)
    server = uvicorn.Server(uvicorn.Config(client.app, port=0, log_level="error", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        for request in (b"POST /api/plan", b"GET /api/scenario/13"):
            with socket.create_connection(("127.0.0.1", port), timeout=6) as caller:
                caller.sendall(request + b" HTTP/1.1\r\nHost: x\r\nContent-Length: 10\r\n\r\n{")
                answer = b""
                while piece := caller.recv(4096):  # ends only when the server hangs up
                    answer += piece
            assert answer.startswith(b"HTTP/1.1 408")
    finally:
        server.should_exit = True
        thread.join(timeout=5)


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
    assert window.allow(3, now + 10.2)


def test_the_cost_window_does_not_drift_negative() -> None:
    """Floats do not cancel exactly, and a budget that drifts down never refuses anything."""
    from tankerline.api.limits import _CostWindow

    window = _CostWindow(span_seconds=10.0)
    now = 1000.0
    for i in range(50):
        window.charge(0.1, now + i * 0.01)
    window._expire(now + 100)
    assert window.total == 0.0, f"drifted to {window.total!r} after everything expired"


def test_idle_clients_are_evicted_so_the_map_does_not_grow_forever() -> None:
    budgets = Budgets(Limits.from_env())
    budgets.check("ip:198.51.100.1", is_plan=False)
    assert budgets._seen

    import time as _time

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


# ------------------------------------------------- the client address behind a proxy
#
# Behind Fly's proxy every request arrives from the proxy's address -- measured on the live
# deployment, 98 of 100 requests as 172.16.17.186 -- so keyed on the peer, "per client"
# meant one budget for the whole public. The platform's own header fixes that, but only
# where it is switched on: everywhere else it must stay as forgeable as any other header.

FLY = {"TANKERLINE_CLIENT_IP_HEADER": "fly-client-ip"}


def test_by_default_the_platform_header_buys_nothing(monkeypatch) -> None:
    """Unconfigured, Fly-Client-IP is just another header a caller can set."""
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=2)
    _frozen(client)
    for address in ("198.51.100.1", "198.51.100.2"):
        assert client.get(GUARDED, headers={"Fly-Client-IP": address}).status_code == 200
    forged = client.get(GUARDED, headers={"Fly-Client-IP": "198.51.100.3"})
    assert forged.status_code == 429, "an unconfigured header minted a fresh budget"


def test_behind_the_proxy_each_visitor_has_their_own_budget(monkeypatch) -> None:
    """The bug on the live site: one visitor exhausting the limit locked out the next."""
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=2, **FLY)
    _frozen(client)
    first, second = {"Fly-Client-IP": "198.51.100.10"}, {"Fly-Client-IP": "203.0.113.20"}

    assert [client.get(GUARDED, headers=first).status_code for _ in range(3)] == [200, 200, 429]
    assert client.get(GUARDED, headers=second).status_code == 200, (
        "a second visitor was refused because a first one used the budget"
    )


def test_behind_the_proxy_a_visitors_own_limit_still_binds(monkeypatch) -> None:
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=2, **FLY)
    _frozen(client)
    visitor = {"Fly-Client-IP": "198.51.100.30"}
    codes = [client.get(GUARDED, headers=visitor).status_code for _ in range(4)]
    assert codes == [200, 200, 429, 429], codes


@pytest.mark.parametrize("value", [None, "", "not-an-address", "999.1.1.1", "<script>"])
def test_a_missing_or_malformed_platform_header_falls_back_to_the_peer(monkeypatch, value) -> None:
    """A malformed value must not become a fresh, empty budget of its own."""
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=2, **FLY)
    _frozen(client)
    headers = {} if value is None else {"Fly-Client-IP": value}
    assert client.get(GUARDED).status_code == 200
    assert client.get(GUARDED).status_code == 200
    assert client.get(GUARDED, headers=headers).status_code == 429, (
        f"{value!r} was treated as a new client"
    )


def test_addresses_in_one_ipv6_network_share_one_budget(monkeypatch) -> None:
    """An IPv6 subscriber holds a whole /64, so one address is not one visitor.

    Keyed per address, one person could rotate through ten addresses in their own /64 at the
    per-client limit each and fill the shared 600 a minute, locking everyone else out.
    """
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=2, **FLY)
    _frozen(client)
    codes = [
        client.get(GUARDED, headers={"Fly-Client-IP": f"2001:db8:0:7::{i:x}"}).status_code
        for i in range(1, 4)
    ]
    assert codes == [200, 200, 429], f"a new address in the same /64 bought more: {codes}"


def test_a_different_ipv6_network_is_a_different_visitor(monkeypatch) -> None:
    """Grouping must stop at the /64, or neighbours on one provider share a budget."""
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=1, **FLY)
    _frozen(client)
    assert client.get(GUARDED, headers={"Fly-Client-IP": "2001:db8:0:7::1"}).status_code == 200
    assert client.get(GUARDED, headers={"Fly-Client-IP": "2001:db8:0:8::1"}).status_code == 200


def test_an_ipv4_address_written_as_ipv6_is_still_the_same_visitor(monkeypatch) -> None:
    """`::ffff:198.51.100.9` is 198.51.100.9; spelling it differently must not reset it."""
    client = _app(monkeypatch, TANKERLINE_RATE_PER_MINUTE=1, **FLY)
    _frozen(client)
    assert client.get(GUARDED, headers={"Fly-Client-IP": "198.51.100.9"}).status_code == 200
    mapped = client.get(GUARDED, headers={"Fly-Client-IP": "::ffff:198.51.100.9"})
    assert mapped.status_code == 429


def test_the_live_deployment_switches_it_on_and_nothing_else_does() -> None:
    """On for Fly, where the proxy sets the header; off in the image everyone else runs."""
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    fly = (repo / "fly.toml").read_text(encoding="utf-8")
    assert 'TANKERLINE_CLIENT_IP_HEADER = "fly-client-ip"' in fly
    for elsewhere in ("Dockerfile", "docker-compose.yml", "render.yaml"):
        path = repo / elsewhere
        if path.exists():
            assert "TANKERLINE_CLIENT_IP_HEADER" not in path.read_text(encoding="utf-8"), (
                f"{elsewhere} trusts a client-address header on a platform that may not set it"
            )


# -------------------------------------------------------------------- published


def test_meta_publishes_every_ceiling_a_caller_is_held_to(monkeypatch) -> None:
    client = _app(
        monkeypatch,
        TANKERLINE_RATE_PER_MINUTE=7,
        TANKERLINE_PLANS_PER_HOUR=11,
        TANKERLINE_GLOBAL_RATE_PER_MINUTE=13,
        TANKERLINE_GLOBAL_SOLVE_SECONDS_PER_HOUR=17,
        TANKERLINE_MAX_BODY_SECONDS=19,
    )
    limits = client.get("/api/meta").json()["limits"]
    assert limits["max_request_seconds"] == 19
    assert limits["requests_per_minute_per_client"] == 7
    assert limits["plan_solves_per_hour_per_client"] == 11
    assert limits["requests_per_minute_all_clients"] == 13
    assert limits["plan_seconds_per_hour_all_clients"] == 17
    assert limits["auth"] == "public, read-only"
    # A caller should learn what a refusal will look like without having to earn one.
    assert "429" in limits["on_per_client_limit"]
    assert "503" in limits["on_global_limit"]


@pytest.mark.parametrize("value", ["0", "-5", "not-a-number", ""])
def test_a_nonsense_limit_falls_back_to_the_default_rather_than_disabling_the_guard(
    monkeypatch, value
) -> None:
    """`TANKERLINE_RATE_PER_MINUTE=0` must not mean "unlimited"."""
    _env(monkeypatch, TANKERLINE_RATE_PER_MINUTE=value)
    assert Limits.from_env().per_minute == 60


@pytest.mark.parametrize("value", ["maybe", "2", ""])
def test_a_nonsense_auth_flag_leaves_the_service_public_rather_than_half_configured(
    monkeypatch, value
) -> None:
    """An unparseable flag must resolve to a state somebody chose, not to a half-state."""
    _env(monkeypatch, TANKERLINE_REQUIRE_AUTH=value)
    assert Limits.from_env().require_auth is False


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
    app = create_app()
    services = app.state.services
    assert not services._retriever_tried, "the corpus is built before startup even runs"

    with TestClient(app):  # entering the context manager runs the lifespan
        assert services._retriever_tried, (
            "startup did not touch the SOP corpus, so the first request still pays for it"
        )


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


# ----------------------------------------------------------------- the phone layout


def test_the_grid_lets_its_tracks_shrink_so_a_wide_table_scrolls_instead() -> None:
    """A static proxy for something that was measured in a real 375px viewport.

    `table { min-width: 460px }` is deliberate -- eight columns of assignment do not read
    on a phone -- and `.table-scroll` exists to scroll it. But a grid item defaults to
    `min-width: auto` and refuses to shrink below its content, so that 460px propagated out
    to the shared track and THE WHOLE PAGE scrolled sideways: 599px of content in a 375px
    viewport, dragging the schematic map along at 585px even though it contains no table.

    This asserts the rule that fixes it still exists. It is a proxy, not a measurement --
    only a browser at 375px can confirm the layout, and that is where the defect was found
    and the fix verified. What this catches is somebody deleting the rule.
    """
    from pathlib import Path

    css = (
        Path(__file__).resolve().parents[1] / "src" / "tankerline" / "api" / "static" / "style.css"
    ).read_text(encoding="utf-8")

    assert "min-width: 460px" in css, (
        "the table no longer sets a min-width, so the rule below may be unnecessary -- "
        "re-measure at 375px before deleting either"
    )
    assert ".layout > *, .panel { min-width: 0; }" in css, (
        "the grid tracks can no longer shrink below their content, which puts the wide "
        "assignment table back into the page width and scrolls the whole page sideways "
        "on a phone"
    )
    assert ".table-scroll { overflow-x: auto;" in css, "the wide table has nothing to scroll inside"


def test_the_banner_is_the_first_thing_in_the_document() -> None:
    """It cannot be above the fold if something else is above it.

    Position was measured in a real 375x812 viewport -- top 0, bottom 120, fully visible
    without scrolling. This pins the structural half so a later edit cannot push a header,
    a nav or a cookie bar in front of it.
    """
    from pathlib import Path

    html = (
        Path(__file__).resolve().parents[1] / "src" / "tankerline" / "api" / "static" / "index.html"
    ).read_text(encoding="utf-8")

    body = html.split("<body>", 1)[1]
    banner = body.index('class="banner"')
    for tag in ("<header", "<main", "<nav", "<section"):
        if tag in body:
            assert body.index(tag) > banner, (
                f"{tag} appears before the NOT FOR OPERATIONAL USE banner, which is the one "
                "thing that has to be read before anything else"
            )
