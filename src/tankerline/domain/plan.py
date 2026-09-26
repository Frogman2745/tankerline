"""Plans, violations, and the paired result a run produces."""

from __future__ import annotations

from datetime import datetime

from pydantic import ConfigDict, Field

from tankerline.domain.enums import (
    AircraftCategory,
    DemandCapUnit,
    DeviationReason,
    PlanCompliance,
    Severity,
    SolverStatus,
    ViolationCode,
)
from tankerline.domain.provenance import Citation, Provenanced
from tankerline.domain.supervision import RuleEvaluation


class Assignment(Provenanced):
    """One delivery aircraft sent to one incident."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    aircraft_id: str
    incident_id: str

    #: Distance retained for audit even when selection was by arrival time, so the literal
    #: CISRM criterion survives alongside the one actually used.
    distance_nm: float
    estimated_departure_at: datetime
    estimated_arrival_at: datetime

    #: Sorties achievable inside the evaluation window, after duty, light and endurance
    #: bounds. Derived before the solve, never a decision variable.
    sorties_in_window: int = Field(ge=0)
    deliverable_gallons: float = Field(ge=0.0)

    refill_site_id: str | None = None
    cycle_time_minutes: float | None = None

    #: True when this assignment diverts an aircraft already committed elsewhere.
    is_divert: bool = False


class SupervisionAssignment(Provenanced):
    """One supervision resource placed over one incident."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    supervision_resource_id: str
    incident_id: str
    distance_nm: float
    estimated_arrival_at: datetime
    satisfies_rule_ids: tuple[str, ...] = ()


class UnmetDemand(Provenanced):
    """What an incident asked for and did not get.

    Unmet demand is NOT a violation. Leaving an incident short is a cost the objective
    competes over; it is what triage looks like when there is not enough to go round. Only
    an illegal assignment is a violation.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    incident_id: str
    demand_cap_value: float
    demand_cap_unit: DemandCapUnit
    filled_value: float
    shortfall_value: float
    requested_by_category: dict[AircraftCategory, int] = Field(default_factory=dict)
    filled_by_category: dict[AircraftCategory, int] = Field(default_factory=dict)


class HeldAircraft(Provenanced):
    """An aircraft committed to an incident that is NOT flying the mission.

    THE THIRD STATE. `Divertibility.NO_DIVERT` used to mean two things at once: this
    aircraft may not be taken away, AND this aircraft is delivering. The solver pinned its
    assignment variable to 1, so when the supervision its presence required could not be
    provided, the requirement was unsatisfiable, the pin was immovable, and the whole
    scenario returned INFEASIBLE -- every other fire on the board lost its plan because one
    protected aircraft had no supervisor. Measured at 22 of 120 scenarios and 60
    fire-coverages; see docs/GAP_ANALYSIS.md.

    Held separates them. The aircraft stays visibly committed here and available to nothing
    else, and it contributes no gallons, so the fire's shortfall appears in `unmet_demand`
    exactly as any other unfilled demand does. There is deliberately NO covered/uncovered
    flag: the model already expresses coverage as a quantity against the demand cap, and a
    second parallel concept would have to be kept in agreement with the first forever.

    A held aircraft is also excluded from supervision TRIGGER counts, because it is not
    flying and an aircraft that is not flying does not need supervising. It remains eligible
    to satisfy nothing -- it is a delivery aircraft, not a supervisor.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    aircraft_id: str
    incident_id: str

    #: Why it is held rather than flying, in a phrase a dispatcher can act on.
    reason: str

    #: The hard supervision rules that could not be satisfied for this incident.
    unmet_rule_ids: tuple[str, ...] = ()


class ActionItem(Provenanced):
    """Something the dispatcher must order, which never blocks the plan.

    ORDER_REQUIRED supervision produces these. Per CA_CISRM_2026 p.88 an ordered resource
    shall be *ordered*; operations may continue while it is en route, on order, or
    unavailable. Turning that into a hard constraint would refuse plans that policy
    permits.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    incident_id: str
    rule_id: str
    text: str
    severity: Severity
    citation: Citation


class Violation(Provenanced):
    """One hard-constraint breach found by the independent validator."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: ViolationCode
    detail: str
    aircraft_id: str | None = None
    incident_id: str | None = None
    site_id: str | None = None
    rule_id: str | None = None
    citation: Citation | None = None

    def __str__(self) -> str:
        subject = " ".join(
            part for part in (self.aircraft_id, self.incident_id, self.site_id) if part is not None
        )
        return f"[{self.code.value}] {subject}: {self.detail}".replace("  ", " ")


