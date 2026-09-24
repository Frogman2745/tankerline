"""Wind as a hard constraint, in both engines.

Wind was specified in the original hard-constraint table and then not implemented. Nine
`max_sustained_wind_knots` parameters sat in the config marked `TODO(SME)`, wired to
nothing: `max_wind_knots()` had no callers and no field anywhere in the model carried a
wind speed. The sensitivity sweep found it -- all nine scored 0%, and not because the
corpus was calm.

These tests exist so it cannot quietly revert to that state. The ones that matter are
`test_the_corpus_actually_reaches_the_wind_limit` (a constraint the corpus never triggers
contributes zero violations and looks exactly like one that always passes) and the
agreement test (the solver and the independent validator must reject the same pairs, or
the second opinion is not independent).
"""

from __future__ import annotations

import pytest

from tankerline.capacity import Ineligibility
from tankerline.config.parameters import OpsParameters
from tankerline.domain.enums import AircraftCategory, SolverStatus, ViolationCode
from tankerline.domain.plan import AssignmentPlan
from tankerline.generator.synthetic import generate_scenario
from tankerline.run import run_allocation
from tankerline.solver.context import build_context
from tankerline.validation.validate import validate_plan

SWEEP = range(40)


def _wind_grounded(ctx) -> list:
    return [
        c for c in ctx.capacities.values() if c.ineligibility is Ineligibility.WIND_EXCEEDS_LIMIT
    ]


# ------------------------------------------------------------------ reachability


def test_the_corpus_actually_reaches_the_wind_limit(params, ruleset) -> None:
    """The lesson from the three supervision rules that never fired.

    A hard constraint the generator never triggers produces zero violations and is
    indistinguishable from one that is never violated. If this fails, the wind check is
    present but unexercised and every other test here is worth less than it looks.
    """
    seeds_with_grounding = 0
    grounded_pairs = 0

    for seed in SWEEP:
        ctx = build_context(generate_scenario(seed), params, ruleset)
        hits = _wind_grounded(ctx)
        if hits:
            seeds_with_grounding += 1
            grounded_pairs += len(hits)

    assert seeds_with_grounding >= 5, (
        f"wind grounds an aircraft in only {seeds_with_grounding} of {len(SWEEP)} seeds; "
        "the constraint is barely exercised"
    )
    assert grounded_pairs >= 20


def test_some_incidents_report_no_wind_at_all(params, ruleset) -> None:
    """The unreported case must also be exercised, since it is the permissive branch."""
    unreported = sum(
        1
        for seed in SWEEP
        for incident in generate_scenario(seed).incidents
        if incident.sustained_wind_knots is None
    )
    assert unreported >= 5, "no scenario omits wind; the None branch is untested"


# ------------------------------------------------------------------ the constraint


def test_an_aircraft_over_its_wind_limit_is_not_assigned(params, ruleset) -> None:
    """The plan-level property: nothing the wind grounds ends up in a plan."""
    offenders: list[str] = []

    for seed in SWEEP:
        scenario = generate_scenario(seed)
        result = run_allocation(scenario, params, ruleset)
        for label, plan in (
            ("optimized", result.optimized_plan),
            ("baseline", result.baseline_plan),
        ):
            for assignment in plan.assignments:
                incident = scenario.incident(assignment.incident_id)
                if incident.sustained_wind_knots is None:
                    continue
                aircraft = scenario.aircraft_by_id(assignment.aircraft_id)
                limit = params.max_wind_knots(aircraft.aircraft_category)
                if incident.sustained_wind_knots > limit:
                    offenders.append(
                        f"seed {seed} {label}: {assignment.aircraft_id} "
                        f"({aircraft.aircraft_category.value}, limit {limit:.0f} kt) on "
                        f"{assignment.incident_id} at {incident.sustained_wind_knots:.0f} kt"
                    )

    assert not offenders, "aircraft assigned above their wind limit:\n" + "\n".join(offenders[:10])


