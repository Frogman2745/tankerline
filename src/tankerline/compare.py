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

from tankerline.domain.constraint import ConstraintKind, ConstraintStrength, DispatcherConstraint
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


def _cite(constraint: DispatcherConstraint) -> str:
    said = f': "{constraint.origin_text}"' if constraint.origin_text else ""
    return f"({constraint.constraint_id}{said})"


def _dispatcher_attribution(
    ctx: SolveContext,
    incident_id: str,
    optimized: AssignmentPlan,
    removed: tuple[str, ...],
    added: tuple[str, ...],
) -> tuple[list[str], list[str], set[str], set[str]]:
    """Which differences here a HARD dispatcher instruction forced, and the words for it.

    Returns the causal clauses, the context clauses (count limits the plan sits exactly
    at), and the removed and added aircraft the causal clauses account for.

    PER AIRCRAFT, NOT PER INCIDENT. One deviation routinely mixes causes. Seed 100 with
    "Hold SYN-AC-000." removes three aircraft from SYN-INC-01: SYN-AC-000 because the
    dispatcher held it, and SYN-AC-005 and SYN-AC-006 because the optimizer sent them
    elsewhere. Claiming the whole deviation for the instruction -- the first version of
    this did, returning on the first hold it found -- credits the optimizer's two
    decisions to a human, which is the original bug pointed the other way.

    Only HARD constraints are claimed as a cause. A SOFT preference leans the objective
    rather than deciding it, so attributing a move to one would overstate what is known.
    """
    hard = [c for c in ctx.scenario.dispatcher_constraints]
    clauses: list[str] = []
    context: list[str] = []
    explained_removed: set[str] = set()
    explained_added: set[str] = set()

    for aircraft_id in removed:
        for c in hard:
            if c.aircraft_id != aircraft_id:
                continue
            if c.kind is ConstraintKind.HOLD_AIRCRAFT:
                clause = f"{aircraft_id} is held by dispatcher instruction {_cite(c)}"
            elif (
                c.kind is ConstraintKind.EXCLUDE_AIRCRAFT_FROM_INCIDENT
                and c.incident_id == incident_id
            ):
                clause = (
                    f"{aircraft_id} is excluded from this incident by dispatcher "
                    f"instruction {_cite(c)}"
                )
            elif (
                c.kind is ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT
                and c.incident_id != incident_id
                and _incident_of(optimized, aircraft_id) == c.incident_id
            ):
                clause = (
                    f"{aircraft_id} is pinned to {c.incident_id} by dispatcher "
                    f"instruction {_cite(c)}"
                )
            else:
                continue
            clauses.append(clause)
            explained_removed.add(aircraft_id)
            break

    for aircraft_id in added:
        for c in hard:
            if (
                c.kind
                in (ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT, ConstraintKind.PREFER_AIRCRAFT_ON_INCIDENT)
                and c.aircraft_id == aircraft_id
                and c.incident_id == incident_id
            ):
                clauses.append(
                    f"{aircraft_id} is pinned to this incident by dispatcher instruction {_cite(c)}"
                )
                explained_added.add(aircraft_id)
                break

    # COUNT LIMITS ARE CONTEXT, NOT A CAUSE. Whether a limit changed anything depends on
    # the plan the solver would have produced WITHOUT it, and this function never sees
    # that plan. "No more than 2 aircraft on SYN-INC-01" on seed 100 changes nothing --
    # the optimizer already chooses exactly two there unprompted -- so crediting the cap
    # with the two removals would be a causal claim with nothing behind it. A hold is
    # different: "SYN-AC-000 is held" is literally why that aircraft is absent, whatever
    # else might have happened. So a limit the plan sits exactly at is STATED, the moves
    # are still explained on the optimizer's terms, and no aircraft is marked as
    # accounted for by it.
    n_optimized = len(optimized.assignments_for(incident_id))
    for c in hard:
        if c.incident_id != incident_id or c.count is None or n_optimized != c.count:
            continue
        if c.kind is ConstraintKind.MAXIMUM_AIRCRAFT_ON_INCIDENT:
            context.append(
                f"the dispatcher capped this incident at {c.count} aircraft {_cite(c)}, "
                "and this plan sits exactly at that limit"
            )
        elif c.kind is ConstraintKind.MINIMUM_AIRCRAFT_ON_INCIDENT:
            context.append(
                f"the dispatcher required at least {c.count} aircraft here {_cite(c)}, "
                "and this plan sits exactly at that minimum"
            )

    return clauses, context, explained_removed, explained_added


def _infer_reason(
    ctx: SolveContext,
    incident_id: str,
    baseline: AssignmentPlan,
    optimized: AssignmentPlan,
    removed: tuple[str, ...],
    added: tuple[str, ...],
) -> tuple[DeviationReason, str]:
    """Why the optimized plan differs here: the dispatcher's part, then the optimizer's.

    When an instruction accounts for every difference, the reason is
    DISPATCHER_CONSTRAINT. When it accounts for some, or a count limit is only context,
    the REMAINDER alone goes down the optimizer's ladder and its reason labels the
    deviation -- the optimizer's decision is the part a reviewer has to evaluate, since
    the dispatcher already knows why they held an aircraft -- and the explanation states
    the dispatcher's part first.
    """
    clauses, context, explained_removed, explained_added = _dispatcher_attribution(
        ctx, incident_id, optimized, removed, added
    )
    if not clauses and not context:
        return _optimizer_reason(ctx, incident_id, baseline, optimized, removed, added)

    said = "; ".join(clauses + context)
    rest_removed = tuple(a for a in removed if a not in explained_removed)
    rest_added = tuple(a for a in added if a not in explained_added)
    # Only a causal clause can account for a deviation outright. Context alone never
    # makes it DISPATCHER_CONSTRAINT, because context alone claims no cause.
    if clauses and not rest_removed and not rest_added:
        return DeviationReason.DISPATCHER_CONSTRAINT, said

    reason, rest = _optimizer_reason(
        ctx, incident_id, baseline, optimized, rest_removed, rest_added
    )
    return reason, f"{said}. Separately, {rest}"


def _optimizer_reason(
    ctx: SolveContext,
    incident_id: str,
    baseline: AssignmentPlan,
    optimized: AssignmentPlan,
    removed: tuple[str, ...],
    added: tuple[str, ...],
) -> tuple[DeviationReason, str]:
    """Why the optimizer's choices differ from standard practice here.

    Called with only the differences no dispatcher instruction accounts for.
    """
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
