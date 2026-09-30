"""Comparing the optimized plan against the closest-resource baseline.

This is the tool's core training and after-action output, which is exactly why nothing in
the objective penalises a deviation. The point is not to match standard practice; it is to
show precisely where and why value-weighted allocation departs from it, so a human can
judge whether the departure was worth it.

A deviation with reason UNEXPLAINED is a real answer, not a failure. Claiming a specific
cause the evidence does not support would be worse than admitting the comparison is
ambiguous.
"""

from __future__ import annotations

from tankerline.domain.enums import DemandCapUnit, DeviationReason
from tankerline.domain.plan import AssignmentPlan, Deviation
from tankerline.solver.context import SolveContext


def _ids_for(plan: AssignmentPlan, incident_id: str) -> tuple[str, ...]:
    return tuple(sorted(a.aircraft_id for a in plan.assignments_for(incident_id)))


def _incident_of(plan: AssignmentPlan, aircraft_id: str) -> str | None:
    for assignment in plan.assignments:
        if assignment.aircraft_id == aircraft_id:
            return assignment.incident_id
    return None


def _infer_reason(
    ctx: SolveContext,
    incident_id: str,
    baseline: AssignmentPlan,
    optimized: AssignmentPlan,
    removed: tuple[str, ...],
    added: tuple[str, ...],
) -> tuple[DeviationReason, str]:
    """Why the optimized plan differs here."""
    value_here = ctx.value_scores[incident_id]

    # An aircraft the baseline put here and the optimizer sent to a higher-value incident.
    for aircraft_id in removed:
        moved_to = _incident_of(optimized, aircraft_id)
        if moved_to is None:
            continue
        value_there = ctx.value_scores.get(moved_to, 0)
        if value_there > value_here:
            return (
                DeviationReason.HIGHER_VALUE_AT_RISK_ELSEWHERE,
                f"{aircraft_id} was sent to {moved_to} instead, whose value at risk "
                f"({value_there}) exceeds this incident's ({value_here})",
            )

    # The incident is already at its cap, so more aircraft would add nothing.
    cap = ctx.demand_caps[incident_id]
    optimized_here = optimized.assignments_for(incident_id)
    filled = (
        sum(a.deliverable_gallons for a in optimized_here)
        if cap.unit is DemandCapUnit.GALLONS
        else float(len(optimized_here))
    )
    if removed and filled >= cap.value:
        return (
            DeviationReason.DEMAND_CAP_REACHED,
            f"the incident is already at its demand cap of {cap.value:g} "
            f"{cap.unit.value.lower()}, so further aircraft add no scored capacity",
        )

    # The baseline had to skip an aircraft because supervision could not be provided.
    for aircraft_id in added:
        if _incident_of(baseline, aircraft_id) is None:
            return (
                DeviationReason.ORDER_TYPE_MATCH,
                f"{aircraft_id} was unassigned in the baseline and is used here, "
                "improving order satisfaction or delivered capacity",
            )

    for aircraft_id in removed:
        if _incident_of(optimized, aircraft_id) is None:
            state = (
                ctx.state(aircraft_id)
                if aircraft_id in {s.aircraft_id for s in ctx.states}
                else None
            )
            if state is not None and state.current_assignment:
                return (
                    DeviationReason.NO_DIVERT_PROTECTED,
                    f"{aircraft_id} remains on its current assignment rather than being "
                    "diverted here",
                )
            return (
                DeviationReason.DUTY_OR_DAYLIGHT_LIMIT,
                f"{aircraft_id} is left unassigned; it contributes less scored capacity "
                "than the objective requires to justify committing it",
            )

    # Everything above claims a CAUSE. This claims only an observation: the aircraft the
    # baseline put here are working other fires. It is the last rung before giving up, and
    # it exists because "no single cause was isolated" was the answer for three of four
    # deviations on seed 100 -- true, and useless to the reader looking at the page.
    moved = [
        (aircraft_id, _incident_of(optimized, aircraft_id))
        for aircraft_id in removed
        if _incident_of(optimized, aircraft_id) is not None
    ]
    arrived = [
        (aircraft_id, _incident_of(baseline, aircraft_id))
        for aircraft_id in added
        if _incident_of(baseline, aircraft_id) is not None
    ]
    if arrived and not moved:
        # The mirror of the rung below. An incident the baseline left empty and the
        # optimizer worked has nothing REMOVED to explain, so every causal rung above it
        # misses and the answer was UNEXPLAINED -- seed 100's INC-03, which the baseline
        # skipped entirely and the optimizer gave two tankers.
        where = ", ".join(f"{a} from {f}" for a, f in sorted(arrived))
        return (
            DeviationReason.REDEPLOYED_ACROSS_INCIDENTS,
            f"the baseline worked this incident with {len(baseline.assignments_for(incident_id))} "
            f"aircraft and the optimizer drew capacity here from elsewhere: {where}",
        )

    if moved:
        where = ", ".join(f"{aircraft_id} to {to}" for aircraft_id, to in sorted(moved))
        return (
            DeviationReason.REDEPLOYED_ACROSS_INCIDENTS,
            f"the aircraft the baseline sent here are working other incidents: {where}. "
            f"No value-at-risk ordering explains it -- this incident scores {value_here} "
            "and the destinations do not all score higher",
        )

    return (
        DeviationReason.UNEXPLAINED,
        "the two plans differ here and no single cause was isolated",
    )


def build_deviations(
    ctx: SolveContext,
    baseline: AssignmentPlan,
    optimized: AssignmentPlan,
) -> tuple[Deviation, ...]:
    """One deviation per incident where the two plans disagree."""
    deviations: list[Deviation] = []

    for incident in ctx.scenario.incidents:
        incident_id = incident.incident_id
        baseline_ids = _ids_for(baseline, incident_id)
        optimized_ids = _ids_for(optimized, incident_id)

        if baseline_ids == optimized_ids:
            continue

        removed = tuple(sorted(set(baseline_ids) - set(optimized_ids)))
        added = tuple(sorted(set(optimized_ids) - set(baseline_ids)))

        reason, explanation = _infer_reason(ctx, incident_id, baseline, optimized, removed, added)

        delta = optimized.total_deliverable_gallons(
            incident_id
        ) - baseline.total_deliverable_gallons(incident_id)

        deviations.append(
            Deviation(
                incident_id=incident_id,
                baseline_aircraft_ids=baseline_ids,
                optimized_aircraft_ids=optimized_ids,
                reason=reason,
                explanation=explanation,
                delta_gallons=delta,
            )
        )

    return tuple(deviations)
