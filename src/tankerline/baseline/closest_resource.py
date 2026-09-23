"""The closest-resource baseline: standard initial-attack practice, greedily applied.

CISRM p.77 describes dispatching the resource with the shortest distance that reaches the
incident first, regardless of controlling agency, and the same section requires
availability and delivery time to be considered when choosing the source.

Those two readings can disagree. A nearer aircraft that is not yet available arrives later
than a further one that is ready now. This implementation selects by EARLIEST FEASIBLE
ARRIVAL and retains the distance anyway, recording whether the selected resource was also
the closest by distance. The literal criterion survives in the audit rather than being
silently redefined.

    departure = max(decision_time, available_at)
    arrival   = departure + mobilization + travel

The baseline is a genuinely separate implementation from the CP-SAT model -- no shared
search, no shared objective. That makes running both through the same independent
validator a real second exercise of the checker.
"""

from __future__ import annotations

from dataclasses import dataclass

from tankerline.domain.enums import (
    DemandCapUnit,
    PlanCompliance,
    Severity,
    SolverStatus,
)
from tankerline.domain.plan import Assignment, AssignmentPlan, SupervisionAssignment, UnmetDemand
from tankerline.solver.context import SolveContext
from tankerline.solver.rule_report import evaluate_rules_against_plan
from tankerline.solver.trigger_eval import rule_fires_for


@dataclass(frozen=True, slots=True)
class BaselineChoice:
    """One selection, with both criteria retained for audit."""

    aircraft_id: str
    incident_id: str
    distance_nm: float
    closest_by_distance: bool
    selected_by_eta: bool
    selection_reason: str


def _incident_order(ctx: SolveContext):
    """Incidents in the order a dispatcher would work them.

    Priority first (lower number is higher priority), then value at risk, then id so the
    result is deterministic for equal-ranked incidents.
    """
    return sorted(
        ctx.scenario.incidents,
        key=lambda i: (i.incident_priority, -ctx.value_scores[i.incident_id], i.incident_id),
    )


def _cap_reached(ctx: SolveContext, incident_id: str, chosen: list[Assignment]) -> bool:
    cap = ctx.demand_caps[incident_id]
    here = [a for a in chosen if a.incident_id == incident_id]
    if cap.unit is DemandCapUnit.GALLONS:
        return sum(a.deliverable_gallons for a in here) >= cap.value
    return len(here) >= int(cap.value)


def _assignment_from(ctx: SolveContext, aircraft_id: str, incident_id: str) -> Assignment:
    capacity = ctx.capacity(aircraft_id, incident_id)
    assert capacity is not None and capacity.first_arrival_at is not None
    state = ctx.state(aircraft_id)
    return Assignment(
        aircraft_id=aircraft_id,
        incident_id=incident_id,
        distance_nm=capacity.distance_nm,
        estimated_departure_at=capacity.departure_at or state.available_at,
        estimated_arrival_at=capacity.first_arrival_at,
        sorties_in_window=capacity.sorties,
        deliverable_gallons=capacity.deliverable_gallons,
        refill_site_id=capacity.refill_site_id,
        cycle_time_minutes=capacity.cycle_time_minutes,
        is_divert=bool(state.current_assignment and state.current_assignment != incident_id),
    )


def _supervisors_satisfying(
    ctx: SolveContext,
    rule,
    incident_id: str,
    used_supervisors: dict[str, int],
) -> list[str] | None:
    """One supervisor per unmet requirement group, or None if the rule cannot be met."""
    picked: list[str] = []
    for group in rule.requirement.all_of:
        candidates = []
        for resource in ctx.supervision_resources:
            reach = ctx.supervision_reach.get((resource.supervision_resource_id, incident_id))
            if reach is None or not reach.reachable:
                continue
            limit = min(
                resource.max_simultaneous_incidents,
                ctx.params.default_max_incidents_per_supervisor
                if resource.coverage_mode.value == "SINGLE_INCIDENT"
                else resource.max_simultaneous_incidents,
            )
            already = used_supervisors.get(resource.supervision_resource_id, 0)
            covers_this = resource.supervision_resource_id in picked
            if already >= limit and not covers_this:
                continue
            if not group.is_satisfied_by(
                resource.supervision_role,
                resource.endorsements,
                ctx.ruleset.role_satisfaction,
            ):
                continue
            candidates.append((reach.arrival_at, resource.supervision_resource_id))

        if not candidates:
            return None
        candidates.sort(key=lambda pair: (pair[0], pair[1]))
        chosen = candidates[0][1]
        if chosen not in picked:
            picked.append(chosen)
    return picked


