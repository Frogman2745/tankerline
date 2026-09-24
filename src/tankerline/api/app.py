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
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from tankerline import __version__
from tankerline.config.parameters import OpsParameters
from tankerline.config.rules import RuleSet
from tankerline.domain.provenance import SourceCatalog

logger = logging.getLogger("tankerline.api")

STATIC_DIR = Path(__file__).resolve().parent / "static"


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

    from tankerline.api.routes import router

    app.include_router(router, prefix="/api")

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

        @app.get("/", include_in_schema=False)
        async def index() -> FileResponse:
            return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
