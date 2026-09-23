"""The headline claim: zero hard-constraint violations across generated scenarios.

Both plans are checked, not just the optimized one. The baseline is a greedy algorithm
that shares no search or objective with CP-SAT, so validating it too is a second,
genuinely different exercise of the checker.

If this suite is ever slow enough to be tempting to trim, trim the scenario count with a
marker -- do not trim the checks.
"""

from __future__ import annotations

import pytest

from tankerline.domain.enums import SolverStatus
from tankerline.generator.synthetic import generate_scenario
from tankerline.run import run_allocation

#: Enough scenarios to exercise the rule combinations the generator can produce.
SCENARIO_COUNT = 120


@pytest.fixture(scope="module")
def results(params, ruleset, catalog):
    """Run every scenario once and share the results across the assertions below."""
    runs = []
    for seed in range(SCENARIO_COUNT):
        scenario = generate_scenario(seed)
        runs.append((seed, scenario, run_allocation(scenario, params, ruleset, catalog)))
    return runs


def test_optimized_plans_have_no_hard_constraint_violations(results) -> None:
    offenders = [
        (seed, [str(v) for v in result.optimized_validation.violations])
        for seed, _, result in results
        if result.optimized_validation.violations
    ]
    assert not offenders, f"optimized plans violated hard constraints: {offenders[:5]}"


def test_baseline_plans_have_no_hard_constraint_violations(results) -> None:
    offenders = [
        (seed, [str(v) for v in result.baseline_validation.violations])
        for seed, _, result in results
        if result.baseline_validation.violations
    ]
    assert not offenders, f"baseline plans violated hard constraints: {offenders[:5]}"


def test_every_scenario_produced_a_plan_or_an_explanation(results) -> None:
    """No scenario is allowed to end in silence."""
    for seed, _, result in results:
        plan = result.optimized_plan
        if plan.solver_status in {SolverStatus.OPTIMAL, SolverStatus.FEASIBLE}:
            continue
        assert plan.infeasibility_explanation, (
            f"seed {seed} returned {plan.solver_status.value} with no explanation"
        )


def test_validator_actually_ran_its_checks(results) -> None:
    """Guard against a vacuous pass from a validator that checked nothing."""
    for seed, _, result in results:
        assert result.optimized_validation.checks_run, f"seed {seed} ran no checks"
        assert len(result.optimized_validation.checks_run) >= 10


def test_scenarios_actually_assign_aircraft(results) -> None:
    """A suite of empty plans would pass every violation check trivially."""
    total = sum(len(result.optimized_plan.assignments) for _, _, result in results)
    assert total > SCENARIO_COUNT, (
        f"only {total} assignments across {SCENARIO_COUNT} scenarios; the zero-violations "
        "result would be vacuous"
    )


def test_deviations_are_reported(results) -> None:
    """The baseline and optimized plans should differ somewhere across the corpus.

    If they never diverged, the optimizer would be adding nothing over standard practice
    and the deviation report -- the tool's core output -- would always be empty.
    """
    total = sum(len(result.deviations) for _, _, result in results)
    assert total > 0, "the optimized plan never diverged from the baseline in any scenario"
