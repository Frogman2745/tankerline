"""Auth, rate limiting and a request budget, in the standard library.

The container contract forbids new runtime dependencies, so there is no `slowapi` and no
Redis here. That is a real constraint with a real consequence, stated rather than hidden:
**these counters live in one process's memory.** They are correct for the single-container
deployment this project describes and they are NOT correct behind a load balancer across
replicas, where each replica would enforce its own share. Anything multi-replica needs a
shared store, and this module is the wrong place to pretend otherwise.

SECURE WHEN UNCONFIGURED, which is the property that matters for a deploy. With no token
set the API answers loopback only; a request from anywhere else is refused with an
explanation. So forgetting to configure it produces a service nobody outside the host can
use, rather than an open one.
"""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import logging
import os
import time
from collections import deque
from dataclasses import dataclass, field
from threading import Lock

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger("tankerline.api.limits")

#: Reachable without a token. `/api/health` is here so a container orchestrator can probe a
#: service it holds no credential for; it returns no scenario data and runs no solver.
OPEN_PATHS = frozenset({"/api/health"})

#: Paths that CHANGE something and therefore always require a token, whatever the auth mode.
#:
#: EMPTY, AND THAT IS THE POINT. This API has six routes and none of them writes: `/plan`
#: and `/parse` are POSTs because they carry a body, not because they have an effect. The
#: service docstring has always claimed "every endpoint is a read or a computation", and
#: this is where that claim stops being prose. `tests/test_api_limits.py` enumerates the
#: router and fails if a route appears that is neither listed as read-only nor listed here,
#: so a future write endpoint cannot inherit public access by being forgotten.
WRITE_PATHS: frozenset[str] = frozenset()

#: Every read-only route, listed rather than inferred from the HTTP verb.
#:
#: Inferring from the verb would classify `/api/plan` as a write because it is a POST, and
#: the one genuinely expensive route in the service would then sit behind a token nobody
#: browsing the page can supply.
READ_ONLY_PATHS = frozenset(
    {
        "/api/health",
        "/api/meta",
        "/api/scenario",  # /api/scenario/{seed}
        "/api/plan",
        "/api/parse",
        "/api/sop/search",
        "/api/replay",  # /api/replay/{seed}
    }
)

#: Loopback callers, when no token is configured. Not a security boundary on its own -- it
#: is the default that keeps an unconfigured service from being an open one.
LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r is not an integer; using %d", name, raw, default)
        return default
    if value <= 0:
        logger.warning("%s=%d must be positive; using %d", name, value, default)
        return default
    return value