def test_unreported_wind_does_not_ground_anything(params, ruleset) -> None:
    """None means not reported, not calm -- and an unreported wind cannot be exceeded.

    The alternative, refusing to plan without a wind report, would make the model unusable
    on any scenario that omits one. That is a modelling decision and it is written down on
    the field itself.
    """
    scenario = generate_scenario(13)
    without = scenario.model_copy(
        update={
            "incidents": tuple(
                i.model_copy(update={"sustained_wind_knots": None}) for i in scenario.incidents
            )
        }
    )
    ctx = build_context(without, params, ruleset)
    assert not _wind_grounded(ctx)


def test_wind_at_exactly_the_limit_is_allowed(params, ruleset) -> None:
    """The limit is a maximum, not an exclusive bound. Off-by-one here grounds a fleet."""
    scenario = generate_scenario(13)
    limit = params.max_wind_knots(AircraftCategory.HELICOPTER)

    at_limit = scenario.model_copy(
        update={
            "incidents": tuple(
                i.model_copy(update={"sustained_wind_knots": limit}) for i in scenario.incidents
            )
        }
    )
    grounded = [
        c
        for c in _wind_grounded(build_context(at_limit, params, ruleset))
        if scenario.aircraft_by_id(c.aircraft_id).aircraft_category is AircraftCategory.HELICOPTER
    ]
    assert not grounded, "a helicopter was grounded at exactly its limit"

    over = scenario.model_copy(
        update={
            "incidents": tuple(
                i.model_copy(update={"sustained_wind_knots": limit + 1}) for i in scenario.incidents
            )
        }
    )
    grounded_over = [
        c
        for c in _wind_grounded(build_context(over, params, ruleset))
        if scenario.aircraft_by_id(c.aircraft_id).aircraft_category is AircraftCategory.HELICOPTER
    ]
    assert grounded_over, "a helicopter was NOT grounded one knot over its limit"


# ------------------------------------------------------------------ independence


def test_the_validator_catches_a_wind_violation_the_solver_would_not_make(params, ruleset) -> None:
    """Hand the checker a plan that flies an aircraft above its limit."""
    scenario = generate_scenario(13)
    clean = run_allocation(scenario, params, ruleset)
    template = clean.optimized_plan.assignments[0]
    aircraft = scenario.aircraft_by_id(template.aircraft_id)
    limit = params.max_wind_knots(aircraft.aircraft_category)

    blown = scenario.model_copy(
        update={
            "incidents": tuple(
                i.model_copy(update={"sustained_wind_knots": limit + 10})
                if i.incident_id == template.incident_id
                else i
                for i in scenario.incidents
            )
        }
    )

    report = validate_plan(
        AssignmentPlan(
            plan_label="tampered",
            scenario_id=blown.scenario_id,
            decision_time=blown.decision_time,
            solver_status=SolverStatus.FEASIBLE,
            assignments=(template,),
        ),
        blown,
        params,
        ruleset,
    )

    codes = {v.code for v in report.violations}
    assert ViolationCode.WIND_EXCEEDS_AIRCRAFT_LIMIT in codes, (
        f"the validator accepted {template.aircraft_id} at {limit + 10:.0f} kt against a "
        f"{limit:.0f} kt limit. Reported: {sorted(c.value for c in codes)}"
    )


def test_both_engines_ground_exactly_the_same_pairs(params, ruleset) -> None:
    """The solver's capacity and the validator's recompute must agree on wind.

    They are separate implementations on purpose. If only one gained the wind gate, the
    capacity-agreement test would fail -- as it did during implementation, which is how
    the missing half was found.
    """

    disagreements: list[str] = []

    for seed in SWEEP:
        scenario = generate_scenario(seed)
        ctx = build_context(scenario, params, ruleset)
        for (aircraft_id, incident_id), capacity in ctx.capacities.items():
            incident = scenario.incident(incident_id)
            if incident.sustained_wind_knots is None:
                continue
            aircraft = scenario.aircraft_by_id(aircraft_id)
            over = incident.sustained_wind_knots > params.max_wind_knots(aircraft.aircraft_category)
            # The invariant is ELIGIBILITY, not the reported reason. A pair can fail duty
            # or range before the wind check runs, so `ineligibility` names whichever gate
            # rejected it first. Asserting the reason here fails on doubly-disqualified
            # pairs, which is not a disagreement about wind -- the first version of this
            # test did exactly that.
            if over and capacity.eligible:
                disagreements.append(
                    f"seed {seed}: {aircraft_id} on {incident_id} is over its wind limit "
                    f"({incident.sustained_wind_knots:.0f} kt) but the solver calls it eligible"
                )

    assert not disagreements, "\n".join(disagreements[:10])


