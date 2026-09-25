"""What the scenario corpus actually exercises.

"Zero hard-constraint violations across 120 scenarios" is a claim about the rules the
corpus *fires*. It says nothing whatsoever about a rule no generated scenario ever
triggers — and when this file was written, three of the ten supervision rules had never
fired once. MAFFS, foreign-government airtankers and low-light multi-engine drops were all
untested by the headline result that appeared to cover them.

So these tests measure coverage rather than correctness. They fail when the corpus stops
exercising something, which is the failure mode a violations-only suite cannot see.
"""

from __future__ import annotations

from collections import Counter

import pytest

from tankerline.domain.enums import (
    AircraftCategory,
    CoverageMode,
    RequirementStatus,
    SolverStatus,
)
from tankerline.generator.synthetic import generate_scenario
from tankerline.run import run_allocation

CORPUS = 120

#: Every rule must fire at least this often. Deliberately low: the point is that the rule
#: is reachable at all, not that it fires at some particular rate.
MINIMUM_FIRINGS = 5


@pytest.fixture(scope="module")
def corpus(params, ruleset, catalog):
    runs = []
    for seed in range(CORPUS):
        scenario = generate_scenario(seed)
        runs.append((seed, scenario, run_allocation(scenario, params, ruleset, catalog)))
    return runs


@pytest.fixture(scope="module")
def firings(corpus) -> Counter:
    counts: Counter = Counter()
    for _, _, result in corpus:
        for evaluation in result.optimized_plan.rule_evaluations:
            if evaluation.status is not RequirementStatus.NOT_TRIGGERED:
                counts[evaluation.rule_id] += 1
    return counts


#: Rules the synthetic corpus cannot currently reach, each with the reason.
#:
#: An EXPLICIT, BOUNDED exception list, not a relaxation. Every entry is a known loss of
#: coverage that somebody decided to accept, and the test below asserts the list does not
#: grow and that nothing on it has quietly started working again.
KNOWN_UNREACHABLE: dict[str, str] = {
    "CA_LOW_LIGHT_MULTI_ENGINE": (
        "Regression from the return-leg correction, 2026-09-24. The rule needs a "
        "multi-engine retardant drop within 30 minutes of sunrise or sunset. The SUNSET "
        "half closed when wheels-down became the binding limit: a last drop must now fall "
        "a full leg home before the official cutoff, and the cutoff is at or before "
        "sunset. The SUNRISE half was never reachable -- first drops land 45-75 minutes "
        "after sunrise even from a base 12 nm away, and moving the base, adding early "
        "decision hours, setting available_at to the decision time, and hard-pinning the "
        "aircraft to the fire all failed to put a drop inside the band. The cause of that "
        "45-minute floor is NOT YET UNDERSTOOD and needs diagnosis, plus an SME view on "
        "whether multi-engine airtankers fly dawn initial attack in a way this model "
        "should represent at all."
    ),
}


def test_every_supervision_rule_fires(firings, ruleset) -> None:
    """The test that would have caught the original gap."""
    never = [rule.rule_id for rule in ruleset.rules if firings[rule.rule_id] == 0]
    unexpected = [rule_id for rule_id in never if rule_id not in KNOWN_UNREACHABLE]

    assert not unexpected, (
        f"these rules never fire in {CORPUS} scenarios, so the zero-violations result "
        f"says nothing about them: {unexpected}"
    )


def test_the_unreachable_list_does_not_grow(firings) -> None:
    """The guard on the exception list.

    An exception list nobody checks becomes a place to put failures. This asserts every
    entry is still genuinely unreachable -- a rule that starts firing again must come OFF
    the list rather than sit there hiding restored coverage -- and that the list stays at
    one entry, because one documented regression is a known gap and two is a pattern.
    """
    still_firing = {
        rule_id: firings[rule_id] for rule_id in KNOWN_UNREACHABLE if firings[rule_id] > 0
    }
    assert not still_firing, (
        f"{sorted(still_firing)} now fire and must come off KNOWN_UNREACHABLE: "
        f"{still_firing}. The coverage they lost has been restored."
    )
    assert len(KNOWN_UNREACHABLE) <= 1, (
        f"{len(KNOWN_UNREACHABLE)} rules are unreachable. One is a documented regression; "
        "two is a pattern, and the corpus needs work rather than another entry."
    )


@pytest.mark.parametrize(
    "rule_id",
    [
        "CA_GENERAL_THREE_PLUS",
        "CA_NOT_IA_RATED",
        "CA_MAFFS",
        "CA_VLAT",
        "CA_REQUESTED",
        "CA_FOREIGN_GOVERNMENT",
        "CA_LEVEL_2_SEAT",
        "CA_CONGESTED_WUI_RETARDANT",
        "CA_WEATHER_COMPLEXITY",
    ],
)
def test_rule_fires_often_enough_to_mean_something(rule_id, firings) -> None:
    assert firings[rule_id] >= MINIMUM_FIRINGS, (
        f"{rule_id} fired {firings[rule_id]} times in {CORPUS} scenarios"
    )


