"""What an expert asserts about a scenario, and who asserted it.

A replay case is not an expected plan. Asking an SME to write out the assignment set they
expect would ask them to reproduce the solver by hand, and any disagreement would then be
ambiguous between "the solver is wrong" and "the expert tie-broke differently". What a
former air base manager can judge without reproducing anything is a *claim about the
situation*: this aircraft should not be going there at this hour; if you put a MAFFS on
that, an ATGS is required; there is no lawful plan here and the right answer is to say so.

So a case is a scenario plus a set of judgments, each one a predicate over the resulting
plan that scores exactly: agreed, disagreed, or not applicable.

AUTHORSHIP IS PART OF THE DATA, not a footnote. A judgment written by the engineer who
built the solver measures whether the harness works. A judgment written by a subject
matter expert measures whether the system agrees with operational judgment. Those are
different numbers and this module never adds them together -- see ``score.py``.
"""

from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tankerline.domain.enums import AircraftCategory, SupervisionRole
from tankerline.domain.scenario import Scenario
from tankerline.generator.synthetic import generate_scenario


class Authorship(StrEnum):
    """Who wrote a judgment. The distinction the headline number rests on."""

    #: Written by a qualified subject matter expert from operational experience.
    SME = "SME"

    #: Written by the codebase author. Exercises the harness; says nothing about whether
    #: the system agrees with an expert, because the author is not one.
    ENGINEER = "ENGINEER"

    #: The judgment is the expert's, but the WORDS were drafted by an assistant and
    #: approved rather than written.
    #:
    #: WHY THIS EXISTS AS A SEPARATE VALUE. Expert agreement is the one figure in this
    #: project that nothing else can substitute for, and it is only worth anything if the
    #: judgment was formed independently of the system being judged. An assistant drafting
    #: "the model needs to distinguish reserved from cleared" and an expert saying "yes,
    #: that's right" is a materially weaker observation than the expert saying it unprompted
    #: -- the phrasing carries the assistant's model of the domain, and approval of a
    #: fluent sentence is easier to give than a judgment is to form.
    #:
    #: It is not worthless, which is why it is recorded rather than refused: an expert
    #: rejecting a drafted judgment is strong evidence, and approving one is weak evidence.
    #: But it must not be counted in the headline, so `ReplayReport` buckets it separately
    #: and tests/test_replay_eval.py asserts the SME count excludes it.
    SME_VIA_ASSISTANT = "SME_VIA_ASSISTANT"


class DraftingMethod(StrEnum):
    """Who put the words on the page, which is not always who formed the judgment."""

    #: The named author wrote it themselves, unprompted by a draft.
    WRITTEN_BY_AUTHOR = "WRITTEN_BY_AUTHOR"

    #: An assistant drafted the wording and the author worked from that draft.
    ASSISTANT_DRAFTED = "ASSISTANT_DRAFTED"

    #: An assistant drafted the wording IN THE EXPERT'S VOICE -- first person, operational
    #: register, reading as though the expert wrote it.
    #:
    #: A SEPARATE VALUE BECAUSE THE RISK IS DIFFERENT, not because the process is. Plain
    #: ASSISTANT_DRAFTED text still reads as a draft; text written in the expert's voice is
    #: designed to read as theirs, so it is the case most likely to be mistaken for a direct
    #: judgment weeks later by someone skimming a file. Recording the voice is what keeps
    #: that from being a matter of memory.
    ASSISTANT_DRAFTED_IN_SME_VOICE = "ASSISTANT_DRAFTED_IN_SME_VOICE"


class ReviewStatus(StrEnum):
    """What the subject-matter expert did with the words once they existed."""

    UNREVIEWED = "UNREVIEWED"

    #: The SME read the drafted judgment and approved it as matching what they would say.
    SME_APPROVED = "SME_APPROVED"

    #: Drafted for the SME and NOT YET adopted by them. Nobody has confirmed it.
    #:
    #: Weaker than SME_APPROVED and kept apart from it. An approved draft has at least been
    #: read by someone qualified to reject it; a pending one has the expert's voice and none
    #: of their assent, which is the combination with the widest gap between how it reads and
    #: what it is worth.
    PENDING_SME_ADOPTION = "PENDING_SME_ADOPTION"


