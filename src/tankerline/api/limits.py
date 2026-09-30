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

import hmac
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


@dataclass(frozen=True)
class Limits:
    """Every bound a single client is held to, resolved once at startup."""

    token: str | None

    #: Requests of any kind, per client, per rolling minute.
    per_minute: int

    #: Solver runs, per client, per rolling hour. `/api/plan` is the only expensive path;
    #: capping it separately means a reader browsing the page cannot exhaust it.
    plans_per_hour: int

    #: Largest request body accepted, in bytes.
    max_body_bytes: int

    @classmethod
    def from_env(cls) -> Limits:
        token = os.environ.get("TANKERLINE_API_TOKEN", "").strip() or None
        limits = cls(
            token=token,
            per_minute=_int_env("TANKERLINE_RATE_PER_MINUTE", 60),
            plans_per_hour=_int_env("TANKERLINE_PLANS_PER_HOUR", 120),
            max_body_bytes=_int_env("TANKERLINE_MAX_BODY_BYTES", 64 * 1024),
        )
        if token is None:
            logger.warning(
                "TANKERLINE_API_TOKEN is not set: the API will answer loopback clients only. "
                "Set it before exposing this service."
            )
        return limits

    def describe(self) -> dict:
        """What a single client may consume. Printed by /api/meta and by the deploy notes."""
        return {
            "auth": "bearer token" if self.token else "loopback only (no token configured)",
            "requests_per_minute": self.per_minute,
            "plan_solves_per_hour": self.plans_per_hour,
            "max_request_bytes": self.max_body_bytes,
        }


@dataclass
class _Window:
    """Timestamps inside one rolling window. A deque so expiry is O(evicted)."""

    span_seconds: float
    hits: deque[float] = field(default_factory=deque)

    def allow(self, limit: int, now: float) -> bool:
        cutoff = now - self.span_seconds
        while self.hits and self.hits[0] <= cutoff:
            self.hits.popleft()
        if len(self.hits) >= limit:
            return False
        self.hits.append(now)
        return True

    def retry_after(self, now: float) -> int:
        if not self.hits:
            return 1
        return max(1, int(self.span_seconds - (now - self.hits[0])) + 1)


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

    def check(self, client: str, *, is_plan: bool) -> tuple[bool, str, int]:
        """(allowed, reason, retry_after_seconds)."""
        now = self._now()
        with self._lock:
            self._evict(now)
            self._seen[client] = now

            minute = self._minute.setdefault(client, _Window(60.0))
            if not minute.allow(self._limits.per_minute, now):
                return (
                    False,
                    f"rate limit: {self._limits.per_minute} requests per minute per client",
                    minute.retry_after(now),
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
                    )
        return True, "", 0


def _client_key(request: Request, limits: Limits) -> str:
    """Who is being limited.

    The token when there is one, so a shared egress IP does not make several credentialed
    callers share a budget. Otherwise the peer address. X-Forwarded-For is deliberately NOT
    trusted: it is caller-supplied, and honouring it would let anyone reset their own
    counters by changing a header.
    """
    header = request.headers.get("authorization", "")
    if limits.token and header.startswith("Bearer "):
        return f"token:{header[7:].strip()[:16]}"
    return f"ip:{request.client.host if request.client else 'unknown'}"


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
        await self.app(scope, receive, send)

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
                    return JSONResponse(
                        {
                            "detail": (
                                f"Request body exceeds {self._limits.max_body_bytes} bytes. "
                                "A scenario this large is not a demo input."
                            )
                        },
                        status_code=413,
                    )
            except ValueError:
                return JSONResponse({"detail": "Malformed Content-Length."}, status_code=400)

        allowed, reason, retry_after = self._budgets.check(
            _client_key(request, self._limits),
            is_plan=path.rstrip("/").endswith("/plan"),
        )
        if not allowed:
            return JSONResponse(
                {"detail": reason},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )

        return None

    def _authorize(self, request: Request) -> JSONResponse | None:
        if self._limits.token is None:
            host = request.client.host if request.client else ""
            if host in LOOPBACK:
                return None
            return JSONResponse(
                {
                    "detail": (
                        "This service has no API token configured, so it answers loopback "
                        "clients only. Set TANKERLINE_API_TOKEN before exposing it."
                    )
                },
                status_code=401,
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
