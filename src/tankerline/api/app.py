"""The HTTP service.

An API over an allocator is where "decision support" quietly becomes "dispatch system",
so a few things are settled here rather than left to convention:

* **Nothing here executes anything.** Every endpoint is a read or a computation. There is
  no ordering integration, no notification, no side effect that reaches the world.
* **There is no approve endpoint.** See ``models.ApprovalState``.
* **The disclaimer travels in the payload**, not only on the page, because JSON outlives
  the page that fetched it.

Configuration is loaded once at startup and shared: it is read-only, and reloading YAML
per request would be both slower and a way for a service to answer two requests from two
different configurations. The SOP corpus is loaded lazily because it needs PDFs that may
not be present, and its absence must degrade the service rather than prevent it starting.
"""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response

from tankerline import __version__
from tankerline.api.limits import Budgets, GuardMiddleware, Limits
from tankerline.config.parameters import OpsParameters
from tankerline.config.rules import RuleSet
from tankerline.domain.provenance import SourceCatalog

logger = logging.getLogger("tankerline.api")

STATIC_DIR = Path(__file__).resolve().parent / "static"


#: "Store it, but ask before using it." NOT "do not store it" -- the name is misleading
#: and the distinction is the whole point: with the ETag that StaticFiles already sends,
#: a repeat visit is a conditional request that comes back 304 with no body.
#:
#: WHY THIS EXISTS. StaticFiles sends ETag and Last-Modified and no Cache-Control at all,
#: which leaves the browser to invent a freshness lifetime -- the common heuristic is a
#: tenth of the file's age, so an asset that has been live for a month is treated as fresh
#: for three days. The page is one HTML file plus one script, and they are deployed
#: together: a visitor holding the previous app.js against the new index.html gets a page
#: that renders its shell, solves a plan, and then draws none of the panels, with nothing
#: in the console to say why. That is not hypothetical; it is what the browser did
#: immediately after the deploy that prompted this.
#:
#: The cost is one conditional request per asset per visit, against a service that is
#: asleep most of the time and solves a CP-SAT model on the next breath. Correctness is
#: worth more here than a saved round trip.
NO_CACHE = "no-cache"


class RevalidatingStaticFiles(StaticFiles):
    """StaticFiles, with a Cache-Control that forces revalidation."""

    def file_response(self, *args: object, **kwargs: object) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = NO_CACHE
        return response


@dataclass
class Services:
    """Everything the routes need, built once."""

    params: OpsParameters
    ruleset: RuleSet
    catalog: SourceCatalog
    _retriever: object | None = field(default=None, repr=False)
    _retriever_tried: bool = field(default=False, repr=False)

    @classmethod
    def build(cls) -> Services:
        return cls(
            params=OpsParameters.load(),
            ruleset=RuleSet.load(),
            catalog=SourceCatalog.load(),
        )

    @property
    def retriever(self):
        """The SOP retriever, or ``None`` when its documents are absent.

        Built on first use. The PDFs are fetched separately and are legitimately missing
        in a fresh checkout, so this degrades the SOP endpoint rather than stopping the
        service from starting.
        """
        if self._retriever_tried:
            return self._retriever

        self._retriever_tried = True
        try:
            from tankerline.sop.retrieve import SopRetriever

            self._retriever = SopRetriever.build()
            logger.info("SOP corpus loaded: %d chunks", len(self._retriever.chunks))
        except Exception as error:
            logger.warning("SOP corpus unavailable: %s", error)
            self._retriever = None
        return self._retriever


#: How many problems a refusal lists, and how much of each. The default reply repeats every
#: problem and everything that was sent: 64 KiB of empty records came back as 21 MB.
MAX_ERRORS_LISTED = 5
MAX_ERROR_TEXT = 200


async def refuse_briefly(request: Request, error: RequestValidationError) -> JSONResponse:
    """Say what was wrong with a request, in a short reply that never repeats the input."""
    problems = error.errors()
    detail = [
        {
            "loc": [part if isinstance(part, int) else str(part)[:80] for part in p["loc"][:6]],
            "msg": str(p["msg"])[:MAX_ERROR_TEXT],
            "type": p["type"],
        }
        for p in problems[:MAX_ERRORS_LISTED]
    ]
    if len(problems) > MAX_ERRORS_LISTED:
        more = len(problems) - MAX_ERRORS_LISTED
        detail.append({"loc": ["body"], "msg": f"and {more} more", "type": "truncated"})
    return JSONResponse({"detail": detail}, status_code=422)


def create_app() -> FastAPI:
    services = Services.build()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        placeholders = len(services.params.placeholders())
        logger.info(
            "tankerline %s starting - NOT FOR OPERATIONAL USE - %d placeholder parameters",
            __version__,
            placeholders,
        )
        # WARM THE SOP CORPUS BEFORE SERVING. Building the index takes about eight seconds
        # with the documents present, and `/api/meta` reads one boolean off it --
        # `sop_corpus_available` -- which was enough to make the FIRST VISITOR to the page
        # wait those eight seconds on a metadata call. Paying it during startup moves the
        # cost to where nobody is waiting on it, and a container that gates traffic on
        # startup will not route until it is done. Absent documents still just log and
        # continue, so this cannot stop the service coming up.
        started = time.perf_counter()
        retriever = services.retriever
        logger.info(
            "SOP corpus %s in %.1fs",
            "ready" if retriever is not None else "unavailable",
            time.perf_counter() - started,
        )
        yield

    app = FastAPI(
        title="Tankerline",
        version=__version__,
        lifespan=lifespan,
        description=(
            "**NOT FOR OPERATIONAL USE.** An initial-attack aerial resource allocation "
            "copilot. Every response is a proposal for a qualified human to evaluate.\n\n"
            "A deterministic CP-SAT solver produces all assignments. The language model "
            "parses dispatcher prose into validated constraints and answers SOP questions "
            "with citations; it never allocates aircraft. No endpoint approves a plan, "
            "and none has any effect outside this process."
        ),
    )

    app.state.services = services
    app.add_exception_handler(RequestValidationError, refuse_briefly)

    # Auth, rate limit and request budget, before anything reaches a route. Secure when
    # unconfigured: with no TANKERLINE_API_TOKEN the API answers loopback only, so a deploy
    # that forgets to set one is unusable from outside rather than open.
    limits = Limits.from_env()
    budgets = Budgets(limits)
    app.state.limits = limits
    # Exposed so a test can drive the clock rather than wait on one.
    app.state.budgets = budgets
    app.add_middleware(GuardMiddleware, limits=limits, budgets=budgets)

    from tankerline.api.routes import router

    app.include_router(router, prefix="/api")

    if STATIC_DIR.exists():
        app.mount("/static", RevalidatingStaticFiles(directory=STATIC_DIR), name="static")

        @app.get("/", include_in_schema=False)
        async def index() -> FileResponse:
            return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": NO_CACHE})

    return app


app = create_app()