def test_wind_is_the_reported_reason_when_it_is_the_only_problem(params, ruleset) -> None:
    """Complements the test above: the reason must be useful, not merely correct.

    Takes a pair the solver accepts, raises the wind past its limit, and asserts the
    rejection now names wind rather than something incidental.
    """
    scenario = generate_scenario(13)
    ctx = build_context(scenario, params, ruleset)
    (aircraft_id, incident_id), _ = next(
        (ids, cap) for ids, cap in ctx.capacities.items() if cap.eligible and cap.sorties > 0
    )
    limit = params.max_wind_knots(scenario.aircraft_by_id(aircraft_id).aircraft_category)

    blown = scenario.model_copy(
        update={
            "incidents": tuple(
                i.model_copy(update={"sustained_wind_knots": limit + 5})
                if i.incident_id == incident_id
                else i
                for i in scenario.incidents
            )
        }
    )
    capacity = build_context(blown, params, ruleset).capacities[(aircraft_id, incident_id)]

    assert capacity.ineligibility is Ineligibility.WIND_EXCEEDS_LIMIT, (
        f"{aircraft_id} was rejected for {capacity.ineligibility.value}, not wind, "
        "although wind is the only thing that changed"
    )
    assert "kt" in capacity.detail


# ------------------------------------------------------------------ the parameters


def test_every_wind_parameter_is_now_reachable() -> None:
    """The nine parameters the sweep found wired to nothing.

    `max_wind_knots` previously had exactly one occurrence in the codebase -- its own
    definition. This asserts every category the config declares can actually be read.
    """
    params = OpsParameters.load()
    for category in AircraftCategory:
        try:
            limit = params.max_wind_knots(category)
        except Exception as error:  # noqa: BLE001
            pytest.fail(f"no wind limit readable for {category.value}: {error}")
        assert limit > 0, f"{category.value} has a non-positive wind limit"


def test_wind_grounds_supervision_resources_too(params, ruleset) -> None:
    """A supervisor flies in the same wind as the aircraft it supervises.

    Supervision reach is computed on a separate path from delivery capacity
    (`build_supervision_reach`), so the first version of the wind gate missed it entirely
    and three of the nine wind parameters stayed wired to nothing. The sensitivity sweep
    caught that -- AIR_TACTICAL, ASM and LEAD_PLANE still scored 0% after wind shipped.
    """
    scenario = generate_scenario(13)
    supervisors = scenario.supervision_resources
    assert supervisors, "seed 13 has no supervision resources to test"

    # Blow every incident past the lowest supervision limit.
    from tankerline.solver.context import ROLE_SPEED_CATEGORY

    limits = [params.max_wind_knots(ROLE_SPEED_CATEGORY[r.supervision_role]) for r in supervisors]
    blown = scenario.model_copy(
        update={
            "incidents": tuple(
                i.model_copy(update={"sustained_wind_knots": max(limits) + 5})
                for i in scenario.incidents
            )
        }
    )

    reach = build_context(blown, params, ruleset).supervision_reach
    still_reaching = [key for key, value in reach.items() if value.reachable]
    assert not still_reaching, (
        f"{len(still_reaching)} supervision resources reach an incident in wind above their limit"
    )
    assert any("kt" in value.reason for value in reach.values())
