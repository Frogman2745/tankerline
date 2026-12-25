"""API endpoints.

Every route is a read or a computation. None of them changes anything outside this
process, and none of them approves a plan.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Path, Query, Request

from tankerline import __version__
from tankerline.api.models import (
    MAX_QUESTION_CHARS,
    Citation,
    MetaResponse,
    ParseRequest,
    ParseResponse,
    PlanRequest,
    PlanResponse,
    ProvenanceSummary,
    ReplayCaseView,
    ReplayJudgmentView,
    ReplayResponse,
    ReplayTally,
    SopSearchResponse,
    SourceSummary,
)
from tankerline.domain.audit import digest_of_file
from tankerline.domain.incident import DemandCapRequiredError
from tankerline.domain.scenario import Scenario
from tankerline.generator.synthetic import generate_scenario
from tankerline.nl.parser import ConstraintParser, apply_to_scenario
from tankerline.nl.providers.pattern_provider import PatternProvider
from tankerline.replay.case import load_cases
from tankerline.replay.score import Outcome, score_judgment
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


# ------------------------------------------------------------------- expert replay


#: How each judgment kind reads as a sentence, keyed by kind so the coverage is checkable.
#:
#: WRITTEN AS A TABLE AFTER GETTING IT WRONG AS AN IF-CHAIN. The first version handled six
#: kinds, two of which do not exist in `JudgmentKind` at all, and silently dropped the
#: other five through to a raw dump of the enum name and two ids -- which is how
#: `UNMET_DEMAND SYN-INC-00` reached the page. Nothing failed, because a fallback that
#: renders something is indistinguishable from one that renders the right thing.
#:
#: `tests/test_api.py` asserts this covers every member of `JudgmentKind`, so adding a kind
#: without a phrase is a test failure rather than a sentence nobody reads twice.
JUDGMENT_PHRASES: dict[str, Callable[[object], str]] = {
    "AIRCRAFT_ASSIGNED_TO": lambda j: f"{j.aircraft_id} works {j.incident_id}",
    "AIRCRAFT_NOT_ASSIGNED_TO": lambda j: f"{j.aircraft_id} does not work {j.incident_id}",
    "CATEGORY_ASSIGNED_TO": lambda j: f"a {_enum(j.aircraft_category)} works {j.incident_id}",
    "INCIDENT_RECEIVES_AT_LEAST": lambda j: (
        f"at least {j.minimum_aircraft} aircraft on {j.incident_id}"
    ),
    "AT_MOST_N_AIRCRAFT_ON": lambda j: (
        f"at most {j.maximum_aircraft} "
        f"{', '.join(_enum(c) for c in j.aircraft_categories) or 'aircraft'} "
        f"on {j.incident_id}"
    ),
    "INCIDENT_PRIORITISED_OVER": lambda j: f"{j.incident_id} is worked before {j.over_incident_id}",
    "SUPERVISION_REQUIRED": lambda j: (
        f"{j.incident_id} needs supervision" + (f" under {j.rule_id}" if j.rule_id else "")
    ),
    "SUPERVISOR_ASSIGNED_TO": lambda j: (
        f"{j.supervision_resource_id or _enum(j.supervision_role) or 'a supervisor'} "
        f"supervises {j.incident_id}"
    ),
    "UNMET_DEMAND": lambda j: f"{j.incident_id} goes short",
    "NO_LAWFUL_PLAN": lambda _: "no lawful plan exists for this board",
}


#: How each "unless" condition reads in a sentence. A table for the same reason as
#: JUDGMENT_PHRASES: `unless SUPERVISION_SATISFIED (CA_MAFFS)` is the enum talking, and the
#: test asserts this covers every ConditionKind so a new one cannot fall back to that.
CONDITION_PHRASES: dict[str, str] = {
    "SUPERVISION_SATISFIED": "its supervision requirement is met",
}


def _enum(value) -> str:
    """The value of an enum member, or the plain value, or an empty string."""
    return str(getattr(value, "value", value)) if value is not None else ""


def _judgment_phrase(judgment) -> str:
    """One judgment as a sentence a reader does not have to decode.

    A judgment is a kind plus up to a dozen optional fields. Printing that structure and
    expecting a reader to reassemble "keep SYN-AC-006 off SYN-INC-00 unless CA_VLAT is
    satisfied" from it defeats the point of showing the judgments at all.
    """
    kind = _enum(judgment.kind)
    render = JUDGMENT_PHRASES.get(kind)
    phrase = render(judgment) if render else kind.lower().replace("_", " ")

    if judgment.unless is not None:
        rule = judgment.unless.rule_id
        condition = _enum(judgment.unless.kind)
        words = CONDITION_PHRASES.get(condition, condition.lower().replace("_", " "))
        phrase += f" unless {words}" + (f" ({rule})" if rule else "")
    return " ".join(phrase.split())


@router.get("/replay/{seed}", response_model=ReplayResponse)
async def replay(
    request: Request,
    seed: int = Path(ge=0, le=1_000_000),
    use_real_bases: bool = Query(False),
) -> ReplayResponse:
    """The recorded human judgments for this board, scored against a fresh solve.

    WHY THIS IS A SEPARATE SOLVE AND NOT THE PLAN THE PAGE IS SHOWING. A judgment is
    recorded against a specific scenario, and the board on screen may have been built
    differently -- a dispatcher message applied, or real bases toggled. Scoring the
    recorded judgment against a board it was not written about would be comparing two
    different things and reporting the difference as expert disagreement. So this route
    rebuilds the case's own scenario, scores against that, and says whether that scenario
    is the one the caller asked about.

    The authorship buckets are kept apart here for the same reason they are kept apart in
    the eval: an assistant-drafted judgment an expert approved is weaker evidence than one
    the expert wrote, and averaging them together would launder the difference.
    """
    services = _services(request)
    try:
        every_case = load_cases()
    except (FileNotFoundError, OSError):
        # A deployment without the recorded judgments degrades THIS endpoint and nothing
        # else, the same way a missing SOP corpus degrades only the search route. The
        # first version of this route let the exception become a 500, which took the
        # panel down with a blank error instead of a page that says what is absent.
        return ReplayResponse(
            seed=seed,
            use_real_bases=use_real_bases,
            headline_note=(
                "The recorded judgment set is not present in this deployment, so nothing "
                "can be scored against it. The plan above is unaffected."
            ),
        )
    cases = tuple(
        case
        for case in every_case
        if case.scenario.seed == seed and case.scenario.use_real_bases == use_real_bases
    )

    views: list[ReplayCaseView] = []
    counts: dict[str, dict[str, int]] = {}
    headline_agreed = headline_decided = 0

    for case in cases:
        scenario = case.scenario.build()
        result = run_allocation(scenario, services.params, services.ruleset, services.catalog)

        judged: list[ReplayJudgmentView] = []
        for judgment in case.judgments:
            outcome, observed = score_judgment(judgment, scenario, result)
            counted = judgment.counts_as_direct_unassisted_sme_judgment
            tally = counts.setdefault(
                judgment.author.value,
                {"agreed": 0, "disagreed": 0, "unscoreable": 0, "scope_ambiguous": 0},
            )
            tally[outcome.value.lower()] += 1
            if counted and outcome in (Outcome.AGREED, Outcome.DISAGREED):
                headline_decided += 1
                headline_agreed += outcome is Outcome.AGREED

            judged.append(
                ReplayJudgmentView(
                    kind=judgment.kind.value,
                    author=judgment.author.value,
                    drafting_method=judgment.drafting_method.value,
                    review_status=judgment.review_status.value,
                    subject=_judgment_phrase(judgment),
                    rationale=judgment.rationale,
                    outcome=outcome.value,
                    observed=observed,
                    counts_toward_headline=counted,
                    sme_quote=judgment.sme_quote,
                    sme_date=judgment.sme_date,
                    sme_quote_relayed=judgment.sme_quote_relayed,
                )
            )

        views.append(
            ReplayCaseView(case_id=case.id, situation=case.situation, judgments=tuple(judged))
        )

    tallies = tuple(
        ReplayTally(
            author=author,
            agreed=c["agreed"],
            disagreed=c["disagreed"],
            unscoreable=c["unscoreable"],
            scope_ambiguous=c["scope_ambiguous"],
            decided=c["agreed"] + c["disagreed"],
            agreement_rate=(
                c["agreed"] / (c["agreed"] + c["disagreed"])
                if (c["agreed"] + c["disagreed"])
                else None
            ),
        )
        for author, c in sorted(counts.items())
    )

    rate = headline_agreed / headline_decided if headline_decided else None
    if not cases:
        note = "No human judgment has been recorded for this board."
    elif rate is None:
        note = (
            "Not yet measured. Every judgment on this board was drafted with assistance "
            "or derived by the engineer, and neither may feed the headline figure."
        )
    else:
        note = (
            f"{headline_agreed} of {headline_decided} judgments the expert both formed "
            "and wrote are matched by this plan."
        )

    return ReplayResponse(
        seed=seed,
        use_real_bases=use_real_bases,
        scored_against_this_board=True,
        cases=tuple(views),
        tallies=tallies,
        judged_seeds=tuple(sorted({c.scenario.seed for c in every_case})),
        expert_agreement_rate=rate,
        headline_note=note,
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
    q: str = Query(min_length=1, max_length=MAX_QUESTION_CHARS, description="An SOP question."),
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