def test_the_corpus_contains_the_conditions_rules_need(corpus) -> None:
    """Guards the scenario ingredients, not just the outcomes.

    A rule can stop firing because the generator quietly stopped producing its trigger,
    which looks identical to a rule that was never reachable.
    """
    found = {
        "maffs_aircraft": 0,
        "foreign_government_aircraft": 0,
        "level_2_seats": 0,
        "night_incidents": 0,
        "no_divert_incidents": 0,
        "committed_aircraft": 0,
        "shared_coverage_supervisors": 0,
        "late_day_decisions": 0,
    }

    for _, scenario, _ in corpus:
        for aircraft in scenario.aircraft:
            if aircraft.aircraft_category is AircraftCategory.MAFFS:
                found["maffs_aircraft"] += 1
            if aircraft.foreign_government:
                found["foreign_government_aircraft"] += 1
            if aircraft.seat_level and aircraft.seat_level.value == "LEVEL_2":
                found["level_2_seats"] += 1
            if aircraft.assigned_incident_id:
                found["committed_aircraft"] += 1
        for incident in scenario.incidents:
            if incident.night_ops_authorized:
                found["night_incidents"] += 1
            if incident.no_divert_aircraft_ids:
                found["no_divert_incidents"] += 1
        for resource in scenario.supervision_resources:
            if resource.coverage_mode is not CoverageMode.SINGLE_INCIDENT:
                found["shared_coverage_supervisors"] += 1
        if scenario.decision_time.hour >= 16:
            found["late_day_decisions"] += 1

    missing = sorted(name for name, count in found.items() if count == 0)
    assert not missing, f"the corpus no longer produces: {missing}"


def test_late_day_decisions_exist_so_low_light_can_fire(corpus) -> None:
    """A corpus decided only at midday can never place a drop in the sunset band.

    This is why decision_hour varies. Without it CA_LOW_LIGHT_MULTI_ENGINE is unreachable
    no matter what aircraft the generator produces.
    """
    hours = {scenario.decision_time.hour for _, scenario, _ in corpus}
    assert len(hours) > 1, "every scenario shares one decision hour"
    assert max(hours) >= 16, f"no late-day decision times; hours seen: {sorted(hours)}"


def test_diverts_actually_occur(corpus) -> None:
    """The divert penalty is dead weight if nothing is ever diverted."""
    diverts = sum(
        1
        for _, _, result in corpus
        for assignment in result.optimized_plan.assignments
        if assignment.is_divert
    )
    assert diverts > 0, "no plan ever diverted a committed aircraft"


def test_deviation_reasons_are_varied(corpus) -> None:
    """A single reason for every deviation would mean the inference is not working."""
    reasons = Counter(
        deviation.reason for _, _, result in corpus for deviation in result.deviations
    )
    assert len(reasons) >= 3, f"only {len(reasons)} distinct deviation reasons: {reasons}"


# ------------------------------------------------------------------ engine agreement


def test_baseline_and_solver_agree_on_feasibility(corpus) -> None:
    """The invariant that caught the No Divert supervision bug.

    Two independent engines answering "is this scenario answerable at all" must not
    disagree. When they did, the greedy baseline was emitting a plan that breached a
    supervision requirement the solver had correctly proved unsatisfiable.
    """
    disagreements = [
        (
            seed,
            result.baseline_plan.solver_status.value,
            result.optimized_plan.solver_status.value,
        )
        for seed, _, result in corpus
        if (result.baseline_plan.solver_status is SolverStatus.INFEASIBLE)
        != (result.optimized_plan.solver_status is SolverStatus.INFEASIBLE)
    ]
    assert not disagreements, f"baseline and solver disagree on feasibility: {disagreements}"


def test_an_infeasible_baseline_explains_itself(corpus) -> None:
    for seed, _, result in corpus:
        plan = result.baseline_plan
        if plan.solver_status is not SolverStatus.INFEASIBLE:
            continue
        assert not plan.assignments, f"seed {seed}: infeasible baseline still carries assignments"
        assert plan.infeasibility_explanation, f"seed {seed}: no explanation"
        assert "No Divert" in plan.infeasibility_explanation
        assert "CA_CISRM_2026" in plan.infeasibility_explanation


def test_the_corpus_is_mostly_answerable(corpus) -> None:
    """If most scenarios were infeasible, the violations suite would be near-vacuous."""
    infeasible = sum(
        1
        for _, _, result in corpus
        if result.optimized_plan.solver_status is SolverStatus.INFEASIBLE
    )
    assert infeasible < CORPUS // 10, (
        f"{infeasible} of {CORPUS} scenarios have no lawful plan; the corpus is too harsh "
        "to exercise the allocator"
    )
