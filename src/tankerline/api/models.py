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


#: Longest dispatcher message accepted, in characters. The page's text box stops at the same
#: length. Some parsing rules still take time in proportion to the square of the message, which
#: is milliseconds at this length and would not be at the 64 KiB the body limit allows.
MAX_MESSAGE_CHARS = 2000

#: Longest SOP question accepted, in characters. The page's search box stops at the same length.
#: The search scores every word against every passage inside the event loop, so its time grows
#: with the question: about 34 ms at this length, and 1.5 s at 16,000 characters.
MAX_QUESTION_CHARS = 300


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
    dispatcher_message: str | None = Field(default=None, max_length=MAX_MESSAGE_CHARS)

    @model_validator(mode="after")
    def _exactly_one_source(self) -> Self:
        if (self.scenario is None) == (self.seed is None):
            raise ValueError("supply exactly one of 'scenario' or 'seed'")
        return self


class ParseRequest(BaseModel):
    """Parse dispatcher prose against a scenario's vocabulary."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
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


# --------------------------------------------------------------------- expert replay


class ReplayJudgmentView(BaseModel):
    """One recorded judgment and how the solver answered it.

    EVERY PROVENANCE FIELD IS EXPOSED, not summarised away. Who formed the judgment, who
    wrote the sentence, and whether anyone reviewed it are three different questions, and
    a reader who cannot see all three cannot tell a measured agreement from a flattering
    one. The page is the place that claim is made in public, so the page carries the
    caveats with it.
    """

    model_config = ConfigDict(frozen=True)

    kind: str
    #: Whose judgment it is.
    author: str
    #: How the words came to exist, which is a separate question from whose judgment it is.
    drafting_method: str
    review_status: str

    #: A short readable rendering of what the judgment asserts.
    subject: str
    rationale: str

    outcome: str
    #: What the plan actually did. The reason a disagreement is worth reading.
    observed: str

    #: Whether this judgment may feed the headline expert-agreement figure. Only a
    #: judgment the expert both formed AND wrote qualifies; everything else is reported
    #: and excluded, which is the only reason the headline means anything.
    counts_toward_headline: bool

    sme_quote: str | None = None
    sme_date: str | None = None
    #: The quoted message reached the repository THROUGH the expert rather than from their
    #: pen. Evidence of what they endorse, not of how they reason.
    sme_quote_relayed: bool = False


class ReplayCaseView(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: str
    #: What the expert was looking at when they judged. Context, never scored.
    situation: str
    judgments: tuple[ReplayJudgmentView, ...] = ()


class ReplayTally(BaseModel):
    """One authorship group's counts, kept apart from every other group's."""

    model_config = ConfigDict(frozen=True)

    author: str
    agreed: int = 0
    disagreed: int = 0
    unscoreable: int = 0
    scope_ambiguous: int = 0

    #: Judgments that produced a verdict. A broken case is not a verdict, and neither is
    #: one whose operand has two defensible readings.
    decided: int = 0

    #: ``None`` when nothing was decided -- never a default of 0.0 or 1.0.
    agreement_rate: float | None = None


class ReplayResponse(BaseModel):
    """The recorded human judgments for one board, scored against a fresh solve."""

    model_config = ConfigDict(frozen=True)

    not_for_operational_use: bool = True
    disclaimer: str = DISCLAIMER

    seed: int
    use_real_bases: bool

    #: Judgments are recorded against a specific scenario. When the board on screen was
    #: built differently -- real bases toggled, or a dispatcher message applied -- the
    #: recorded judgments are about a DIFFERENT board and the page must say so rather
    #: than let a reader compare them to what they are looking at.
    scored_against_this_board: bool = True

    cases: tuple[ReplayCaseView, ...] = ()
    tallies: tuple[ReplayTally, ...] = ()

    #: Every seed that has a recorded judgment. Returned even when this board has none,
    #: so an empty panel can say where to look instead of only saying there is nothing.
    judged_seeds: tuple[int, ...] = ()

    #: The headline figure, or ``None`` when no unassisted expert judgment has been
    #: decided on this board. A caller that wants a percentage has to handle its absence.
    expert_agreement_rate: float | None = None
    headline_note: str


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