#: The bucket an assisted judgment the SME has APPROVED is reported under.
SME_REVIEWED_ASSISTED_JUDGMENTS = "SME_REVIEWED_ASSISTED_JUDGMENTS"

#: The bucket for drafts awaiting adoption. Kept apart from the approved ones on purpose:
#: merging "an expert read this and agreed" with "nobody has read this yet" would lose the
#: only difference that matters between them.
PENDING_SME_ADOPTION_JUDGMENTS = "PENDING_SME_ADOPTION_JUDGMENTS"


class ConditionKind(StrEnum):
    """The closed vocabulary of exceptions a judgment may carry.

    Closed for the same reason `JudgmentKind` is: an open-ended "unless it's sensible" cannot
    be scored, and a conditional nobody can evaluate is worse than an unconditional one
    because it looks more careful.
    """

    #: The named supervision rule is SATISFIED at the incident in question.
    SUPERVISION_SATISFIED = "SUPERVISION_SATISFIED"


class Condition(BaseModel):
    """An exception to a prohibition: the thing that makes the otherwise-forbidden allowed.

    WHY THIS EXISTS. Most expert knowledge is refusal-shaped and conditional -- "never send
    that unsupervised", "not unless a Lead is overhead" -- and the vocabulary was entirely
    unconditional. An SME judgment about the VLAT could only be encoded by dropping its
    condition, which would have recorded the expert as saying "never use the VLAT" when they
    said the opposite: "'Refuse' applies to the proposed mission configuration, not
    permanently to the aircraft."
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: ConditionKind
    rule_id: str

    def describe(self) -> str:
        return f"{self.kind.value}({self.rule_id})"


class JudgmentKind(StrEnum):
    """The closed vocabulary of things a case may assert.

    Closed on purpose. An open-ended "the plan should be sensible" cannot be scored, and a
    rate computed over unscoreable assertions is a number with no referent.
    """

    #: A specific tail should end up on a specific incident.
    AIRCRAFT_ASSIGNED_TO = "AIRCRAFT_ASSIGNED_TO"

    #: A specific tail should NOT end up on a specific incident.
    AIRCRAFT_NOT_ASSIGNED_TO = "AIRCRAFT_NOT_ASSIGNED_TO"

    #: Some aircraft of this category should be working this incident. Lets an expert say
    #: "that one needs a VLAT" without naming a tail the solver was free to choose.
    CATEGORY_ASSIGNED_TO = "CATEGORY_ASSIGNED_TO"

    #: This incident should receive at least this many aircraft.
    INCIDENT_RECEIVES_AT_LEAST = "INCIDENT_RECEIVES_AT_LEAST"

    #: This incident should come out at least as well covered as that one, measured in
    #: deliverable gallons. The comparison an expert makes when resources are short.
    INCIDENT_PRIORITISED_OVER = "INCIDENT_PRIORITISED_OVER"

    #: This supervision rule should fire for this incident.
    SUPERVISION_REQUIRED = "SUPERVISION_REQUIRED"

    #: This incident should finish with demand unfilled -- the expert expects a shortfall
    #: and expects the tool to say so rather than quietly cover it.
    UNMET_DEMAND = "UNMET_DEMAND"

    #: There should be no lawful plan at all. The tool should decline, not improvise.
    NO_LAWFUL_PLAN = "NO_LAWFUL_PLAN"

    #: At most this many aircraft should be working the incident.
    #:
    #: A CEILING, which the vocabulary could not express at all until 2026-09-26. It could
    #: say "at least N" and not "at most N", and scoring ten SME judgments showed where that
    #: loses the most: two of the highest-information ones were ceilings -- "no more than two
    #: large delivery aircraft over one fire", "I would not put a fourth delivery aircraft
    #: into the same traffic area". Expert knowledge about ENOUGH is at least as dense as
    #: expert knowledge about REQUIRED, and only one of the two was representable.
    #:
    #: Optionally scoped by `aircraft_categories`. The scope is carried as DATA on the
    #: judgment rather than resolved against some "large aircraft" constant, because which
    #: airframes count as large in a traffic area is the expert's call and hard-coding a
    #: threshold would put my guess inside their judgment.
    AT_MOST_N_AIRCRAFT_ON = "AT_MOST_N_AIRCRAFT_ON"

    #: A named supervision resource, or any resource of a role, should be over the incident.
    #:
    #: SUPERVISION_REQUIRED says a RULE fired. It says nothing about where a supervisor went,
    #: so "my first qualified supervisor goes to INC-04" and "use one ATGS to cover both
    #: grouped fires" were both inexpressible -- and with three supervisors for six fires,
    #: which fire each one covers is most of the decision.
    #:
    #: Narrowed by `supervision_resource_id` (that supervisor) or `supervision_role` (any of
    #: that role), or left bare, which claims only that somebody is supervising the incident.
    SUPERVISOR_ASSIGNED_TO = "SUPERVISOR_ASSIGNED_TO"


class Judgment(BaseModel):
    """One scoreable assertion about what the plan should look like."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: JudgmentKind
    author: Authorship

    #: HOW THE WORDS CAME TO EXIST, recorded separately from who the judgment belongs to.
    #:
    #: These two are not the same question, and conflating them is what this block exists
    #: to prevent. A judgment can be genuinely the expert's while the sentence was written
    #: by an assistant -- and that is a materially weaker observation, because the phrasing
    #: carries the drafter's model of the domain and approving a fluent sentence is easier
    #: than forming a judgment. Weaker is not worthless: an expert REJECTING a drafted
    #: judgment is strong evidence. It simply must never reach the headline.
    drafting_method: DraftingMethod = DraftingMethod.WRITTEN_BY_AUTHOR
    review_status: ReviewStatus = ReviewStatus.UNREVIEWED

    #: Why the expert says so, in their words. Never scored, always reported: a
    #: disagreement is only useful if you can read the reasoning behind it.
    rationale: str = Field(min_length=1)

    #: The exception, if this judgment is a prohibition with one.
    #:
    #: Read as "NOT assigned ... UNLESS <condition>". Only prohibition-shaped kinds may
    #: carry it, which the validator enforces: an exception attached to a positive claim
    #: would have no meaning, and a meaningless field that loads without complaint is how a
    #: case comes to say something nobody intended.
    unless: Condition | None = None

    aircraft_id: str | None = None
    incident_id: str | None = None
    over_incident_id: str | None = None
    aircraft_category: AircraftCategory | None = None
    rule_id: str | None = None
    minimum_aircraft: int | None = Field(default=None, ge=1)

    #: The ceiling for AT_MOST_N_AIRCRAFT_ON. Zero is meaningful: "nothing goes there".
    maximum_aircraft: int | None = Field(default=None, ge=0)

    #: Which airframes the ceiling counts. Empty means every aircraft counts.
    aircraft_categories: tuple[AircraftCategory, ...] = ()

    #: For SUPERVISOR_ASSIGNED_TO: a specific resource, or any resource of this role.
    supervision_resource_id: str | None = None
    supervision_role: SupervisionRole | None = None

    @property
    def counts_as_direct_unassisted_sme_judgment(self) -> bool:
        """The only judgments that may feed the headline expert-agreement figure."""
        return (
            self.author is Authorship.SME
            and self.drafting_method is DraftingMethod.WRITTEN_BY_AUTHOR
        )

    @property
    def metric_category(self) -> str:
        """Which bucket this judgment is reported under."""
        if self.review_status is ReviewStatus.PENDING_SME_ADOPTION:
            return PENDING_SME_ADOPTION_JUDGMENTS
        if self.author is Authorship.SME_VIA_ASSISTANT:
            return SME_REVIEWED_ASSISTED_JUDGMENTS
        return self.author.value

    @model_validator(mode="after")
    def _a_supervision_judgment_narrows_at_most_one_way(self) -> Judgment:
        """A resource, or a role, or neither -- but never both at once.

        THIS RULE WAS WRITTEN THE OTHER WAY ROUND FIRST, and requiring one of the two was
        wrong. The bare form is not vacuous: the judgment is already scoped to an incident,
        so it claims "somebody is supervising THIS fire", which is false wherever the plan
        leaves a fire unsupervised -- three of the six on seed 141. Forbidding it would have
        forced the expert's "my first qualified supervisor goes to INC-04" to be rewritten as
        a role constraint their words do not contain, which is approximating a judgment to
        fit a schema rather than fixing the schema.

        Naming both a resource and a role IS rejected: the resource already fixes the role,
        so a mismatched pair is a case-file mistake and a matching one is noise that reads
        like a second condition.
        """
        if self.kind is not JudgmentKind.SUPERVISOR_ASSIGNED_TO:
            return self
        if self.supervision_resource_id is not None and self.supervision_role is not None:
            raise ValueError(
                "SUPERVISOR_ASSIGNED_TO takes supervision_resource_id or supervision_role, "
                "not both: a named resource already determines its role"
            )
        return self

    @model_validator(mode="after")
    def _a_ceiling_scope_belongs_to_a_ceiling(self) -> Judgment:
        """`aircraft_categories` on anything else would be silently ignored."""
        if self.aircraft_categories and self.kind is not JudgmentKind.AT_MOST_N_AIRCRAFT_ON:
            raise ValueError(
                f"{self.kind.value} does not use aircraft_categories; a scope that nothing "
                "reads would make the judgment look narrower than it is scored"
            )
        return self

    @model_validator(mode="after")
    def _only_prohibitions_carry_an_exception(self) -> Judgment:
        """An `unless` on a positive claim would be unscoreable and silently ignored."""
        if self.unless is None:
            return self
        if self.kind is not JudgmentKind.AIRCRAFT_NOT_ASSIGNED_TO:
            raise ValueError(
                f"{self.kind.value} cannot carry an `unless`: an exception only means "
                "something attached to a prohibition. Use AIRCRAFT_NOT_ASSIGNED_TO."
            )
        return self

    @model_validator(mode="after")
    def _authorship_and_drafting_agree(self) -> Judgment:
        """A direct SME judgment may not have been drafted by an assistant.

        THIS IS THE GUARD THE WHOLE BLOCK EXISTS FOR. Without it the fields are decoration:
        somebody records author=SME with drafting_method=ASSISTANT_DRAFTED, the provenance
        is faithfully stored, and the judgment feeds the headline anyway. The headline is
        the one figure in this project nothing else substitutes for, so the incoherent
        combination has to be unconstructable rather than merely discouraged.
        """
        assisted_drafting = {
            DraftingMethod.ASSISTANT_DRAFTED,
            DraftingMethod.ASSISTANT_DRAFTED_IN_SME_VOICE,
        }
        if self.author is Authorship.SME and self.drafting_method in assisted_drafting:
            raise ValueError(
                f"a judgment cannot be author=SME and {self.drafting_method.value} at once: "
                "that is the combination that would put assistant wording into the headline "
                "expert-agreement figure. Use author=SME_VIA_ASSISTANT."
            )
        if self.author is Authorship.SME and self.review_status is (
            ReviewStatus.PENDING_SME_ADOPTION
        ):
            raise ValueError(
                "author=SME with review_status=PENDING_SME_ADOPTION says the expert both "
                "wrote it and has not adopted it. One of those is wrong, and the pairing "
                "would feed the headline with something nobody has confirmed."
            )
        if self.author is Authorship.SME_VIA_ASSISTANT:
            if self.drafting_method not in assisted_drafting:
                raise ValueError(
                    "SME_VIA_ASSISTANT means the wording was assistant-drafted; say so in "
                    "drafting_method rather than leaving the default"
                )
            if self.review_status not in {
                ReviewStatus.SME_APPROVED,
                ReviewStatus.PENDING_SME_ADOPTION,
            }:
                raise ValueError(
                    "SME_VIA_ASSISTANT must say whether the SME has approved the draft or "
                    "whether it is still pending adoption. UNREVIEWED does not distinguish "
                    "them, and the difference is the only thing that makes one worth more."
                )
        return self

    @model_validator(mode="after")
    def _required_fields_present(self) -> Judgment:
        """Each kind needs its own operands. A half-specified judgment cannot be scored."""
        required: dict[JudgmentKind, tuple[str, ...]] = {
            JudgmentKind.AIRCRAFT_ASSIGNED_TO: ("aircraft_id", "incident_id"),
            JudgmentKind.AIRCRAFT_NOT_ASSIGNED_TO: ("aircraft_id", "incident_id"),
            JudgmentKind.CATEGORY_ASSIGNED_TO: ("aircraft_category", "incident_id"),
            JudgmentKind.INCIDENT_RECEIVES_AT_LEAST: ("incident_id", "minimum_aircraft"),
            JudgmentKind.INCIDENT_PRIORITISED_OVER: ("incident_id", "over_incident_id"),
            JudgmentKind.SUPERVISION_REQUIRED: ("incident_id", "rule_id"),
            JudgmentKind.UNMET_DEMAND: ("incident_id",),
            JudgmentKind.NO_LAWFUL_PLAN: (),
            JudgmentKind.AT_MOST_N_AIRCRAFT_ON: ("incident_id", "maximum_aircraft"),
            JudgmentKind.SUPERVISOR_ASSIGNED_TO: ("incident_id",),
        }
        for field in required[self.kind]:
            if getattr(self, field) is None:
                raise ValueError(f"{self.kind} requires {field!r}")
        return self


