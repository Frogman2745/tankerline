"""API endpoints.

Every route is a read or a computation. None of them changes anything outside this
process, and none of them approves a plan.
"""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Query, Request

from tankerline import __version__
from tankerline.api.models import (
    Citation,
    MetaResponse,
    ParseRequest,
    ParseResponse,
    PlanRequest,
    PlanResponse,
    ProvenanceSummary,
    SopSearchResponse,
    SourceSummary,
)
from tankerline.domain.audit import digest_of_file
from tankerline.domain.incident import DemandCapRequiredError
from tankerline.domain.scenario import Scenario
from tankerline.generator.synthetic import generate_scenario
from tankerline.nl.parser import ConstraintParser, apply_to_scenario
from tankerline.nl.providers.pattern_provider import PatternProvider
from tankerline.run import run_allocation

router = APIRouter()

MAX_SEED = 1_000_000


def _services(request: Request):
    return request.app.state.services


def _resolve_scenario(
    scenario: Scenario | None, seed: int | None, use_real_bases: bool
) -> Scenario:
    """Build the scenario a request refers to."""
    if scenario is not None:
        return scenario

    assert seed is not None
    if not 0 <= seed <= MAX_SEED:
        raise HTTPException(422, f"seed must be between 0 and {MAX_SEED}")

    try:
        return generate_scenario(seed, use_real_bases=use_real_bases)
    except FileNotFoundError as error:
        # Real bases need ingested FAA coordinates. Say so instead of 500-ing.
        raise HTTPException(
            409,
            f"real bases are unavailable: {error}. Run scripts/ingest_faa_apt.py, or "
            "request use_real_bases=false.",
        ) from error


def _provenance(services, scenario: Scenario) -> ProvenanceSummary:
    cited = set(scenario.all_cited_sources(scenario.default_field_source))
    for aircraft in scenario.aircraft:
        cited |= set(aircraft.all_cited_sources(scenario.default_field_source))
    for site in scenario.sites:
        cited |= set(site.all_cited_sources(scenario.default_field_source))

    known = {s.source_id for s in services.catalog.sources}
    return ProvenanceSummary(
        unverified_sources_cited=services.catalog.unverified_among(sorted(cited & known)),
        placeholder_parameters=len(services.params.placeholders()),
        total_parameters=len(list(services.params.iter_leaves())),
        scenario_is_synthetic=scenario.is_synthetic,
    )


# ------------------------------------------------------------------ health / meta


@router.get("/health")
async def health() -> dict:
    return {"status": "ok", "version": __version__, "not_for_operational_use": True}


@router.get("/meta", response_model=MetaResponse)
async def meta(request: Request) -> MetaResponse:
    """What this instance is running, and what it is not.

    The digests pin exactly which configuration produced any plan from this service, so a
    result can never be attributed to the wrong parameters.
    """
    services = _services(request)

    from tankerline.config.parameters import DEFAULT_PARAMETERS_PATH
    from tankerline.config.rules import DEFAULT_RULES_PATH
    from tankerline.domain.provenance import DEFAULT_CATALOG_PATH

    provider = PatternProvider()

    limits = getattr(request.app.state, "limits", None)

    return MetaResponse(
        version=__version__,
        limits=limits.describe() if limits is not None else {},
        ops_parameters_digest=digest_of_file(DEFAULT_PARAMETERS_PATH),
        supervision_rules_digest=digest_of_file(DEFAULT_RULES_PATH),
        source_catalog_digest=digest_of_file(DEFAULT_CATALOG_PATH),
        placeholder_parameters=len(services.params.placeholders()),
        total_parameters=len(list(services.params.iter_leaves())),
        supervision_rules=len(services.ruleset.rules),
        policy_profile=services.ruleset.policy_profile.value,
        sources=tuple(
            SourceSummary(
                source_id=s.source_id,
                title=s.document_title,
                verification_status=s.verification_status.value,
                verified_by=s.verified_by,
                url=s.url,
            )
            for s in services.catalog.sources
            if s.verification_status.value != "NOT_APPLICABLE"
        ),
        sop_corpus_available=services.retriever is not None,
        llm_provider_available=provider.is_available(),
    )