class ValidationReport(Provenanced):
    """Everything the independent validator found.

    A report with no violations is the target. A report is not a pass/fail flag: the
    per-violation detail is what makes a failure diagnosable.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    plan_label: str
    violations: tuple[Violation, ...] = ()
    checks_run: tuple[str, ...] = ()

    #: Sources cited by this plan whose verification status is UNVERIFIED. Present so no
    #: rendering path can omit the flag by forgetting to look.
    unverified_sources_cited: tuple[str, ...] = ()

    @property
    def is_clean(self) -> bool:
        return not self.violations

    def by_code(self, code: ViolationCode) -> tuple[Violation, ...]:
        return tuple(v for v in self.violations if v.code is code)


class AssignmentPlan(Provenanced):
    """One complete allocation proposal awaiting human approval."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    plan_label: str
    scenario_id: str
    decision_time: datetime
    solver_status: SolverStatus
    compliance: PlanCompliance = PlanCompliance.COMPLIANT

    assignments: tuple[Assignment, ...] = ()
    supervision_assignments: tuple[SupervisionAssignment, ...] = ()
    unmet_demand: tuple[UnmetDemand, ...] = ()
    action_items: tuple[ActionItem, ...] = ()

    #: Aircraft committed to an incident but not flying it. See `HeldAircraft`.
    held_aircraft: tuple[HeldAircraft, ...] = ()
    rule_evaluations: tuple[RuleEvaluation, ...] = ()

    objective_value: int | None = None

    #: Populated only when solver_status is INFEASIBLE. A plan is never degraded to avoid
    #: an explanation: an infeasible scenario returns why, not a plan that quietly breaks
    #: something.
    infeasibility_explanation: str | None = None
    infeasible_constraint_ids: tuple[str, ...] = ()

    @property
    def assigned_aircraft_ids(self) -> tuple[str, ...]:
        return tuple(a.aircraft_id for a in self.assignments)

    def assignments_for(self, incident_id: str) -> tuple[Assignment, ...]:
        return tuple(a for a in self.assignments if a.incident_id == incident_id)

    def supervision_for(self, incident_id: str) -> tuple[SupervisionAssignment, ...]:
        return tuple(s for s in self.supervision_assignments if s.incident_id == incident_id)

    def total_deliverable_gallons(self, incident_id: str) -> float:
        return sum(a.deliverable_gallons for a in self.assignments_for(incident_id))


class Deviation(Provenanced):
    """One divergence between the baseline and the optimized plan.

    These are the tool's core training and after-action output, which is why nothing in
    the objective penalises them.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    incident_id: str
    baseline_aircraft_ids: tuple[str, ...]
    optimized_aircraft_ids: tuple[str, ...]
    reason: DeviationReason
    explanation: str
    delta_gallons: float = 0.0

    @property
    def added(self) -> tuple[str, ...]:
        return tuple(sorted(set(self.optimized_aircraft_ids) - set(self.baseline_aircraft_ids)))

    @property
    def removed(self) -> tuple[str, ...]:
        return tuple(sorted(set(self.baseline_aircraft_ids) - set(self.optimized_aircraft_ids)))


class AllocationResult(Provenanced):
    """What one run produces: two plans, their validation, and the deviations between them.

    Both plans are checked by the same independent validator. That the baseline is
    produced by a greedy algorithm the solver had no part in makes it a genuine second
    exercise of the checker, not a rehearsal of the solver's own assumptions.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    scenario_id: str
    decision_time: datetime

    baseline_plan: AssignmentPlan
    optimized_plan: AssignmentPlan

    baseline_validation: ValidationReport
    optimized_validation: ValidationReport

    deviations: tuple[Deviation, ...] = ()

    @property
    def is_clean(self) -> bool:
        return self.baseline_validation.is_clean and self.optimized_validation.is_clean