class ScenarioRef(BaseModel):
    """Which scenario a case replays.

    A seed rather than an inline scenario, so a case stays small enough for a human to
    write and review. The generator is deterministic, so the seed is the scenario.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    seed: int
    incident_count: int | None = Field(default=None, ge=1)
    aircraft_count: int | None = Field(default=None, ge=1)
    site_count: int | None = Field(default=None, ge=1)
    supervision_count: int | None = Field(default=None, ge=0)
    decision_hour: int | None = Field(default=None, ge=0, le=23)
    use_real_bases: bool = False

    def build(self) -> Scenario:
        return generate_scenario(
            self.seed,
            incident_count=self.incident_count,
            aircraft_count=self.aircraft_count,
            site_count=self.site_count,
            supervision_count=self.supervision_count,
            decision_hour=self.decision_hour,
            use_real_bases=self.use_real_bases,
        )


class ReplayCase(BaseModel):
    """One scenario and everything an expert asserts about it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1)
    scenario: ScenarioRef

    #: What the expert was looking at when they judged. Context for a reader, not scored.
    situation: str = Field(min_length=1)

    judgments: tuple[Judgment, ...] = Field(min_length=1)

    @property
    def authors(self) -> frozenset[Authorship]:
        return frozenset(j.author for j in self.judgments)


DEFAULT_REPLAY_PATH = Path("evals") / "data" / "expert_replays.jsonl"


def load_cases(path: Path | None = None) -> tuple[ReplayCase, ...]:
    """Read the replay set. Lines carrying ``_comment`` are documentation, not cases."""
    from tankerline.paths import resource_root

    resolved = path or (resource_root() / DEFAULT_REPLAY_PATH)
    cases: list[ReplayCase] = []
    for line in resolved.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        raw = json.loads(line)
        if "_comment" in raw:
            continue
        cases.append(ReplayCase.model_validate(raw))
    return tuple(cases)
