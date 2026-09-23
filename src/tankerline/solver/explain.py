"""Explaining why a scenario has no plan.

An infeasible scenario returns why, never a quietly degraded plan. There is a real
temptation to relax something and hand back "the best we could do" -- but a dispatcher who
receives a plan has no way to know a constraint was dropped to produce it. So when the
model cannot be satisfied, Tankerline says what contradicts what.

Two mechanisms, in order of usefulness:

1. Dispatcher hard constraints enter the model as ASSUMPTION LITERALS, so CP-SAT can
   return the subset that cannot hold together. This names the actual culprits.
2. When the assumption set is empty -- infeasibility came from the scenario's own physics
   rather than from any instruction -- a diagnostic sweep reports which incidents and
   requirements could not be met and why.
"""

from __future__ import annotations

from ortools.sat.python import cp_model

from tankerline.domain.enums import Severity, SolverStatus
from tankerline.solver.context import SolveContext


def explain_infeasibility(
    ctx: SolveContext,
    built: object,
    solver: cp_model.CpSolver,
    status: SolverStatus,
) -> tuple[str, tuple[str, ...]]:
    """Return a human-readable explanation and the constraint ids implicated."""
    if status is SolverStatus.MODEL_INVALID:
        return (
            "The allocation model was rejected as invalid. This is a defect in Tankerline, "
            "not a property of the scenario.",
            (),
        )

    if status is SolverStatus.UNKNOWN:
        return (
            f"The solver reached its {ctx.params.solver_max_time_seconds:.0f} second limit "
            "without proving the scenario feasible or infeasible. No plan is returned, "
            "because a partial search result is not a plan.",
            (),
        )

    culprits = _assumption_culprits(ctx, built, solver)
    if culprits:
        lines = [
            "No plan satisfies all of the dispatcher's hard constraints. The following "
            "cannot hold together:"
        ]
        lines += [f"  - {text}" for _, text in culprits]
        lines.append("")
        lines.append(
            "Relax or remove one of these and re-run. Tankerline will not drop a "
            "constraint on its own."
        )
        return "\n".join(lines), tuple(cid for cid, _ in culprits)

    return _diagnose_without_assumptions(ctx), ()


def _assumption_culprits(
    ctx: SolveContext, built: object, solver: cp_model.CpSolver
) -> list[tuple[str, str]]:
    """Dispatcher constraints CP-SAT identified as jointly unsatisfiable."""
    literals = getattr(built, "assumption_literals", {})
    if not literals:
        return []

    try:
        indices = set(solver.SufficientAssumptionsForInfeasibility())
    except Exception:  # pragma: no cover - solver did not record an assumption core
        return []

    by_index = {literal.Index(): constraint_id for constraint_id, literal in literals.items()}
    culprits: list[tuple[str, str]] = []
    for index in indices:
        constraint_id = by_index.get(index)
        if constraint_id is None:
            continue
        for constraint in ctx.scenario.dispatcher_constraints:
            if constraint.constraint_id == constraint_id:
                culprits.append((constraint_id, constraint.describe()))
                break
    return culprits


def _diagnose_without_assumptions(ctx: SolveContext) -> str:
    """Explain an infeasibility that no dispatcher instruction caused.

    Reports what the scenario's own structure made impossible, so the reader learns
    something actionable rather than the word INFEASIBLE.
    """
    lines = [
        "No plan satisfies the scenario's hard constraints, and no dispatcher instruction "
        "is responsible. The binding problems are:"
    ]
    found = False

    for incident in ctx.scenario.incidents:
        incident_id = incident.incident_id

        productive = [
            aircraft_id
            for (aircraft_id, inc_id) in ctx.capacities
            if inc_id == incident_id and ctx.capacities[(aircraft_id, inc_id)].is_productive
        ]

        for rule in ctx.ruleset.hard_rules(night_ops_authorized=incident.night_ops_authorized):
            if rule.severity is not Severity.OVERHEAD_REQUIRED:
                continue
            for group in rule.requirement.all_of:
                available = [
                    resource.supervision_resource_id
                    for resource in ctx.supervision_resources
                    if ctx.supervision_reach.get(
                        (resource.supervision_resource_id, incident_id)
                    )
                    and ctx.supervision_reach[
                        (resource.supervision_resource_id, incident_id)
                    ].reachable
                    and group.is_satisfied_by(
                        resource.supervision_role,
                        resource.endorsements,
                        ctx.ruleset.role_satisfaction,
                    )
                ]
                if available:
                    continue
                if not _rule_can_fire_statically(ctx, rule, incident_id, productive):
                    continue
                found = True
                lines.append(
                    f"  - {incident_id}: rule {rule.rule_id} requires "
                    f"{group.describe()} overhead, and no reachable supervision resource "
                    f"can provide it ({rule.citation})."
                )

    if not found:
        lines.append(
            "  - No single cause was isolated. This usually means several demand caps, "
            "No Divert protections or minimum-aircraft requirements compete for the same "
            "aircraft."
        )

    lines.append("")
    lines.append(
        "Tankerline returns no plan rather than a plan that quietly breaks one of these."
    )
    return "\n".join(lines)


def _rule_can_fire_statically(
    ctx: SolveContext, rule, incident_id: str, productive_aircraft: list[str]
) -> bool:
    """Whether a rule could fire for an incident given the aircraft that could work it.

    Deliberately conservative: it answers "might this rule bind?", not "will it?". An
    over-inclusive diagnosis is more useful than a silent one.
    """
    from tankerline.domain.supervision import TriggerKind

    trigger = rule.trigger
    aircraft = [ctx.state(a).aircraft for a in productive_aircraft]

    match trigger.kind:
        case TriggerKind.CATEGORY_ASSIGNED:
            return any(a.aircraft_category is trigger.category for a in aircraft)
        case TriggerKind.AIRCRAFT_FLAG:
            return any(
                getattr(a, trigger.flag_name or "", None) is trigger.flag_value for a in aircraft
            )
        case TriggerKind.SUPERVISION_REQUESTED_BY_NONEMPTY:
            return bool(ctx.scenario.incident(incident_id).supervision_requested_by)
        case _:
            return False