def build_baseline_plan(
    ctx: SolveContext, *, plan_label: str = "closest_resource"
) -> AssignmentPlan:
    """Greedily fill each incident with the earliest-arriving legal resource."""
    chosen: list[Assignment] = []
    supervisors: list[SupervisionAssignment] = []
    used_aircraft: set[str] = set()
    used_supervisors: dict[str, int] = {}
    choices: list[BaselineChoice] = []

    # No Divert first: a protected aircraft is not available to anything else
    # (CA_CISRM_2026 p.79).
    for incident in ctx.scenario.incidents:
        for aircraft_id in incident.no_divert_aircraft_ids:
            try:
                state = ctx.state(aircraft_id)
            except KeyError:
                continue
            if state.current_assignment != incident.incident_id:
                continue
            capacity = ctx.capacity(aircraft_id, incident.incident_id)
            if capacity is None or not capacity.is_productive:
                used_aircraft.add(aircraft_id)
                continue
            chosen.append(_assignment_from(ctx, aircraft_id, incident.incident_id))
            used_aircraft.add(aircraft_id)

    for incident in _incident_order(ctx):
        incident_id = incident.incident_id

        candidates = [
            (capacity.first_arrival_at, capacity.distance_nm, aircraft_id)
            for (aircraft_id, inc_id), capacity in ctx.capacities.items()
            if inc_id == incident_id
            and capacity.is_productive
            and aircraft_id not in used_aircraft
            and capacity.first_arrival_at is not None
        ]
        if not candidates:
            continue

        nearest_by_distance = min(candidates, key=lambda c: (c[1], c[2]))[2]
        candidates.sort(key=lambda c: (c[0], c[1], c[2]))

        for arrival, distance, aircraft_id in candidates:
            if _cap_reached(ctx, incident_id, chosen):
                break

            tentative = chosen + [_assignment_from(ctx, aircraft_id, incident_id)]
            needed: list[SupervisionAssignment] = []
            blocked = False

            for rule in ctx.ruleset.applicable_to(
                night_ops_authorized=incident.night_ops_authorized
            ):
                if rule.severity is not Severity.OVERHEAD_REQUIRED:
                    continue
                if not rule_fires_for(ctx, rule, incident_id, tentative, supervisors + needed):
                    continue

                already = [
                    s.supervision_resource_id
                    for s in supervisors + needed
                    if s.incident_id == incident_id
                ]
                satisfied = all(
                    any(
                        group.is_satisfied_by(
                            ctx.scenario.supervision_resource(rid).supervision_role,
                            ctx.scenario.supervision_resource(rid).endorsements,
                            ctx.ruleset.role_satisfaction,
                        )
                        for rid in already
                    )
                    for group in rule.requirement.all_of
                )
                if satisfied:
                    continue

                picks = _supervisors_satisfying(ctx, rule, incident_id, used_supervisors)
                if picks is None:
                    blocked = True
                    break
                for resource_id in picks:
                    if any(
                        s.supervision_resource_id == resource_id and s.incident_id == incident_id
                        for s in supervisors + needed
                    ):
                        continue
                    reach = ctx.supervision_reach[(resource_id, incident_id)]
                    needed.append(
                        SupervisionAssignment(
                            supervision_resource_id=resource_id,
                            incident_id=incident_id,
                            distance_nm=reach.distance_nm,
                            estimated_arrival_at=reach.arrival_at or ctx.scenario.decision_time,
                            satisfies_rule_ids=(rule.rule_id,),
                        )
                    )

            if blocked:
                # Adding this aircraft would demand supervision the scenario cannot
                # provide. Standard practice would not fly it unsupervised, so it is
                # skipped rather than assigned into a violation.
                continue

            chosen = tentative
            used_aircraft.add(aircraft_id)
            for placement in needed:
                supervisors.append(placement)
                used_supervisors[placement.supervision_resource_id] = (
                    used_supervisors.get(placement.supervision_resource_id, 0) + 1
                )

            choices.append(
                BaselineChoice(
                    aircraft_id=aircraft_id,
                    incident_id=incident_id,
                    distance_nm=distance,
                    closest_by_distance=aircraft_id == nearest_by_distance,
                    selected_by_eta=True,
                    selection_reason=(
                        "closest by distance and earliest arrival"
                        if aircraft_id == nearest_by_distance
                        else (
                            f"earliest feasible arrival at {arrival.isoformat()}; "
                            f"{nearest_by_distance} is nearer by distance but does not "
                            "reach the incident first"
                        )
                    ),
                )
            )

    evaluations, action_items = evaluate_rules_against_plan(ctx, chosen, supervisors)
    unmet = _unmet(ctx, chosen)

    return AssignmentPlan(
        plan_label=plan_label,
        scenario_id=ctx.scenario.scenario_id,
        decision_time=ctx.scenario.decision_time,
        solver_status=SolverStatus.FEASIBLE,
        compliance=PlanCompliance.COMPLIANT,
        assignments=tuple(chosen),
        supervision_assignments=tuple(supervisors),
        unmet_demand=tuple(unmet),
        action_items=tuple(action_items),
        rule_evaluations=tuple(evaluations),
        assumption_flags=tuple(
            f"{c.aircraft_id}->{c.incident_id}: {c.selection_reason}"
            for c in choices
            if not c.closest_by_distance
        ),
    )


def _unmet(ctx: SolveContext, chosen: list[Assignment]) -> list[UnmetDemand]:
    unmet: list[UnmetDemand] = []
    for incident in ctx.scenario.incidents:
        cap = ctx.demand_caps[incident.incident_id]
        here = [a for a in chosen if a.incident_id == incident.incident_id]
        filled = (
            sum(a.deliverable_gallons for a in here)
            if cap.unit is DemandCapUnit.GALLONS
            else float(len(here))
        )
        filled_by_category: dict = {}
        for assignment in here:
            category = ctx.state(assignment.aircraft_id).aircraft.aircraft_category
            filled_by_category[category] = filled_by_category.get(category, 0) + 1

        shortfall = max(0.0, cap.value - filled)
        if shortfall > 0 or incident.requested_aircraft_by_category:
            unmet.append(
                UnmetDemand(
                    incident_id=incident.incident_id,
                    demand_cap_value=cap.value,
                    demand_cap_unit=cap.unit,
                    filled_value=filled,
                    shortfall_value=shortfall,
                    requested_by_category=dict(incident.requested_aircraft_by_category),
                    filled_by_category=filled_by_category,
                )
            )
    return unmet
