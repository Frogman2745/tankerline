"""Infeasible scenarios must explain themselves, never degrade into a plan.

This is the second half of the Phase 0 correctness claim. Zero violations is easy to
achieve by returning nothing; the system also has to refuse clearly. A dispatcher handed a
plan has no way to see that a constraint was quietly dropped to produce it, so when the
constraints cannot hold together Tankerline says which ones.
"""

from __future__ import annotations

import pytest

from tankerline.domain.constraint import ConstraintKind, ConstraintStrength, DispatcherConstraint
from tankerline.domain.enums import SolverStatus
from tankerline.generator.synthetic import generate_scenario
from tankerline.run import run_allocation
from tankerline.solver.context import build_context
from tankerline.solver.model import solve


def _with_constraints(scenario, *constraints):
    return scenario.model_copy(update={"dispatcher_constraints": tuple(constraints)})


@pytest.fixture
def scenario():
    return generate_scenario(7)


def test_contradictory_pins_are_infeasible_and_name_both(scenario, params, ruleset) -> None:
    """One aircraft pinned to two incidents cannot be satisfied."""
    aircraft_id = scenario.aircraft[0].aircraft_id
    first, second = scenario.incidents[0].incident_id, scenario.incidents[1].incident_id

    contradictory = _with_constraints(
        scenario,
        DispatcherConstraint(
            constraint_id="PIN-A",
            kind=ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT,
            strength=ConstraintStrength.HARD,
            aircraft_id=aircraft_id,
            incident_id=first,
        ),
        DispatcherConstraint(
            constraint_id="PIN-B",
            kind=ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT,
            strength=ConstraintStrength.HARD,
            aircraft_id=aircraft_id,
            incident_id=second,
        ),
    )

    plan = solve(build_context(contradictory, params, ruleset))

    assert plan.solver_status is SolverStatus.INFEASIBLE
    assert not plan.assignments, "an infeasible scenario must not return a degraded plan"
    assert plan.infeasibility_explanation
    assert set(plan.infeasible_constraint_ids) == {"PIN-A", "PIN-B"}
    assert aircraft_id in plan.infeasibility_explanation


def test_hold_and_pin_contradict(scenario, params, ruleset) -> None:
    """Holding an aircraft and pinning it to an incident cannot both hold."""
    aircraft_id = scenario.aircraft[0].aircraft_id
    incident_id = scenario.incidents[0].incident_id

    contradictory = _with_constraints(
        scenario,
        DispatcherConstraint(
            constraint_id="HOLD",
            kind=ConstraintKind.HOLD_AIRCRAFT,
            strength=ConstraintStrength.HARD,
            aircraft_id=aircraft_id,
        ),
        DispatcherConstraint(
            constraint_id="PIN",
            kind=ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT,
            strength=ConstraintStrength.HARD,
            aircraft_id=aircraft_id,
            incident_id=incident_id,
        ),
    )

    plan = solve(build_context(contradictory, params, ruleset))

    assert plan.solver_status is SolverStatus.INFEASIBLE
    assert not plan.assignments
    assert set(plan.infeasible_constraint_ids) == {"HOLD", "PIN"}


def test_impossible_minimum_is_infeasible(scenario, params, ruleset) -> None:
    """Demanding more aircraft than exist cannot be satisfied."""
    incident_id = scenario.incidents[0].incident_id

    impossible = _with_constraints(
        scenario,
        DispatcherConstraint(
            constraint_id="MIN-ALL",
            kind=ConstraintKind.MINIMUM_AIRCRAFT_ON_INCIDENT,
            strength=ConstraintStrength.HARD,
            incident_id=incident_id,
            count=len(scenario.aircraft) + 50,
        ),
    )

    plan = solve(build_context(impossible, params, ruleset))

    assert plan.solver_status is SolverStatus.INFEASIBLE
    assert not plan.assignments
    assert "MIN-ALL" in plan.infeasible_constraint_ids
    assert "must receive at least" in plan.infeasibility_explanation


def test_explanation_tells_the_reader_what_to_do(scenario, params, ruleset) -> None:
    """An explanation that names no remedy is only a more verbose failure."""
    aircraft_id = scenario.aircraft[0].aircraft_id
    first, second = scenario.incidents[0].incident_id, scenario.incidents[1].incident_id

    plan = solve(
        build_context(
            _with_constraints(
                scenario,
                DispatcherConstraint(
                    constraint_id="PIN-A",
                    kind=ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT,
                    strength=ConstraintStrength.HARD,
                    aircraft_id=aircraft_id,
                    incident_id=first,
                ),
                DispatcherConstraint(
                    constraint_id="PIN-B",
                    kind=ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT,
                    strength=ConstraintStrength.HARD,
                    aircraft_id=aircraft_id,
                    incident_id=second,
                ),
            ),
            params,
            ruleset,
        )
    )

    explanation = plan.infeasibility_explanation or ""
    assert "cannot hold together" in explanation
    assert "Relax or remove" in explanation
    assert "will not drop a constraint on its own" in explanation


def test_infeasible_result_validates_without_spurious_violations(
    scenario, params, ruleset, catalog
) -> None:
    """An infeasible run carries no assignments, so it has nothing to violate."""
    aircraft_id = scenario.aircraft[0].aircraft_id
    first, second = scenario.incidents[0].incident_id, scenario.incidents[1].incident_id

    result = run_allocation(
        _with_constraints(
            scenario,
            DispatcherConstraint(
                constraint_id="PIN-A",
                kind=ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT,
                strength=ConstraintStrength.HARD,
                aircraft_id=aircraft_id,
                incident_id=first,
            ),
            DispatcherConstraint(
                constraint_id="PIN-B",
                kind=ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT,
                strength=ConstraintStrength.HARD,
                aircraft_id=aircraft_id,
                incident_id=second,
            ),
        ),
        params,
        ruleset,
        catalog,
    )

    assert result.optimized_plan.solver_status is SolverStatus.INFEASIBLE
    assert result.optimized_validation.is_clean