# ------------------------------------------------------------------ scenarios


@router.get("/scenario/{seed}", response_model=Scenario)
async def scenario(
    seed: int,
    use_real_bases: bool = Query(False),
) -> Scenario:
    """A reproducible synthetic scenario. The same seed always yields the same board."""
    return _resolve_scenario(None, seed, use_real_bases)


# ------------------------------------------------------------------ planning


@router.post("/plan", response_model=PlanResponse)
async def plan(request: Request, body: PlanRequest) -> PlanResponse:
    """Produce a baseline plan, an optimized plan, and the deviations between them.

    When ``dispatcher_message`` is supplied it is parsed into constraints first. Only
    constraints that survive validation are applied; the rest are returned as rejections,
    because a silently dropped instruction is one the dispatcher believes was understood.
    """
    services = _services(request)
    scenario = _resolve_scenario(body.scenario, body.seed, body.use_real_bases)

    parse_result = None
    if body.dispatcher_message:
        parser = ConstraintParser(PatternProvider(), services.params)
        parse_result = parser.parse(body.dispatcher_message, scenario)
        scenario = apply_to_scenario(scenario, parse_result)

    started = time.perf_counter()
    try:
        result = run_allocation(scenario, services.params, services.ruleset, services.catalog)
    except DemandCapRequiredError as error:
        # A scenario that states no bound on what an incident can absorb is refused
        # rather than planned with an uncapped objective.
        raise HTTPException(422, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    elapsed = (time.perf_counter() - started) * 1000.0

    return PlanResponse(
        scenario_id=scenario.scenario_id,
        result=result,
        provenance=_provenance(services, scenario),
        parse=parse_result,
        solve_ms=round(elapsed, 1),
    )


# ------------------------------------------------------------------ parsing


@router.post("/parse", response_model=ParseResponse)
async def parse(request: Request, body: ParseRequest) -> ParseResponse:
    """Turn dispatcher prose into validated constraints.

    The parser cannot emit an assignment: ``ConstraintKind`` has no value that expresses
    one, so no message can make this endpoint allocate an aircraft.
    """
    services = _services(request)
    scenario = _resolve_scenario(body.scenario, body.seed, body.use_real_bases)

    parser = ConstraintParser(PatternProvider(), services.params)
    return ParseResponse(
        scenario_id=scenario.scenario_id,
        parse=parser.parse(body.message, scenario),
    )


# ------------------------------------------------------------------ SOP retrieval


@router.get("/sop/search", response_model=SopSearchResponse)
async def sop_search(
    request: Request,
    q: str = Query(min_length=1, description="An SOP question."),
    limit: int = Query(5, ge=1, le=20),
) -> SopSearchResponse:
    """Answer an SOP question with citations, or admit there is no answer."""
    services = _services(request)
    retriever = services.retriever

    if retriever is None:
        raise HTTPException(
            503,
            "The SOP corpus is not loaded. Fetch the public source documents first: "
            "python scripts/fetch_sources.py",
        )

    hits = retriever.search(q, limit=limit)
    if not hits:
        return SopSearchResponse(
            query=q,
            retriever=retriever.name,
            no_answer=True,
            note=(
                "Nothing in the indexed documents matches this question. Citing an "
                "arbitrary page would be worse than saying so."
            ),
        )

    return SopSearchResponse(
        query=q,
        retriever=retriever.name,
        results=tuple(
            Citation(
                source_id=hit.chunk.source_id,
                page=hit.chunk.citation_page,
                citation=hit.citation(),
                text=hit.chunk.text,
                score=round(hit.score, 4),
                retriever=hit.retriever,
            )
            for hit in hits
        ),
    )
