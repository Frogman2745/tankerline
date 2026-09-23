"""Proving the validator is not blind.

"Zero violations across 120 scenarios" is only meaningful if the validator would have
reported a violation had one existed. A checker that returns an empty list unconditionally
passes that headline test perfectly.

So each test here hands ``validate_plan`` a deliberately illegal plan and asserts the
specific violation comes back. These are the tests that give the zero-violations result
its content.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from tankerline.domain.constraint import ConstraintKind, ConstraintStrength, DispatcherConstraint
from tankerline.domain.enums import SolverStatus, ViolationCode
from tankerline.domain.plan import Assignment, AssignmentPlan
from tankerline.generator.synthetic import generate_scenario
from tankerline.run import run_allocation
from tankerline.validation.validate import validate_plan


@pytest.fixture(scope="module")
def scenario():
    return generate_scenario(3)


@pytest.fixture(scope="module")
def good_result(scenario, params, ruleset, catalog):
    return run_allocation(scenario, params, ruleset, catalog)


def _plan_with(scenario, assignments, **overrides) -> AssignmentPlan:
    base = {
        "plan_label": "tampered",
        "scenario_id": scenario.scenario_id,
        "decision_time": scenario.decision_time,
        "solver_status": SolverStatus.FEASIBLE,
        "assignments": tuple(assignments),
    }
    base.update(overrides)
    return AssignmentPlan(**base)


def test_the_baseline_for_these_tests_is_actually_clean(good_result) -> None:
    """If the untampered plan already had violations, the tests below prove nothing."""
    assert good_result.optimized_validation.is_clean
    assert good_result.optimized_plan.assignments


def test_double_assignment_is_caught(scenario, good_result, params, ruleset) -> None:
    original = good_result.optimized_plan.assignments[0]
    other_incident = next(
        i.incident_id for i in scenario.incidents if i.incident_id != original.incident_id
    )
    duplicate = original.model_copy(update={"incident_id": other_incident})

    report = validate_plan(
        _plan_with(scenario, [original, duplicate]), scenario, params, ruleset
    )
    assert report.by_code(ViolationCode.AIRCRAFT_DOUBLE_ASSIGNED)


def test_an_inflated_capacity_claim_is_caught(scenario, good_result, params, ruleset) -> None:
    """The cross-check that catches the solver and the validator disagreeing."""
    original = good_result.optimized_plan.assignments[0]
    inflated = original.model_copy(
        update={
            "deliverable_gallons": original.deliverable_gallons + 5000,
            "sorties_in_window": original.sorties_in_window + 3,
        }
    )

    report = validate_plan(_plan_with(scenario, [inflated]), scenario, params, ruleset)
    violations = report.by_code(ViolationCode.CAPACITY_CLAIM_MISMATCH)
    assert violations
    assert "independent recomputation" in violations[0].detail


def test_an_unknown_aircraft_is_caught(scenario, good_result, params, ruleset) -> None:
    original = good_result.optimized_plan.assignments[0]
    ghost = original.model_copy(update={"aircraft_id": "NOT-AN-AIRCRAFT"})

    report = validate_plan(_plan_with(scenario, [ghost]), scenario, params, ruleset)
    assert report.by_code(ViolationCode.UNASSIGNED_AIRCRAFT_IN_PLAN)


def test_a_supervision_resource_flown_as_a_delivery_aircraft_is_caught(
    scenario, good_result, params, ruleset
) -> None:
    """A Lead or ATGS is not a tanker."""
    from tankerline.domain.enums import AircraftCategory, AircraftStatus
    from tankerline.domain.aircraft import Aircraft

    lead = Aircraft(
        aircraft_id="LEAD-1",
        callsign="LEAD1",
        owning_agency="TEST",
        aircraft_model="Test Lead",
        aircraft_category=AircraftCategory.LEAD_PLANE,
        home_base_id=scenario.sites[0].site_id,
        current_status=AircraftStatus.AVAILABLE_AT_BASE,
        status_as_of=scenario.decision_time,
        remaining_duty_minutes=300,
    )
    with_lead = scenario.model_copy(update={"aircraft": scenario.aircraft + (lead,)})
    original = good_result.optimized_plan.assignments[0]
    bad = original.model_copy(update={"aircraft_id": "LEAD-1"})

    report = validate_plan(_plan_with(with_lead, [bad]), with_lead, params, ruleset)
    assert report.by_code(ViolationCode.SUPERVISION_ONLY_AIRCRAFT_ASSIGNED)


def test_a_violated_hard_dispatcher_constraint_is_caught(
    scenario, good_result, params, ruleset
) -> None:
    assigned = good_result.optimized_plan.assignments[0]
    excluded = scenario.model_copy(
        update={
            "dispatcher_constraints": (
                DispatcherConstraint(
                    constraint_id="EXCLUDE",
                    kind=ConstraintKind.EXCLUDE_AIRCRAFT_FROM_INCIDENT,
                    strength=ConstraintStrength.HARD,
                    aircraft_id=assigned.aircraft_id,
                    incident_id=assigned.incident_id,
                ),
            )
        }
    )

    report = validate_plan(
        _plan_with(excluded, good_result.optimized_plan.assignments), excluded, params, ruleset
    )
    assert report.by_code(ViolationCode.DISPATCHER_HARD_CONSTRAINT_VIOLATED)


def test_a_held_aircraft_that_flies_anyway_is_caught(
    scenario, good_result, params, ruleset
) -> None:
    assigned = good_result.optimized_plan.assignments[0]
    held = scenario.model_copy(
        update={
            "dispatcher_constraints": (
                DispatcherConstraint(
                    constraint_id="HOLD",
                    kind=ConstraintKind.HOLD_AIRCRAFT,
                    strength=ConstraintStrength.HARD,
                    aircraft_id=assigned.aircraft_id,
                ),
            )
        }
    )
    report = validate_plan(
        _plan_with(held, good_result.optimized_plan.assignments), held, params, ruleset
    )
    assert report.by_code(ViolationCode.DISPATCHER_HARD_CONSTRAINT_VIOLATED)


def test_an_out_of_range_assignment_is_caught(scenario, good_result, params, ruleset) -> None:
    """Move an incident far enough away that nothing can reach it."""
    original = good_result.optimized_plan.assignments[0]
    incident = scenario.incident(original.incident_id)
    moved = incident.model_copy(update={"latitude": 21.3, "longitude": -157.8})
    relocated = scenario.model_copy(
        update={
            "incidents": tuple(
                moved if i.incident_id == incident.incident_id else i for i in scenario.incidents
            )
        }
    )

    report = validate_plan(_plan_with(relocated, [original]), relocated, params, ruleset)
    assert report.by_code(ViolationCode.UNREACHABLE)


def test_an_assignment_past_the_daylight_cutoff_is_caught(
    scenario, good_result, params, ruleset
) -> None:
    """Pull the official cutoff back so the planned drops fall after it."""
    original = good_result.optimized_plan.assignments[0]
    early = tuple(
        entry.model_copy(
            update={
                "cutoff": scenario.decision_time - timedelta(hours=1),
                "sunset": scenario.decision_time - timedelta(minutes=30),
            }
        )
        for entry in scenario.official_light_times
    )
    dusk = scenario.model_copy(update={"official_light_times": early})

    report = validate_plan(_plan_with(dusk, [original]), dusk, params, ruleset)
    codes = {v.code for v in report.violations}
    assert (
        ViolationCode.RETURN_AFTER_DAYLIGHT_CUTOFF in codes
        or ViolationCode.CAPACITY_CLAIM_MISMATCH in codes
    ), f"expected a daylight or capacity violation, got {codes}"


def test_an_insufficient_duty_assignment_is_caught(
    scenario, good_result, params, ruleset
) -> None:
    original = good_result.optimized_plan.assignments[0]
    exhausted = tuple(
        a.model_copy(update={"remaining_duty_minutes": 5})
        if a.aircraft_id == original.aircraft_id
        else a
        for a in scenario.aircraft
    )
    tired = scenario.model_copy(update={"aircraft": exhausted})

    report = validate_plan(_plan_with(tired, [original]), tired, params, ruleset)
    assert report.by_code(ViolationCode.INSUFFICIENT_DUTY_FOR_FIRST_SORTIE)


def test_unmet_demand_is_never_reported_as_a_violation(
    scenario, params, ruleset, catalog
) -> None:
    """Triage is not a violation.

    An empty plan leaves every incident completely unfilled. That is a terrible plan and a
    legal one, and conflating the two would make the zero-violations target unreachable.
    """
    empty = _plan_with(scenario, [])
    report = validate_plan(empty, scenario, params, ruleset, catalog)
    assert report.is_clean, [str(v) for v in report.violations]
