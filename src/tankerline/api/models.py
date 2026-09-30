"""Request and response shapes for the HTTP API.

Two things about this module are load-bearing rather than decorative.

**Every plan leaves the service wrapped in a disclaimer and an approval state.** A JSON
response travels further than the page that rendered it: it gets pasted into a chat, saved
to a file, forwarded to somebody who never saw the README. So the caveat travels with the
payload rather than living on a web page the recipient may never have loaded.

**There is no approve endpoint, and this module is where that is visible.** The approval
state is readable and always ``PENDING_HUMAN_APPROVAL``. See ``ApprovalState`` for why
adding a way to set it would be the wrong kind of convenient.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tankerline.domain.plan import AllocationResult
from tankerline.domain.scenario import Scenario
from tankerline.nl.parser import ParseResult

DISCLAIMER = (
    "NOT FOR OPERATIONAL USE. Tankerline is a portfolio, training and after-action "
    "analysis tool. This plan is a proposal for a qualified human to evaluate. It is not "
    "a dispatch, it is not connected to any live resource-status system, and its "
    "operational parameters are unverified placeholders."
)


class ApprovalStatus(StrEnum):
    """The only value this API will ever report.

    There is no endpoint that changes it, and that is deliberate. Approving a plan is an
    act of authority by a qualified person, recorded by whatever system acts on the plan.
    Tankerline does not act on plans, so it has no business holding the record of who
    authorised one -- an approval stored here would look official while meaning nothing.
    """

    PENDING_HUMAN_APPROVAL = "PENDING_HUMAN_APPROVAL"


class ApprovalState(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: ApprovalStatus = ApprovalStatus.PENDING_HUMAN_APPROVAL
    approved_by: None = None
    note: str = (
        "Tankerline cannot approve a plan. Nothing in this API sets this field, and no "
        "endpoint exists that would."
    )


# ------------------------------------------------------------------ requests


class PlanRequest(BaseModel):
    """Ask for a plan, from either a supplied scenario or a generated one."""

    model_config = ConfigDict(extra="forbid")

    scenario: Scenario | None = None

    #: Generate a reproducible synthetic scenario instead of supplying one.
    seed: int | None = None
    use_real_bases: bool = Field(
        default=False,
        description=(
            "Place airtanker and reload bases from the real CISRM p.107 tables, positioned "
            "by FAA coordinates. Incidents and aircraft stay synthetic."
        ),
    )

    #: Optional dispatcher prose, parsed into constraints and applied before solving.
    #: Constraints that fail validation are reported, never silently applied.
    dispatcher_message: str | None = None

    @model_validator(mode="after")
    def _exactly_one_source(self) -> Self:
        if (self.scenario is None) == (self.seed is None):
            raise ValueError("supply exactly one of 'scenario' or 'seed'")
        return self


class ParseRequest(BaseModel):
    """Parse dispatcher prose against a scenario's vocabulary."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1)
    scenario: Scenario | None = None
    seed: int | None = None
    use_real_bases: bool = False

    @model_validator(mode="after")
    def _exactly_one_source(self) -> Self:
        if (self.scenario is None) == (self.seed is None):
            raise ValueError("supply exactly one of 'scenario' or 'seed'")
        return self


# ------------------------------------------------------------------ responses


class ProvenanceSummary(BaseModel):
    """What the caller should distrust about this result."""

    model_config = ConfigDict(frozen=True)

    unverified_sources_cited: tuple[str, ...] = ()
    placeholder_parameters: int = Field(
        description="Operational values still awaiting subject-matter-expert verification."
    )
    total_parameters: int
    scenario_is_synthetic: bool


class PlanResponse(BaseModel):
    """A plan, wrapped in everything a reader needs to judge it."""

    model_config = ConfigDict(frozen=True)

    not_for_operational_use: bool = True
    disclaimer: str = DISCLAIMER
    approval: ApprovalState = ApprovalState()

    scenario_id: str
    result: AllocationResult
    provenance: ProvenanceSummary

    #: Present when a dispatcher message was supplied. Rejections matter as much as the
    #: constraints: a rejected instruction is one the plan does not reflect.
    parse: ParseResult | None = None

    solve_ms: float = 0.0


class ParseResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    not_for_operational_use: bool = True
    scenario_id: str
    parse: ParseResult


class Citation(BaseModel):
    """One retrieved passage and where it came from."""

    model_config = ConfigDict(frozen=True)

    source_id: str
    page: str
    citation: str
    text: str
    score: float
    retriever: str


class SopSearchResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    not_for_operational_use: bool = True
    query: str
    retriever: str
    results: tuple[Citation, ...] = ()
    #: True when the corpus could not answer at all. Citing an arbitrary page for an
    #: unanswerable question is worse than saying there is no answer.
    no_answer: bool = False
    note: str = ""


class SourceSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_id: str
    title: str
    verification_status: str
    verified_by: str | None = None
    url: str = ""


class MetaResponse(BaseModel):
    """What this service is, and what it is not."""

    model_config = ConfigDict(frozen=True)

    service: str = "tankerline"
    version: str
    not_for_operational_use: bool = True
    disclaimer: str = DISCLAIMER

    #: Digests pin exactly which configuration produced any plan from this instance.
    ops_parameters_digest: str
    supervision_rules_digest: str
    source_catalog_digest: str

    placeholder_parameters: int
    total_parameters: int
    supervision_rules: int
    policy_profile: str

    #: What a single client may consume from this instance. Published rather than left to
    #: be discovered by hitting 429: a caller that knows the budget can stay inside it.
    limits: dict = {}

    sources: tuple[SourceSummary, ...] = ()
    sop_corpus_available: bool = False
    llm_provider_available: bool = False
