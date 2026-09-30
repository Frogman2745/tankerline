"""The CP-SAT allocation model.

Decision variables are booleans over (aircraft, incident) and (supervisor, incident)
pairs. Everything quantitative -- sorties, gallons, arrival times -- was derived before the
model was built, which is what keeps a hundred-scenario test suite fast.

Dispatcher hard constraints enter as ASSUMPTION LITERALS rather than plain constraints.
That costs nothing when a scenario is feasible, and when it is not it lets the solver name
the contradicting subset instead of reporting a bare INFEASIBLE.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ortools.sat.python import cp_model

from tankerline.domain.constraint import ConstraintKind, ConstraintStrength, DispatcherConstraint
from tankerline.domain.enums import (
    DemandCapUnit,
    Severity,
    SolverStatus,
)
from tankerline.domain.plan import (
    ActionItem,
    Assignment,
    AssignmentPlan,
    HeldAircraft,
    SupervisionAssignment,
    UnmetDemand,
)
from tankerline.domain.supervision import RuleEvaluation
from tankerline.solver.context import (
    SolveContext,
    commitments_without_capacity,
    plan_compliance,
    unreported_wind_action_items,
)
from tankerline.solver.explain import explain_infeasibility
from tankerline.solver.supervision_model import add_supervision_constraints

STATUS_MAP = {
    cp_model.OPTIMAL: SolverStatus.OPTIMAL,
    cp_model.FEASIBLE: SolverStatus.FEASIBLE,
    cp_model.INFEASIBLE: SolverStatus.INFEASIBLE,
    cp_model.MODEL_INVALID: SolverStatus.MODEL_INVALID,
    cp_model.UNKNOWN: SolverStatus.UNKNOWN,
}


@dataclass
class BuiltModel:
    """A CP-SAT model plus the handles needed to read a solution back out."""

    model: cp_model.CpModel
    x: dict[tuple[str, str], cp_model.IntVar] = field(default_factory=dict)
    sup: dict[tuple[str, str], cp_model.IntVar] = field(default_factory=dict)

    #: One per No Divert pair: the aircraft is committed here but NOT flying the mission.
    #: Nothing else in the model reads it -- not the objective, not the capacity terms, and
    #: not the supervision triggers -- which is the whole point. See `HeldAircraft`.
    held: dict[tuple[str, str], cp_model.IntVar] = field(default_factory=dict)
    assumption_literals: dict[str, cp_model.IntVar] = field(default_factory=dict)
    supervision_vars: object | None = None


def build_model(ctx: SolveContext) -> BuiltModel:
    """Assemble the allocation model."""
    model = cp_model.CpModel()
    built = BuiltModel(model=model)
    params = ctx.params

    # --- decision variables ------------------------------------------------------------
    for aircraft_id, incident_id in ctx.productive_pairs():
        built.x[(aircraft_id, incident_id)] = model.NewBoolVar(f"x_{aircraft_id}_{incident_id}")

    for resource_id, incident_id in ctx.eligible_supervision_pairs():
        built.sup[(resource_id, incident_id)] = model.NewBoolVar(f"s_{resource_id}_{incident_id}")

    # --- each aircraft goes to at most one incident -------------------------------------
    for state in ctx.states:
        assignments = [v for (a, _), v in built.x.items() if a == state.aircraft_id]
        if assignments:
            model.AddAtMostOne(assignments)

    # --- supervisor coverage limits ----------------------------------------------------
    for resource in ctx.supervision_resources:
        covers = [v for (r, _), v in built.sup.items() if r == resource.supervision_resource_id]
        if not covers:
            continue
        limit = (
            min(resource.max_simultaneous_incidents, params.default_max_incidents_per_supervisor)
            if resource.coverage_mode.value == "SINGLE_INCIDENT"
            else resource.max_simultaneous_incidents
        )
        model.Add(sum(covers) <= limit)

    # --- No Divert ---------------------------------------------------------------------
    # An aircraft the IC has protected stays where it is (CA_CISRM_2026 p.79).
    #
    # STAYS WHERE IT IS, NOT NECESSARILY FLIES. `model.Add(var == 1)` used to be the whole
    # of this, and it asserted the aircraft was DELIVERING. When the supervision its
    # presence required could not be provided, the requirement was unsatisfiable and the
    # pin was immovable, so the entire scenario returned INFEASIBLE -- 22 of 120 corpus
    # scenarios, 60 fire-coverages lost, every other fire on the board dying because one
    # protected aircraft had no supervisor. Safe, and useless exactly when it matters.
    #
    # The commitment is now `flying + held == 1`: the aircraft is on this incident either
    # way and is available to nothing else, but held contributes no gallons and is excluded
    # from supervision trigger counts, because an aircraft that is not flying does not need
    # supervising. The objective rewards delivered gallons, so the solver prefers flying
    # whenever supervision can be found, and falls back to held only when it cannot.
    for incident in ctx.scenario.incidents:
        for aircraft_id in incident.no_divert_aircraft_ids:
            try:
                state = ctx.state(aircraft_id)
            except KeyError:
                continue
            if state.current_assignment != incident.incident_id:
                continue

            here = built.x.get((aircraft_id, incident.incident_id))
            if here is None:
                # No productive pair exists -- the aircraft cannot deliver here at all --
                # so there is nothing to hold it back FROM. It is simply unavailable
                # elsewhere, which the loop below still enforces.
                for (a, i), var in built.x.items():
                    if a == aircraft_id and i != incident.incident_id:
                        model.Add(var == 0)
                continue

            held = model.NewBoolVar(f"held_{aircraft_id}_{incident.incident_id}")
            built.held[(aircraft_id, incident.incident_id)] = held
            model.Add(here + held == 1)

            for (a, i), var in built.x.items():
                if a == aircraft_id and i != incident.incident_id:
                    model.Add(var == 0)

    # --- demand caps -------------------------------------------------------------------
    # A cap in aircraft or sorties bounds the assignment count. A cap in gallons saturates
    # the objective instead, and is applied there.
    for incident in ctx.scenario.incidents:
        cap = ctx.demand_caps[incident.incident_id]
        if cap.unit is DemandCapUnit.GALLONS:
            continue
        assigned = [v for (_, i), v in built.x.items() if i == incident.incident_id]
        if assigned:
            model.Add(sum(assigned) <= int(cap.value))

    # --- dispatcher constraints --------------------------------------------------------
    for constraint in ctx.scenario.dispatcher_constraints:
        _apply_dispatcher_constraint(model, ctx, built, constraint)

    # --- supervision -------------------------------------------------------------------
    built.supervision_vars = add_supervision_constraints(model, ctx, built.x, built.sup)

    # --- objective ---------------------------------------------------------------------
    _add_objective(model, ctx, built)

    return built


def _apply_dispatcher_constraint(
    model: cp_model.CpModel,
    ctx: SolveContext,
    built: BuiltModel,
    constraint: DispatcherConstraint,
) -> None:
    """Apply one dispatcher instruction.

    HARD constraints are gated behind an assumption literal, so an infeasible scenario can
    name which instructions contradict each other.
    """
    hard = constraint.strength is ConstraintStrength.HARD
    if hard:
        literal = model.NewBoolVar(f"assume_{constraint.constraint_id}")
        built.assumption_literals[constraint.constraint_id] = literal
        model.AddAssumption(literal)
    else:
        literal = None

    def enforce(expression) -> None:
        if literal is not None:
            model.Add(expression).OnlyEnforceIf(literal)
        else:
            model.Add(expression)

    match constraint.kind:
        case ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT:
            key = (constraint.aircraft_id, constraint.incident_id)
            if key in built.x:
                enforce(built.x[key] == 1)
            elif literal is not None:
                # The pinned pair has no variable at all: the aircraft cannot productively
                # work that incident. Force the assumption false so the explanation names
                # this constraint rather than reporting an unattributed infeasibility.
                model.Add(literal == 0)

        case ConstraintKind.EXCLUDE_AIRCRAFT_FROM_INCIDENT:
            key = (constraint.aircraft_id, constraint.incident_id)
            if key in built.x:
                enforce(built.x[key] == 0)

        case ConstraintKind.HOLD_AIRCRAFT:
            held = [v for (a, _), v in built.x.items() if a == constraint.aircraft_id]
            for var in held:
                enforce(var == 0)

        case ConstraintKind.MINIMUM_AIRCRAFT_ON_INCIDENT:
            assigned = [v for (_, i), v in built.x.items() if i == constraint.incident_id]
            if assigned:
                enforce(sum(assigned) >= (constraint.count or 0))
            elif literal is not None and (constraint.count or 0) > 0:
                model.Add(literal == 0)

        case ConstraintKind.MAXIMUM_AIRCRAFT_ON_INCIDENT:
            assigned = [v for (_, i), v in built.x.items() if i == constraint.incident_id]
            if assigned:
                enforce(sum(assigned) <= (constraint.count or 0))

        case ConstraintKind.PREFER_AIRCRAFT_ON_INCIDENT:
            # Soft only; handled as an objective bonus.
            pass


def _add_objective(model: cp_model.CpModel, ctx: SolveContext, built: BuiltModel) -> None:
    """Value-weighted deliverable capacity, order satisfaction, minus soft penalties."""
    params = ctx.params
    terms: list[object] = []

    w_capacity = params.objective_weight("delivered_capacity")
    w_order = params.objective_weight("requested_type_match")
    w_divert = params.objective_weight("divert_penalty")
    w_unmet_sup = params.objective_weight("unmet_recommended_supervision_penalty")
    w_relaxed = params.objective_weight("relaxed_overhead_supervision_penalty")

    for incident in ctx.scenario.incidents:
        incident_id = incident.incident_id
        value = ctx.value_scores[incident_id]
        cap = ctx.demand_caps[incident_id]

        contributions = []
        for (aircraft_id, inc_id), var in built.x.items():
            if inc_id != incident_id:
                continue
            capacity = ctx.capacity(aircraft_id, incident_id)
            if capacity is None:
                continue
            contributions.append(int(round(capacity.deliverable_gallons)) * var)

        if not contributions:
            continue

        total = sum(contributions)
        if cap.unit is DemandCapUnit.GALLONS:
            # Saturate: the gallon past what the incident can absorb is worth nothing, and
            # without this the optimizer concentrates everything on the top-valued fire.
            ceiling = int(cap.value)
            scored = model.NewIntVar(0, ceiling, f"scored_{incident_id}")
            raw = model.NewIntVar(
                0,
                max(
                    ceiling,
                    sum(
                        int(round(ctx.capacity(a, incident_id).deliverable_gallons))  # type: ignore[union-attr]
                        for (a, i) in built.x
                        if i == incident_id
                    ),
                ),
                f"raw_{incident_id}",
            )
            model.Add(raw == total)
            model.AddMinEquality(scored, [raw, ceiling])
            terms.append(w_capacity * value * scored)
        else:
            terms.append(w_capacity * value * total)

        # Order satisfaction: a separate term, so filling the need with different iron is
        # allowed but scores less than filling the order as written.
        for category, requested in incident.requested_aircraft_by_category.items():
            matching = [
                var
                for (aircraft_id, inc_id), var in built.x.items()
                if inc_id == incident_id
                and ctx.state(aircraft_id).aircraft.aircraft_category is category
            ]
            if not matching:
                continue
            matched = model.NewIntVar(0, requested, f"order_{incident_id}_{category.value}")
            model.AddMinEquality(matched, [sum(matching), model.NewConstant(requested)])
            terms.append(w_order * matched)

    # Held is a LAST RESORT, not a free alternative to flying.
    #
    # `x + held == 1` makes the two states mutually exclusive but says nothing about
    # preferring one. With no penalty they cost the same, and on seed 118 the solver held a
    # protected 4,000-gallon tanker so its supervisor could clear two other aircraft onto
    # the same fire -- the entire suite passed with that behaviour, which is why it was
    # found by reading a plan rather than by a red test. The SME's rule has a condition:
    # hold "if required aerial supervision is unavailable", so flying must win whenever it
    # is possible at all.
    w_held = params.objective_weight("held_aircraft_penalty")
    for var in built.held.values():
        terms.append(-w_held * var)

    # Divert penalty: moving an aircraft already committed elsewhere has a cost.
    for (aircraft_id, incident_id), var in built.x.items():
        state = ctx.state(aircraft_id)
        if state.current_assignment and state.current_assignment != incident_id:
            terms.append(-w_divert * var)

    # Soft dispatcher preferences.
    for constraint in ctx.scenario.dispatcher_constraints:
        if constraint.kind is not ConstraintKind.PREFER_AIRCRAFT_ON_INCIDENT:
            continue
        key = (constraint.aircraft_id, constraint.incident_id)
        if key in built.x:
            terms.append(constraint.penalty * built.x[key])

    supervision = built.supervision_vars
    if supervision is not None:
        for var in supervision.unmet_recommended.values():  # type: ignore[attr-defined]
            terms.append(-w_unmet_sup * var)
        for var in supervision.relaxed_violations.values():  # type: ignore[attr-defined]
            terms.append(-w_relaxed * var)

    if terms:
        model.Maximize(sum(terms))


def solve(ctx: SolveContext, *, plan_label: str = "optimized") -> AssignmentPlan:
    """Solve the allocation model and return a plan, or an explained infeasibility."""
    built = build_model(ctx)
    params = ctx.params

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = params.solver_max_time_seconds
    solver.parameters.num_workers = params.solver_num_workers
    solver.parameters.random_seed = params.solver_random_seed
    solver.parameters.log_search_progress = False

    status = solver.Solve(built.model)
    solver_status = STATUS_MAP.get(status, SolverStatus.UNKNOWN)

    if solver_status in {SolverStatus.INFEASIBLE, SolverStatus.MODEL_INVALID, SolverStatus.UNKNOWN}:
        explanation, culprits = explain_infeasibility(ctx, built, solver, solver_status)
        return AssignmentPlan(
            plan_label=plan_label,
            scenario_id=ctx.scenario.scenario_id,
            decision_time=ctx.scenario.decision_time,
            solver_status=solver_status,
            infeasibility_explanation=explanation,
            infeasible_constraint_ids=culprits,
        )

    return _extract_plan(ctx, built, solver, solver_status, plan_label)


def _extract_plan(
    ctx: SolveContext,
    built: BuiltModel,
    solver: cp_model.CpSolver,
    solver_status: SolverStatus,
    plan_label: str,
) -> AssignmentPlan:
    assignments: list[Assignment] = []
    for (aircraft_id, incident_id), var in sorted(built.x.items()):
        if not solver.Value(var):
            continue
        capacity = ctx.capacity(aircraft_id, incident_id)
        assert capacity is not None and capacity.first_arrival_at is not None
        state = ctx.state(aircraft_id)
        assignments.append(
            Assignment(
                aircraft_id=aircraft_id,
                incident_id=incident_id,
                distance_nm=capacity.distance_nm,
                estimated_departure_at=capacity.departure_at or state.available_at,
                estimated_arrival_at=capacity.first_arrival_at,
                sorties_in_window=capacity.sorties,
                deliverable_gallons=capacity.deliverable_gallons,
                refill_site_id=capacity.refill_site_id,
                cycle_time_minutes=capacity.cycle_time_minutes,
                is_divert=bool(
                    state.current_assignment and state.current_assignment != incident_id
                ),
            )
        )

    supervision_assignments: list[SupervisionAssignment] = []
    for (resource_id, incident_id), var in sorted(built.sup.items()):
        if not solver.Value(var):
            continue
        reach = ctx.supervision_reach[(resource_id, incident_id)]
        supervision_assignments.append(
            SupervisionAssignment(
                supervision_resource_id=resource_id,
                incident_id=incident_id,
                distance_nm=reach.distance_nm,
                estimated_arrival_at=reach.arrival_at or ctx.scenario.decision_time,
            )
        )

    evaluations, action_items = _evaluate_rules(
        ctx, built, solver, assignments, supervision_assignments
    )
    unmet = _unmet_demand(ctx, assignments)

    held_aircraft, held_items = _held(ctx, built, solver)
    # A No Divert commitment the model cannot act on. Deterministic rather than read from a
    # solver value, because the pair has no variable -- which is exactly why it used to be
    # reported nowhere at all.
    stranded, stranded_items = commitments_without_capacity(ctx)
    held_aircraft = list(held_aircraft) + stranded
    held_items = list(held_items) + stranded_items
    action_items = (
        list(action_items)
        + held_items
        + unreported_wind_action_items(ctx, {a.incident_id for a in assignments})
    )

    relaxed = built.supervision_vars.relaxed_violations if built.supervision_vars else {}  # type: ignore[attr-defined]
    was_relaxed = any(solver.Value(v) for v in relaxed.values())

    return AssignmentPlan(
        plan_label=plan_label,
        scenario_id=ctx.scenario.scenario_id,
        decision_time=ctx.scenario.decision_time,
        solver_status=solver_status,
        compliance=plan_compliance(ctx, relaxation_fired=was_relaxed),
        assignments=tuple(assignments),
        supervision_assignments=tuple(supervision_assignments),
        unmet_demand=tuple(unmet),
        action_items=tuple(action_items),
        held_aircraft=tuple(held_aircraft),
        rule_evaluations=tuple(evaluations),
        objective_value=int(solver.ObjectiveValue()) if built.model.HasObjective() else None,
    )


def _evaluate_rules(
    ctx: SolveContext,
    built: BuiltModel,
    solver: cp_model.CpSolver,
    assignments: list[Assignment],
    supervision_assignments: list[SupervisionAssignment],
) -> tuple[list[RuleEvaluation], list[ActionItem]]:
    """Report every rule's state, and turn ORDER_REQUIRED rules into action items.

    Deliberately the SOLVER's own rule reporting. The validator re-derives all of this
    independently in tankerline.validation -- if this function were shared, the validator
    would be confirming the solver's reasoning rather than checking it.
    """
    from tankerline.solver.rule_report import evaluate_rules_against_plan

    return evaluate_rules_against_plan(ctx, assignments, supervision_assignments)


def _held(
    ctx: SolveContext, built: BuiltModel, solver: cp_model.CpSolver
) -> tuple[list[HeldAircraft], list[ActionItem]]:
    """Which protected aircraft are committed but not flying, and why.

    The REASON is carried by an ActionItem rather than by a new coverage field. The fire's
    shortfall already appears in `unmet_demand` because a held aircraft delivers nothing;
    what `unmet_demand` cannot say is that the gap is a supervision order away from closing,
    and that is exactly what an action item is for -- something the dispatcher must order,
    which never blocks the plan.
    """
    held: list[HeldAircraft] = []
    items: list[ActionItem] = []

    for (aircraft_id, incident_id), var in sorted(built.held.items()):
        if not solver.Value(var):
            continue
        incident = next(i for i in ctx.scenario.incidents if i.incident_id == incident_id)
        blocking = [
            rule
            for rule in ctx.ruleset.applicable_to(
                night_ops_authorized=incident.night_ops_authorized
            )
            if rule.is_hard
        ]
        rule_ids = tuple(rule.rule_id for rule in blocking)
        reason = (
            f"{aircraft_id} is under an IC No Divert on {incident_id} and stays there, but "
            f"the supervision its presence would require cannot be provided, so it is held "
            f"rather than flying an unsupervised mission"
        )
        held.append(
            HeldAircraft(
                aircraft_id=aircraft_id,
                incident_id=incident_id,
                reason=reason,
                unmet_rule_ids=rule_ids,
            )
        )
        citation = blocking[0].citation if blocking else None
        if citation is not None:
            items.append(
                ActionItem(
                    incident_id=incident_id,
                    rule_id="HELD_AWAITING_SUPERVISION",
                    text=(
                        f"Order aerial supervision for {incident_id} so {aircraft_id} can "
                        f"engage. It is committed there under an IC No Divert and is "
                        f"currently held, delivering nothing."
                    ),
                    severity=Severity.ORDER_REQUIRED,
                    citation=citation,
                )
            )
    return held, items


def _unmet_demand(ctx: SolveContext, assignments: list[Assignment]) -> list[UnmetDemand]:
    unmet: list[UnmetDemand] = []
    for incident in ctx.scenario.incidents:
        cap = ctx.demand_caps[incident.incident_id]
        for_incident = [a for a in assignments if a.incident_id == incident.incident_id]

        if cap.unit is DemandCapUnit.GALLONS:
            filled = sum(a.deliverable_gallons for a in for_incident)
        else:
            filled = float(len(for_incident))

        filled_by_category: dict = {}
        for assignment in for_incident:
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