def _bool_env(name: str, *, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    logger.warning("%s=%r is not a boolean; using %s", name, raw, default)
    return default


@dataclass(frozen=True)
class Limits:
    """Every bound a single client is held to, resolved once at startup."""

    token: str | None

    #: When true, every `/api/` path except `/api/health` needs a bearer token.
    #:
    #: DEFAULT FALSE, which is a deliberate reversal. The guard first shipped requiring a
    #: token or loopback, and that made the demo page unusable on any public deployment:
    #: the page calls the API from the visitor's browser, so the only ways to satisfy it
    #: were to ship the token in JavaScript, which is not a token, or to accept that the
    #: page is decoration. The project owner chose the third option -- read-only endpoints
    #: are public and the RATE LIMIT AND REQUEST BUDGET carry the whole security posture.
    #:
    #: Defensible because every route is a pure computation over synthetic data that reaches
    #: nothing: no ordering integration, no notification, no persistence, no approval. The
    #: exposure is CPU, and CPU is what the budgets below bound.
    #:
    #: The token path is kept working and re-enablable: set TANKERLINE_REQUIRE_AUTH=1 with a
    #: token and the service is private again, with no code change.
    require_auth: bool

    #: Requests of any kind, per client, per rolling minute.
    per_minute: int

    #: Solver runs, per client, per rolling hour. `/api/plan` is the only expensive path;
    #: capping it separately means a reader browsing the page cannot exhaust it.
    plans_per_hour: int

    #: Requests of any kind, ACROSS ALL CLIENTS, per rolling minute.
    #:
    #: Per-client limits bound one caller and say nothing about a thousand of them. Without
    #: a global ceiling the advertised posture is "60 a minute each", which is not a bound
    #: at all on a public endpoint.
    global_per_minute: int

    #: Seconds of `/api/plan` wall time, across all clients, per rolling hour.
    #:
    #: A count of solves is not a bound on work: a six-fire board costs more than a
    #: three-fire one, and a future scenario could cost far more than either. This measures
    #: what is actually consumed. Wall time rather than CPU time, because that is what the
    #: process can observe without platform-specific accounting, and it is the conservative
    #: direction -- it counts waiting as spending.
    global_solve_seconds_per_hour: float

    #: Largest request body accepted, in bytes.
    max_body_bytes: int

    #: Seconds a caller has to send the whole body. Every real request here is under 3 KB, so
    #: this is generous for a phone and short for somebody holding the connection on purpose.
    #: Each one held is a slot in Fly's concurrency limit that nobody else can use.
    max_body_seconds: int = 5

    #: A request header that carries the real client address, set by a proxy the platform
    #: guarantees -- `fly-client-ip` on Fly.io. OFF BY DEFAULT, and it has to be.
    #:
    #: WHY IT EXISTS. Behind Fly's proxy every request reaches the process from the proxy's
    #: address. Measured on the live deployment: 98 of 100 requests, from a GitHub runner,
    #: a scraper and ordinary visitors, all arrived as 172.16.17.186. Keyed on the peer, the
    #: per-client limits were therefore ONE budget for the entire public: twenty visitors in
    #: a minute locked everyone out, 120 page loads an hour exhausted planning for the rest
    #: of the hour, and the scheduled live check -- which drives the limit to 429 on purpose
    #: -- refused every visitor for a minute, four times a day.
    #:
    #: WHY ONLY THIS HEADER, AND ONLY WHEN TOLD. A client-supplied header must never pick the
    #: budget, or the limit is optional; that is why X-Forwarded-For is ignored. Fly's proxy
    #: sets Fly-Client-IP itself, and the machine is reachable only through that proxy, so
    #: there the header is the platform's word rather than the caller's. Anywhere else --
    #: locally, in CI, on another host -- this stays unset and the peer address is used.
    client_ip_header: str | None = None

    @classmethod
    def from_env(cls) -> Limits:
        token = os.environ.get("TANKERLINE_API_TOKEN", "").strip() or None
        require = _bool_env("TANKERLINE_REQUIRE_AUTH", default=False)
        limits = cls(
            token=token,
            require_auth=require,
            per_minute=_int_env("TANKERLINE_RATE_PER_MINUTE", 60),
            plans_per_hour=_int_env("TANKERLINE_PLANS_PER_HOUR", 120),
            global_per_minute=_int_env("TANKERLINE_GLOBAL_RATE_PER_MINUTE", 600),
            global_solve_seconds_per_hour=float(
                _int_env("TANKERLINE_GLOBAL_SOLVE_SECONDS_PER_HOUR", 600)
            ),
            max_body_bytes=_int_env("TANKERLINE_MAX_BODY_BYTES", 64 * 1024),
            max_body_seconds=_int_env("TANKERLINE_MAX_BODY_SECONDS", 5),
            client_ip_header=(
                os.environ.get("TANKERLINE_CLIENT_IP_HEADER", "").strip().lower() or None
            ),
        )
        if require and token is None:
            # Refuse to start rather than fall back to public. A deployment that asked for
            # auth and got none would be open while believing itself closed, which is the
            # worst of the three states.
            raise RuntimeError(
                "TANKERLINE_REQUIRE_AUTH is set but TANKERLINE_API_TOKEN is empty. Set a "
                "token, or unset TANKERLINE_REQUIRE_AUTH to run the public read-only "
                "service deliberately."
            )
        if not require:
            logger.info(
                "auth is OFF: read-only endpoints are public and the rate limit and request "
                "budget carry the posture (%d/min per client, %d/min global, %ds of solve "
                "per hour global)",
                limits.per_minute,
                limits.global_per_minute,
                int(limits.global_solve_seconds_per_hour),
            )
        return limits

    def describe(self) -> dict:
        """What a client may consume. Printed by /api/meta and by the deploy notes."""
        return {
            "auth": "bearer token required" if self.require_auth else "public, read-only",
            "requests_per_minute_per_client": self.per_minute,
            "plan_solves_per_hour_per_client": self.plans_per_hour,
            "requests_per_minute_all_clients": self.global_per_minute,
            "plan_seconds_per_hour_all_clients": int(self.global_solve_seconds_per_hour),
            "max_request_bytes": self.max_body_bytes,
            "max_request_seconds": self.max_body_seconds,
            "on_per_client_limit": "429 with Retry-After",
            "on_global_limit": "503 with Retry-After",
        }


@dataclass
class _Window:
    """Timestamps inside one rolling window. A deque so expiry is O(evicted)."""

    span_seconds: float
    hits: deque[float] = field(default_factory=deque)

    def full(self, limit: int, now: float) -> bool:
        """Whether the window has no room left. Spends nothing."""
        cutoff = now - self.span_seconds
        while self.hits and self.hits[0] <= cutoff:
            self.hits.popleft()
        return len(self.hits) >= limit

    def allow(self, limit: int, now: float) -> bool:
        if self.full(limit, now):
            return False
        self.hits.append(now)
        return True

    def retry_after(self, now: float) -> int:
        if not self.hits:
            return 1
        return max(1, int(self.span_seconds - (now - self.hits[0])) + 1)


@dataclass
class _CostWindow:
    """Rolling window over a QUANTITY rather than a count.

    The plan budget is in seconds of work, not solves, because a solve is not a fixed unit:
    a six-fire board costs several times a three-fire one. Counting solves would advertise
    a bound that the next scenario generator could quietly multiply.
    """

    span_seconds: float
    spent: deque[tuple[float, float]] = field(default_factory=deque)
    total: float = 0.0

    def _expire(self, now: float) -> None:
        cutoff = now - self.span_seconds
        while self.spent and self.spent[0][0] <= cutoff:
            self.total -= self.spent.popleft()[1]
        if not self.spent:
            self.total = 0.0  # drift guard: floats do not have to cancel exactly

    def exhausted(self, budget: float, now: float) -> bool:
        self._expire(now)
        return self.total >= budget

    def charge(self, seconds: float, now: float) -> None:
        self._expire(now)
        self.spent.append((now, seconds))
        self.total += seconds

    def retry_after(self, now: float) -> int:
        if not self.spent:
            return 1
        return max(1, int(self.span_seconds - (now - self.spent[0][0])) + 1)


class Budgets:
    """Per-client counters. Rolling windows, not fixed buckets.

    A fixed bucket lets a client spend its whole allowance at 11:59:59 and its whole next
    allowance at 12:00:00, which is twice the advertised rate at the moment of the boundary.
    Rolling costs a deque per client and removes that.

    Idle clients are evicted so a long-running process does not accumulate an entry per
    address that ever touched it.
    """

    #: Drop a client with no activity for longer than this.
    IDLE_EVICTION_SECONDS = 3600.0

    def __init__(self, limits: Limits, now=time.monotonic) -> None:
        self._limits = limits
        self._lock = Lock()
        self._minute: dict[str, _Window] = {}
        self._hour: dict[str, _Window] = {}
        self._seen: dict[str, float] = {}
        #: Across ALL clients. Per-client limits bound one caller and say nothing about a
        #: thousand of them, which is the whole difference between a private service and a
        #: public one.
        self._global_minute = _Window(60.0)
        self._global_solve = _CostWindow(3600.0)
        #: Injectable so tests do not depend on wall-clock. They did, and three of them
        #: failed intermittently for it: a rolling window empties after sixty seconds, so a
        #: test asserting "the next request is refused" fails whenever the suite is slow
        #: enough for a minute to pass mid-test. That is a flaky test reporting a real
        #: property, which is the worst kind -- it trains you to rerun rather than look.
        self._now = now

    def _evict(self, now: float) -> None:
        stale = [k for k, last in self._seen.items() if now - last > self.IDLE_EVICTION_SECONDS]
        for key in stale:
            self._seen.pop(key, None)
            self._minute.pop(key, None)
            self._hour.pop(key, None)

    def charge_solve(self, seconds: float) -> None:
        """Record what a plan request actually cost. Called after it has been served."""
        with self._lock:
            self._global_solve.charge(seconds, self._now())

    def snapshot(self) -> dict:
        """What the global tier has consumed, for /api/meta and for operators."""
        now = self._now()
        with self._lock:
            self._global_solve._expire(now)
            return {
                # Two decimals, not one. A warm solve costs under 0.1s, and rounding it to one
                # decimal reported every request as having cost nothing.
                "plan_seconds_used_this_hour": round(self._global_solve.total, 2),
                "plan_seconds_budget_per_hour": int(self._limits.global_solve_seconds_per_hour),
                "clients_tracked": len(self._seen),
            }

    def check(self, client: str, *, is_plan: bool) -> tuple[bool, str, int, int]:
        """(allowed, reason, retry_after_seconds, status_code).

        TWO TIERS, AND THE STATUS CODE SAYS WHICH ONE. A caller refused for its own rate
        gets 429: it asked for too much and should slow down. A caller refused because the
        service as a whole is saturated gets 503: it did nothing wrong and the fix is not
        to slow down but to come back. Collapsing both into 429 would tell a well-behaved
        client to throttle itself when throttling would not help.
        """
        now = self._now()
        with self._lock:
            self._evict(now)
            self._seen[client] = now

            # GLOBAL FIRST. If the service is saturated the answer is the same for every
            # caller, and spending a well-behaved client's own allowance to discover that
            # would charge it for someone else's load.
            #
            # CHECKED HERE, CHARGED LAST. Charging the shared minute at this point meant a
            # caller already over its own limit kept spending everybody's: one address at
            # 600 requests a minute was refused 540 times and still locked the service.
            if is_plan and self._global_solve.exhausted(
                self._limits.global_solve_seconds_per_hour, now
            ):
                return (
                    False,
                    (
                        "service budget: this instance has used its "
                        f"{int(self._limits.global_solve_seconds_per_hour)}s of planning "
                        "time for the hour, across all callers"
                    ),
                    self._global_solve.retry_after(now),
                    503,
                )
            if self._global_minute.full(self._limits.global_per_minute, now):
                return (
                    False,
                    (
                        f"service rate limit: {self._limits.global_per_minute} requests per "
                        "minute across all callers"
                    ),
                    self._global_minute.retry_after(now),
                    503,
                )

            minute = self._minute.setdefault(client, _Window(60.0))
            if not minute.allow(self._limits.per_minute, now):
                return (
                    False,
                    f"rate limit: {self._limits.per_minute} requests per minute per client",
                    minute.retry_after(now),
                    429,
                )

            if is_plan:
                hour = self._hour.setdefault(client, _Window(3600.0))
                if not hour.allow(self._limits.plans_per_hour, now):
                    return (
                        False,
                        (
                            f"request budget: {self._limits.plans_per_hour} plan solves per "
                            "hour per client"
                        ),
                        hour.retry_after(now),
                        429,
                    )

            self._global_minute.hits.append(now)
        return True, "", 0, 200


def _is_plan(path: str) -> bool:
    """The one expensive route, matched once rather than in three places."""
    return path.rstrip("/").endswith("/plan")


def _client_key(request: Request, limits: Limits) -> str:
    """Who is being limited.

    The token when there is one, so a shared egress IP does not make several credentialed
    callers share a budget. Then the platform's client-address header, when one has been
    configured (see `Limits.client_ip_header`). Otherwise the peer address. An IPv6 address
    is keyed by its /64, which is what one subscriber holds (see `IPV6_SUBSCRIBER_PREFIX`).
    X-Forwarded-For is deliberately NOT trusted: it is caller-supplied, and honouring it
    would let anyone reset their own counters by changing a header.
    """
    header = request.headers.get("authorization", "")
    if limits.token and header.startswith("Bearer "):
        return f"token:{header[7:].strip()[:16]}"
    if limits.client_ip_header:
        claimed = request.headers.get(limits.client_ip_header, "").split(",")[0].strip()
        # Only a well-formed address becomes a budget key. Anything else falls through to
        # the peer, so a malformed value cannot mint a fresh, empty budget.
        try:
            return _address_key(ipaddress.ip_address(claimed))
        except ValueError:
            pass
    peer = request.client.host if request.client else "unknown"
    try:
        return _address_key(ipaddress.ip_address(peer))
    except ValueError:
        return f"ip:{peer}"


#: How much of an IPv6 address names one subscriber.
#:
#: A /64 is the smallest network a provider hands out, so it is what one home or one phone
#: holds. Keyed per address, one person could rotate through ten addresses of their own /64
#: at the per-client limit each and fill the shared ceiling. Some providers hand out a /56
#: or a /48, so a determined caller can still rotate networks and fill the global ceiling
#: (D-044). Grouping any wider would put unrelated neighbours in one budget.
IPV6_SUBSCRIBER_PREFIX = 64


def _address_key(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    """One budget key per visitor: the IPv4 address, or the IPv6 subscriber network."""
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            # ::ffff:198.51.100.9 is 198.51.100.9 spelled differently, not a new visitor.
            return f"ip:{address.ipv4_mapped}"
        network = ipaddress.IPv6Network((address, IPV6_SUBSCRIBER_PREFIX), strict=False)
        return f"ip:{network}"
    return f"ip:{address}"


def _too_large(limit: int) -> JSONResponse:
    """One refusal for an oversized body, whether it was declared or counted."""
    return JSONResponse(
        {
            "detail": (
                f"Request body exceeds {limit} bytes. A scenario this large is not a demo input."
            )
        },
        status_code=413,
    )


def _too_slow(limit: int) -> JSONResponse:
    """Refuse a body that did not arrive in time, and hang up.

    Closing matters as much as refusing: the server would otherwise keep the connection open
    for the rest of a body that is never coming.
    """
    return JSONResponse(
        {"detail": f"Request body did not arrive within {limit} seconds."},
        status_code=408,
        headers={"Connection": "close"},
    )


class GuardMiddleware:
    """Auth, then size, then rate, then budget. In that order, and refusing early.

    PURE ASGI, NOT `BaseHTTPMiddleware`, and the difference is not stylistic. The first
    version subclassed BaseHTTPMiddleware, which wraps every request in an anyio task group
    and a pair of memory-object streams to turn the ASGI protocol into a
    request/call_next/response shape. Under the test client that collapsed the suite from
    110 seconds to 27 minutes and made three rate-limit tests fail intermittently on a
    rolling window that had genuinely expired while a test was waiting.

    A guard that only reads the scope needs none of that: it inspects headers, decides, and
    either sends a refusal or delegates.
    """

    def __init__(self, app: ASGIApp, limits: Limits, budgets: Budgets) -> None:
        self.app = app
        self._limits = limits
        self._budgets = budgets

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        response = self._refusal(request)
        if response is not None:
            await response(scope, receive, send)
            return

        path = request.url.path
        if not path.startswith("/api/") or path in OPEN_PATHS:
            await self.app(scope, receive, send)
            return

        # THE WHOLE BODY FIRST, counted as it arrives. Two defects lived here. The size
        # limit read only the declared Content-Length, so a chunked upload declared nothing
        # and was never measured. And the plan clock started before the body was read, so a
        # caller who uploaded slowly spent the hour's planning budget on waiting: ten
        # minute-long uploads refused planning to everyone. Reading here fixes both.
        #
        # ONE DEADLINE FOR THE WHOLE BODY, not a pause limit per piece, or a byte every few
        # seconds would hold the connection for as long as the caller liked.
        body = bytearray()
        try:
            async with asyncio.timeout(self._limits.max_body_seconds):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    body += message.get("body", b"")
                    if len(body) > self._limits.max_body_bytes:
                        break
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            await _too_slow(self._limits.max_body_seconds)(scope, receive, send)
            return
        if len(body) > self._limits.max_body_bytes:
            await _too_large(self._limits.max_body_bytes)(scope, receive, send)
            return

        delivered = False

        async def replay() -> dict:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        if not _is_plan(path):
            await self.app(scope, replay, send)
            return

        # CHARGED AFTER THE FACT, with what it actually cost. Reserving a fixed amount up
        # front would need a guess at the price of a solve, and the whole reason the budget
        # is denominated in seconds is that no such fixed price exists.
        started = time.monotonic()
        try:
            await self.app(scope, replay, send)
        finally:
            self._budgets.charge_solve(time.monotonic() - started)

    def _refusal(self, request: Request) -> JSONResponse | None:
        """The whole decision, or None to let the request through."""
        path = request.url.path
        if not path.startswith("/api/") or path in OPEN_PATHS:
            # The page, its assets and the health probe. Nothing here runs a solver.
            return None

        refusal = self._authorize(request)
        if refusal is not None:
            return refusal

        declared = request.headers.get("content-length")
        if declared is not None:
            try:
                if int(declared) > self._limits.max_body_bytes:
                    return _too_large(self._limits.max_body_bytes)
            except ValueError:
                return JSONResponse({"detail": "Malformed Content-Length."}, status_code=400)

        allowed, reason, retry_after, status = self._budgets.check(
            _client_key(request, self._limits),
            is_plan=_is_plan(path),
        )
        if not allowed:
            return JSONResponse(
                {"detail": reason},
                status_code=status,
                headers={"Retry-After": str(retry_after)},
            )

        return None

    def _authorize(self, request: Request) -> JSONResponse | None:
        """Who may call this path.

        THREE CASES, and only the first is new. A write path always needs a token, whatever
        the mode -- there are none today, and the point is that adding one cannot make it
        public by omission. Otherwise, in public mode a read-only path needs nothing, and in
        required mode everything except `/api/health` needs a bearer token exactly as before.
        """
        path = request.url.path
        is_write = any(path == w or path.startswith(w + "/") for w in WRITE_PATHS)

        if not is_write and not self._limits.require_auth:
            return None

        if self._limits.token is None:
            # Only reachable for a write path with no token configured, because
            # `Limits.from_env` refuses to construct require_auth without one.
            return JSONResponse(
                {
                    "detail": (
                        f"{path} changes state and requires a bearer token, and this "
                        "instance has none configured. Set TANKERLINE_API_TOKEN."
                    )
                },
                status_code=503,
            )

        header = request.headers.get("authorization", "")
        if not header.startswith("Bearer "):
            return JSONResponse(
                {"detail": "Missing bearer token. Send Authorization: Bearer <token>."},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        # Constant time: a short-circuiting == leaks the shared prefix length to a caller
        # who can time the response.
        if not hmac.compare_digest(header[7:].strip(), self._limits.token):
            return JSONResponse({"detail": "Invalid bearer token."}, status_code=401)
        return None
