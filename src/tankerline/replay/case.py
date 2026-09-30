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


#: Phrases that assert the expert COMPOSED the words that follow.
#:
#: DELIBERATELY NARROW, and the first draft was not. It matched a bare "their words", which
#: fired on a rationale saying a role constraint was something "their words do not contain"
#: -- a statement that the expert did NOT say a thing, flagged as a claim that they did. A
#: detector that cries wolf gets deleted by the next person in a hurry, so this one matches
#: only claim-shaped constructions and accepts that a determined paraphrase slips past. It
#: catches the phrasing that actually caused the error, which was "in their own words".
SME_AUTHORSHIP_CLAIMS = (
    "own words",
    "quoting the sme",
    "quoting the expert",
    "verbatim from the sme",
    "verbatim from the expert",
)


def _squash(value: str) -> str:
    """Whitespace-insensitive, case-insensitive text for containment checks."""
    return " ".join(value.split()).casefold()


def _claims_sme_authorship(rationale: str) -> str | None:
    """The claim phrase this rationale uses, if it makes one."""
    squashed = _squash(rationale)
    for phrase in SME_AUTHORSHIP_CLAIMS:
        if phrase in squashed:
            return phrase
    return None


class ConditionKind(StrEnum):
    """The closed vocabulary of exceptions a judgment may carry.

    Closed for the same reason `JudgmentKind` is: an open-ended "unless it's sensible" cannot
    be scored, and a conditional nobody can evaluate is worse than an unconditional one
    because it looks more careful.
    """

    #: Supervision is SATISFIED at the incident in question.
    #:
    #: TWO FORMS, and the second was added after the first picked an outcome by itself. With
    #: a `rule_id` it means that named rule is SATISFIED. With `rule_id` left None it means
    #: EVERY supervision requirement triggered at this incident is satisfied, read from the
    #: same per-incident rule evaluations the compliance check runs.
    #:
    #: The named form alone was not enough. An SME wrote that a Level 2 SEAT should be "a
    #: supervised option, not an independent initial-attack assignment", and that scored
    #: AGREED under CA_NOT_IA_RATED and CA_GENERAL_THREE_PLUS and DISAGREED under
    #: CA_LEVEL_2_SEAT -- on the same plan, because only the first two were triggered at the
    #: fire the aircraft went to. An expert saying "supervised" does not name a rule, so
    #: requiring one made the encoder pick the verdict.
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

    #: The rule this exception names, or None for "every requirement triggered here".
    rule_id: str | None = None

    @model_validator(mode="after")
    def _a_named_rule_is_actually_named(self) -> Condition:
        """Blank is not the same as absent, and would read as the all-requirements form."""
        if self.rule_id is not None and not self.rule_id.strip():
            raise ValueError(
                "Condition.rule_id is blank; omit it to mean every supervision requirement "
                "at the incident, or name a rule. An empty string silently becomes the "
                "broader form while looking like a specific one."
            )
        return self

    def describe(self) -> str:
        named = self.rule_id if self.rule_id is not None else "every requirement here"
        return f"{self.kind.value}({named})"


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

    #: A SECOND reading of `aircraft_categories`, when the judgment's own words do not
    #: settle which airframes it covers. Scoring then reports BOTH and commits to neither.
    #:
    #: The alternative to this field is picking a reading, and picking is inventing intent.
    #: Seed 109 judgment 4 refuses "four or five heavy delivery aircraft" over one fire and
    #: its rationale names "three VLATs and two MAFFS"; those two phrases imply different
    #: scopes and different outcomes. Nobody has adopted the judgment, so there is no
    #: intent to recover -- only a question to put to the expert.
    alternative_aircraft_categories: tuple[AircraftCategory, ...] = ()

    #: The verbatim message received FROM the SME, and when. Required whenever the
    #: rationale is credited to them -- see `_sme_authored_text_needs_a_recorded_message`.
    sme_quote: str | None = None
    sme_date: str | None = None

    #: ASSISTANT_DRAFTED **and** SME_RELAYED: the SME sent `sme_quote`, but did not compose
    #: its wording -- they forwarded something an assistant elsewhere wrote.
    #:
    #: ADDED AFTER GETTING THIS EXACTLY WRONG. The SME relayed a rationale for the
    #: unreported-wind rule and I recorded it as their own words, in the judgment, the code
    #: comment and the README. Their advisor's AI wrote it. They endorsed the reasoning,
    #: which is real and worth recording -- but endorsing a sentence and composing one are
    #: different acts, and I had collapsed them.
    #:
    #: It is a property of the MESSAGE, not of `drafting_method`: the judgment's own
    #: rationale still has whatever provenance it had, and this says only that the quoted
    #: message reached the repository through the expert rather than from their pen. A
    #: relayed quote is evidence of what they endorse and NOT evidence of how they reason,
    #: and those are worth different amounts.
    sme_quote_relayed: bool = False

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
    def _an_alternative_scope_belongs_to_a_ceiling_and_must_differ(self) -> Judgment:
        """Two readings, or none. An alternative equal to the primary is not an ambiguity."""
        if not self.alternative_aircraft_categories:
            return self
        if self.kind is not JudgmentKind.AT_MOST_N_AIRCRAFT_ON:
            raise ValueError(
                f"{self.kind.value} does not use alternative_aircraft_categories; only a "
                "ceiling has a scope for a second reading to disagree about"
            )
        if not self.aircraft_categories:
            raise ValueError(
                "alternative_aircraft_categories needs aircraft_categories to be an "
                "alternative TO; a lone alternative is just the scope"
            )
        if set(self.alternative_aircraft_categories) == set(self.aircraft_categories):
            raise ValueError(
                "the alternative scope is identical to the primary one, so nothing is "
                "ambiguous and scoring it twice would report a disagreement with itself"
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
    def _a_relay_flag_needs_a_relayed_message(self) -> Judgment:
        """`sme_quote_relayed` with no quote says nothing and hides that it says nothing."""
        if self.sme_quote_relayed and not (self.sme_quote or "").strip():
            raise ValueError(
                "sme_quote_relayed is set with no sme_quote to relay; the flag describes a "
                "message, so without one it records nothing while looking careful"
            )
        return self

    @model_validator(mode="after")
    def _sme_authored_text_needs_a_recorded_message(self) -> Judgment:
        """Words credited to the expert must come from a message somebody can go and read.

        WRITTEN AFTER CREDITING THE EXPERT WITH A SENTENCE THEY DID NOT WRITE. They relayed
        a rationale their advisor's AI had produced; I recorded it as "in their own words"
        in the judgment, the code and the README. Nothing objected, because the claim lived
        in PROSE while the provenance fields said something weaker and entirely correct.

        That is the shape of the failure worth guarding: the structured provenance was
        right and the sentence beside it was wrong, and a reader believes the sentence. So
        the check reads the rationale text, not just the fields.

        Two ways in, and both demand the same evidence the config's SME_JUDGMENT values
        have demanded since `sme_quote` was added there:

        - author=SME written by themselves -- the rationale must be a verbatim span of a
          recorded message, because a direct expert judgment IS their words.
        - any rationale CLAIMING expert authorship -- the recorded message must appear in
          it verbatim, so the claim and the evidence cannot drift apart.

        A quote can still be fabricated. It can no longer be done by accident, which is how
        this one happened.
        """
        claimed = _claims_sme_authorship(self.rationale)
        direct = (
            self.author is Authorship.SME
            and self.drafting_method is DraftingMethod.WRITTEN_BY_AUTHOR
        )
        if not (claimed or direct):
            return self

        quote = (self.sme_quote or "").strip()
        date = (self.sme_date or "").strip()
        if not quote or not date:
            raise ValueError(
                "this judgment credits its wording to the SME"
                + (f' (the rationale says "{claimed}")' if claimed else "")
                + ", but records no sme_quote and sme_date. Either record the message they "
                "said it in, or stop attributing the words to them. An attribution nobody "
                "can check is worse than none, because it reads as authority."
            )

        if direct and _squash(self.rationale) not in _squash(quote):
            raise ValueError(
                "an author=SME rationale must be a verbatim span of the recorded message, "
                "and this one is not. If it paraphrases or extends what they said, it is "
                "assistant wording: use SME_VIA_ASSISTANT and the matching drafting_method."
            )
        if claimed and _squash(quote) not in _squash(self.rationale):
            raise ValueError(
                f'the rationale claims SME authorship ("{claimed}") but does not contain '
                "the recorded message verbatim. Quote what they said inside the rationale, "
                "so the claim and the evidence cannot drift apart."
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
