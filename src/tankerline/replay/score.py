"""Score replay judgments against the plan the system actually produced.

The one rule this module exists to enforce: **a judgment written by the engineer who built
the solver never counts toward the expert-agreement number.** Merging the two buckets would
produce a figure that looks like SME validation and is not, which is the single most
misleading thing this repository could report. So the buckets are separate all the way
through, and ``format_report`` prints "not yet measured" rather than a rate when no expert
has written a judgment.

An unscoreable judgment -- one naming an aircraft or incident the scenario does not contain
-- is a defect in the case, not a disagreement. It is counted and named separately, never
folded into either rate.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from tankerline.config.parameters import OpsParameters
from tankerline.config.rules import RuleSet
from tankerline.domain.enums import RequirementStatus, SolverStatus
from tankerline.domain.plan import AllocationResult, AssignmentPlan
from tankerline.domain.scenario import Scenario
from tankerline.replay.case import Authorship, Judgment, JudgmentKind, ReplayCase
from tankerline.run import run_allocation


class Outcome(StrEnum):
    AGREED = "AGREED"
    DISAGREED = "DISAGREED"

    #: The judgment names something the scenario does not contain. A broken case.
    UNSCOREABLE = "UNSCOREABLE"

    #: The judgment is well-formed but its OPERAND has two defensible readings that score
    #: differently, so both are reported and neither is counted.
    #:
    #: KEPT APART FROM UNSCOREABLE, which means the case is broken and should be repaired.
    #: This case is not broken and cannot be repaired from here: seed 109 judgment 4 refuses
    #: "four or five heavy delivery aircraft" over one fire while naming "three VLATs and two
    #: MAFFS", and nobody has adopted it, so there is no intent to recover. Choosing a
    #: reading would manufacture the expert's meaning and then score against it, which is the
    #: failure this whole harness exists to avoid.
    #:
    #: It is excluded from `decided` for the same reason a disagreement is not: an
    #: ambiguous judgment is a QUESTION FOR THE EXPERT, and folding it into either column
    #: would answer the question by arithmetic.
    SCOPE_AMBIGUOUS = "SCOPE_AMBIGUOUS"


@dataclass(frozen=True)
class ScoredJudgment:
    case_id: str
    judgment: Judgment
    outcome: Outcome

    #: What the plan actually did, in a phrase. The reason a disagreement is useful.
    observed: str


@dataclass
class Bucket:
    """One authorship group's results. Kept apart from every other group's."""

    author: Authorship
    scored: list[ScoredJudgment] = field(default_factory=list)

    @property
    def agreed(self) -> int:
        return sum(1 for s in self.scored if s.outcome is Outcome.AGREED)

    @property
    def disagreed(self) -> int:
        return sum(1 for s in self.scored if s.outcome is Outcome.DISAGREED)

    @property
    def unscoreable(self) -> int:
        return sum(1 for s in self.scored if s.outcome is Outcome.UNSCOREABLE)

    @property
    def scope_ambiguous(self) -> int:
        return sum(1 for s in self.scored if s.outcome is Outcome.SCOPE_AMBIGUOUS)

    @property
    def decided(self) -> int:
        """Judgments that produced a verdict.

        A broken case is not a verdict, and neither is a judgment whose operand has two
        readings -- counting that one either way would settle by arithmetic a question only
        the expert can settle.
        """
        return self.agreed + self.disagreed

    @property
    def agreement_rate(self) -> float | None:
        """``None`` when nothing was decided -- never a default of 0.0 or 1.0."""
        return self.agreed / self.decided if self.decided else None


@dataclass
class ReplayReport:
    buckets: dict[Authorship, Bucket] = field(default_factory=dict)
    case_count: int = 0

    def bucket(self, author: Authorship) -> Bucket:
        return self.buckets.setdefault(author, Bucket(author=author))

    @property
    def expert_agreement_rate(self) -> float | None:
        """The headline number, or ``None`` when no expert has judged anything yet.

        Returning ``None`` rather than a default is the point. A caller that wants to
        print a percentage has to handle the case where there is nothing to print.
        """
        sme = self.buckets.get(Authorship.SME)
        return sme.agreement_rate if sme else None

    @property
    def unscoreable(self) -> int:
        return sum(b.unscoreable for b in self.buckets.values())

    @property
    def scope_ambiguous(self) -> int:
        return sum(b.scope_ambiguous for b in self.buckets.values())


# --------------------------------------------------------------------------- scoring


def _observed_assignments(plan: AssignmentPlan, incident_id: str) -> str:
    ids = sorted(a.aircraft_id for a in plan.assignments_for(incident_id))
    return ", ".join(ids) if ids else "nothing"


def score_judgment(
    judgment: Judgment,
    scenario: Scenario,
    result: AllocationResult,
) -> tuple[Outcome, str]:
    """Return the verdict on one judgment and a phrase describing what the plan did."""
    plan = result.optimized_plan
    known_incidents = {i.incident_id for i in scenario.incidents}
    known_aircraft = {a.aircraft_id for a in scenario.aircraft}

    for value, known, label in (
        (judgment.incident_id, known_incidents, "incident"),
        (judgment.over_incident_id, known_incidents, "incident"),
        (judgment.aircraft_id, known_aircraft, "aircraft"),
    ):
        if value is not None and value not in known:
            return Outcome.UNSCOREABLE, f"no such {label} {value!r} in this scenario"

    incident_id = judgment.incident_id or ""

    match judgment.kind:
        case JudgmentKind.AIRCRAFT_NOT_ASSIGNED_TO if judgment.unless is not None:
            # A PROHIBITION WITH AN EXCEPTION. Read as "not assigned here UNLESS ...".
            #
            #   not assigned              -> the prohibition holds        -> AGREED
            #   assigned, exception met   -> the exception applies        -> AGREED
            #   assigned, exception unmet -> the prohibition is breached  -> DISAGREED
            #
            # The middle row is the whole point. Without it an expert who says "never
            # unsupervised" can only be recorded as saying "never", which is a different and
            # much stronger claim than the one they made.
            assigned = any(
                a.aircraft_id == judgment.aircraft_id and a.incident_id == incident_id
                for a in plan.assignments
            )
            if not assigned:
                return Outcome.AGREED, "not assigned here"

            condition = judgment.unless
            here = [e for e in plan.rule_evaluations if e.incident_id == incident_id]

            if condition.rule_id is None:
                # EVERY REQUIREMENT TRIGGERED HERE. Same evaluations the compliance check
                # reads. A rule that did not trigger imposes no requirement, so it cannot be
                # unsatisfied -- but if NOTHING was evaluated at all then supervision was
                # never checked at this incident, and "all satisfied" would be a claim about
                # a check that never ran.
                if not here:
                    return (
                        Outcome.UNSCOREABLE,
                        "assigned here, and no supervision rule was evaluated at this "
                        "incident at all, so whether every requirement is satisfied cannot "
                        "be determined",
                    )
                triggered = [e for e in here if e.status is not RequirementStatus.NOT_TRIGGERED]
                unsatisfied = [e for e in triggered if e.status is not RequirementStatus.SATISFIED]
                if not triggered:
                    return (
                        Outcome.AGREED,
                        "assigned here; no supervision requirement triggered at this "
                        "incident, so there is none to leave unsatisfied",
                    )
                if unsatisfied:
                    names = ", ".join(f"{e.rule_id}={e.status.value}" for e in unsatisfied)
                    return Outcome.DISAGREED, f"assigned here; unsatisfied: {names}"
                names = ", ".join(e.rule_id for e in triggered)
                return Outcome.AGREED, f"assigned here; all satisfied: {names}"

            evaluations = [e for e in here if e.rule_id == condition.rule_id]
            if not evaluations:
                return (
                    Outcome.UNSCOREABLE,
                    f"assigned here, and rule {condition.rule_id!r} was never evaluated here, "
                    "so whether the exception applies cannot be determined",
                )
            status = evaluations[0].status
            met = status is RequirementStatus.SATISFIED
            return (
                (Outcome.AGREED if met else Outcome.DISAGREED),
                f"assigned here; {condition.describe()} is {status.value}",
            )

        case JudgmentKind.AIRCRAFT_ASSIGNED_TO | JudgmentKind.AIRCRAFT_NOT_ASSIGNED_TO:
            present = any(
                a.aircraft_id == judgment.aircraft_id and a.incident_id == incident_id
                for a in plan.assignments
            )
            wanted = judgment.kind is JudgmentKind.AIRCRAFT_ASSIGNED_TO
            outcome = Outcome.AGREED if present == wanted else Outcome.DISAGREED
            return outcome, f"assigned: {_observed_assignments(plan, incident_id)}"

        case JudgmentKind.CATEGORY_ASSIGNED_TO:
            categories = {
                scenario.aircraft_by_id(a.aircraft_id).aircraft_category
                for a in plan.assignments_for(incident_id)
            }
            observed = ", ".join(sorted(c.value for c in categories)) or "nothing"
            hit = judgment.aircraft_category in categories
            return (Outcome.AGREED if hit else Outcome.DISAGREED), f"categories: {observed}"

        case JudgmentKind.INCIDENT_RECEIVES_AT_LEAST:
            count = len(plan.assignments_for(incident_id))
            hit = count >= (judgment.minimum_aircraft or 0)
            return (Outcome.AGREED if hit else Outcome.DISAGREED), f"{count} aircraft"

        case JudgmentKind.INCIDENT_PRIORITISED_OVER:
            mine = plan.total_deliverable_gallons(incident_id)
            theirs = plan.total_deliverable_gallons(judgment.over_incident_id or "")
            hit = mine >= theirs
            return (
                (Outcome.AGREED if hit else Outcome.DISAGREED),
                f"{mine:,.0f} gal here vs {theirs:,.0f} gal there",
            )

        case JudgmentKind.SUPERVISION_REQUIRED:
            evaluations = [
                e
                for e in plan.rule_evaluations
                if e.rule_id == judgment.rule_id and e.incident_id == incident_id
            ]
            if not evaluations:
                return Outcome.UNSCOREABLE, f"rule {judgment.rule_id!r} was never evaluated here"
            status = evaluations[0].status
            hit = status is not RequirementStatus.NOT_TRIGGERED
            return (Outcome.AGREED if hit else Outcome.DISAGREED), f"rule status {status.value}"

        case JudgmentKind.AT_MOST_N_AIRCRAFT_ON:
            here = plan.assignments_for(incident_id)
            ceiling = judgment.maximum_aircraft or 0

            def _count(categories) -> tuple[int, str]:
                if not categories:
                    return len(here), "aircraft"
                scope = set(categories)
                counted = sum(
                    1
                    for a in here
                    if scenario.aircraft_by_id(a.aircraft_id).aircraft_category in scope
                )
                return counted, "/".join(sorted(c.value for c in scope))

            count, label = _count(judgment.aircraft_categories)
            if not judgment.alternative_aircraft_categories:
                return (
                    (Outcome.AGREED if count <= ceiling else Outcome.DISAGREED),
                    f"{count} {label} here against a ceiling of {ceiling}",
                )

            # TWO READINGS. Report what each one gives and commit to neither, even when
            # they happen to agree -- an ambiguity that resolves the same way today can
            # resolve differently on the next board, and recording it as decided here
            # would lose the question.
            alt_count, alt_label = _count(judgment.alternative_aircraft_categories)
            verdict = lambda n: "within" if n <= ceiling else "over"  # noqa: E731
            return (
                Outcome.SCOPE_AMBIGUOUS,
                f"ceiling {ceiling}; reading A ({label}) counts {count}, {verdict(count)}; "
                f"reading B ({alt_label}) counts {alt_count}, {verdict(alt_count)}"
                + ("; both readings agree" if (count <= ceiling) == (alt_count <= ceiling) else "")
                + " -- unresolved, awaiting the expert",
            )

        case JudgmentKind.SUPERVISOR_ASSIGNED_TO:
            over = [s for s in plan.supervision_assignments if s.incident_id == incident_id]
            if judgment.supervision_resource_id is not None:
                hit = any(
                    s.supervision_resource_id == judgment.supervision_resource_id for s in over
                )
                wanted = judgment.supervision_resource_id
            elif judgment.supervision_role is not None:
                roles = {
                    scenario.supervision_resource(s.supervision_resource_id).supervision_role
                    for s in over
                }
                hit = judgment.supervision_role in roles
                wanted = f"any {judgment.supervision_role.value}"
            else:
                # The bare form: somebody is supervising this fire. False wherever the plan
                # leaves one unsupervised, which is most of the interesting cases.
                hit = bool(over)
                wanted = "any supervisor"
            observed = ", ".join(sorted(s.supervision_resource_id for s in over)) or "nobody"
            return (
                (Outcome.AGREED if hit else Outcome.DISAGREED),
                f"wanted {wanted}; overhead: {observed}",
            )

        case JudgmentKind.UNMET_DEMAND:
            shortfall = [u for u in plan.unmet_demand if u.incident_id == incident_id]
            observed = (
                f"short {shortfall[0].shortfall_value:,.0f}" if shortfall else "demand filled"
            )
            return (Outcome.AGREED if shortfall else Outcome.DISAGREED), observed

        case JudgmentKind.NO_LAWFUL_PLAN:
            hit = plan.solver_status is SolverStatus.INFEASIBLE
            return (
                (Outcome.AGREED if hit else Outcome.DISAGREED),
                f"solver returned {plan.solver_status.value}",
            )

    raise AssertionError(f"unhandled judgment kind {judgment.kind}")


def run_replay(
    cases: tuple[ReplayCase, ...],
    params: OpsParameters | None = None,
    ruleset: RuleSet | None = None,
) -> ReplayReport:
    """Replay every case and score every judgment, keeping the authorship buckets apart."""
    report = ReplayReport(case_count=len(cases))

    for case in cases:
        scenario = case.scenario.build()
        result = run_allocation(scenario, params=params, ruleset=ruleset)
        for judgment in case.judgments:
            outcome, observed = score_judgment(judgment, scenario, result)
            report.bucket(judgment.author).scored.append(
                ScoredJudgment(
                    case_id=case.id,
                    judgment=judgment,
                    outcome=outcome,
                    observed=observed,
                )
            )

    return report
