"""One test per defect this repository has actually shipped and fixed.

These exist because the README describes each of these bugs, and a description is not a
guard. A reader who sees "the permissive material fallback was removed" is entitled to a
test that fails if somebody puts it back. Every test here names the defect it pins, what
the broken behaviour was, and what it cost.

They are deliberately targeted rather than emergent. `test_zero_violations.py` would also
catch most of these, but it would catch them as "seed 47 has a violation", which is a
sentence nobody can act on. These fail with the name of the thing that broke.
"""

from __future__ import annotations

import pytest

from tankerline.domain.enums import (
    Material,
    MissionCapability,
    RequirementStatus,
    Severity,
    SolverStatus,
    ViolationCode,
)
from tankerline.domain.plan import AssignmentPlan
from tankerline.generator.synthetic import generate_scenario
from tankerline.routing import primary_material
from tankerline.run import run_allocation
from tankerline.validation.validate import validate_plan

#: Seeds swept by the invariant tests. Wide enough to contain the conditions, narrow
#: enough that these stay fast next to the 120-scenario sweep.
SWEEP = range(40)


# ------------------------------------------------------------------ the material fallback
#
# DEFECT: routing fell back to "whatever this aircraft can carry" when the incident asked
# for a drop the aircraft could not make. It read as defensive coding. It meant a
# water-only helicopter could be routed to a retardant-only request, delivering nothing
# the incident had asked for. The same class of bug existed separately in the baseline.


@pytest.fixture(scope="module")
def mismatch_scenario():
    """Seed 3 contains both halves of the pair: water-only rotors, retardant-only fires."""
    return generate_scenario(3)


def test_routing_refuses_rather_than_substituting_a_material(mismatch_scenario) -> None:
    """`primary_material` must return None, not the nearest thing the aircraft carries."""
    helicopter = next(
        a for a in mismatch_scenario.aircraft if a.supported_materials == (Material.WATER,)
    )
    retardant_only = next(
        i
        for i in mismatch_scenario.incidents
        if i.requested_missions == (MissionCapability.RETARDANT_DROP,)
    )

    assert primary_material(helicopter, retardant_only) is None, (
        "the permissive material fallback is back: routing substituted a material the "
        "incident did not ask for rather than refusing the pair"
    )


def test_the_validator_catches_a_material_mismatch_in_a_finished_plan(params, ruleset) -> None:
    """The plan-level half. Routing refusing is not the same as the checker noticing.

    The pair is chosen so the material mismatch is the ONLY thing wrong with the plan. The
    first version of this test asserted merely that the report was not clean, and passed
    because the helicopter it picked was 179 nm from the fire -- an UNREACHABLE violation
    that would have been reported whatever the aircraft carried. A test that cannot fail
    for the reason it names is not a test.
    """
    # Search for a qualifying pair rather than hardcoding one. An earlier version pinned
    # seed 0 / SYN-AC-001, and adding wind to the generator shifted every RNG draw so that
    # aircraft is no longer water-only. Pinning bought determinism and cost robustness;
    # searching, then asserting the SPECIFIC code, keeps both.
    pair = _find_reachable_material_mismatch(params, ruleset)
    assert pair is not None, (
        "no reachable water-only/retardant-only pair exists in the first 30 seeds; "
        "this test can no longer exercise the defect it names"
    )
    tampered, report, seed = pair

    codes = {v.code for v in report.violations}
    assert ViolationCode.CAPABILITY_MISMATCH in codes, (
        f"seed {seed}: the validator accepted {tampered.aircraft_id} on "
        f"{tampered.incident_id}, which cannot deliver what that incident asked for. "
        f"Reported: {sorted(c.value for c in codes)}"
    )
    assert ViolationCode.UNREACHABLE not in codes, (
        "this pair is supposed to be reachable; the test would pass for the wrong reason"
    )


def _find_reachable_material_mismatch(params, ruleset):
    """First (tampered plan, report, seed) whose only defect is the material.

    Reachability matters: a pair 179 nm apart reports UNREACHABLE whatever it carries, and
    a test that passes on that is testing the distance check.
    """
    for seed in range(30):
        scenario = generate_scenario(seed)
        retardant_only = [
            i
            for i in scenario.incidents
            if i.requested_missions == (MissionCapability.RETARDANT_DROP,)
        ]
        if not retardant_only:
            continue
        clean = run_allocation(scenario, params, ruleset)
        water_only = [
            a
            for a in clean.optimized_plan.assignments
            if scenario.aircraft_by_id(a.aircraft_id).supported_materials == (Material.WATER,)
        ]
        for template in water_only:
            for incident in retardant_only:
                tampered = template.model_copy(update={"incident_id": incident.incident_id})
                report = validate_plan(
                    AssignmentPlan(
                        plan_label="tampered",
                        scenario_id=scenario.scenario_id,
                        decision_time=scenario.decision_time,
                        solver_status=SolverStatus.FEASIBLE,
                        assignments=(tampered,),
                    ),
                    scenario,
                    params,
                    ruleset,
                )
                codes = {v.code for v in report.violations}
                if ViolationCode.CAPABILITY_MISMATCH in codes and (
                    ViolationCode.UNREACHABLE not in codes
                ):
                    return tampered, report, seed
    return None


def _can_deliver_something_requested(aircraft, incident) -> bool:
    """Directly: does this aircraft carry and drop anything this incident asked for?

    Written out rather than delegating to `primary_material`, on purpose. A sweep that
    asks the function under test whether the function under test is right will pass no
    matter what that function does -- the first version of this test did exactly that, and
    a mutation that restored the permissive fallback sailed through it.
    """
    requested_drops = {
        MissionCapability.RETARDANT_DROP,
        MissionCapability.WATER_DROP,
    } & set(incident.requested_missions)
    if not requested_drops:
        return True  # the incident asked for no drop, so there is nothing to mismatch

    materials = {
        MissionCapability.RETARDANT_DROP: Material.RETARDANT,
        MissionCapability.WATER_DROP: Material.WATER,
    }
    return any(
        mission in aircraft.mission_capabilities
        and materials[mission] in aircraft.supported_materials
        for mission in requested_drops
    )


def test_no_plan_in_the_sweep_pairs_an_aircraft_with_a_drop_it_cannot_make() -> None:
    """The invariant, across both engines, over the whole sweep.

    Every assignment either delivers something the incident asked for, or the incident
    asked for no drop at all.
    """
    offenders: list[str] = []

    for seed in SWEEP:
        scenario = generate_scenario(seed)
        result = run_allocation(scenario)
        for label, plan in (
            ("optimized", result.optimized_plan),
            ("baseline", result.baseline_plan),
        ):
            for assignment in plan.assignments:
                aircraft = scenario.aircraft_by_id(assignment.aircraft_id)
                incident = scenario.incident(assignment.incident_id)
                if not _can_deliver_something_requested(aircraft, incident):
                    offenders.append(
                        f"seed {seed} {label}: {assignment.aircraft_id} "
                        f"({[m.value for m in aircraft.supported_materials]}) on "
                        f"{assignment.incident_id} "
                        f"(wants {[m.value for m in incident.requested_missions]})"
                    )

    assert not offenders, "assignments deliver nothing the incident asked for:\n" + "\n".join(
        offenders[:10]
    )


# ------------------------------------------------------------------ baseline supervision
#
# DEFECT: the baseline's No Divert pass placed protected aircraft without evaluating
# supervision. 17 of 120 scenarios produced baseline plans the validator called
# non-compliant, and worse, the two engines disagreed about whether a scenario was
# feasible at all -- which makes the baseline-vs-optimized comparison meaningless, because
# the two plans were not answering the same question.


def _overhead_rules_fired(plan, incident_id: str):
    return [
        evaluation
        for evaluation in plan.rule_evaluations
        if evaluation.incident_id == incident_id
        and evaluation.severity is Severity.OVERHEAD_REQUIRED
        and evaluation.status is not RequirementStatus.NOT_TRIGGERED
    ]


def test_the_no_divert_pass_supervises_what_it_places() -> None:
    """A protected aircraft triggers supervision like any other.

    It cannot be dropped to dodge the requirement, so the baseline must find its
    supervisor rather than placing it and moving on. ORDER_REQUIRED rules are excluded on
    purpose: those produce an action item, not a placed supervisor, and asserting a
    supervisor for one would be testing the wrong severity mapping.
    """
    checked = 0
    unsatisfied: list[str] = []

    for seed in SWEEP:
        scenario = generate_scenario(seed)
        protected = {
            incident.incident_id: incident.no_divert_aircraft_ids
            for incident in scenario.incidents
            if incident.no_divert_aircraft_ids
        }
        if not protected:
            continue

        baseline = run_allocation(scenario).baseline_plan
        if baseline.solver_status is SolverStatus.INFEASIBLE:
            continue

        for incident_id, aircraft_ids in protected.items():
            placed = [
                a for a in baseline.assignments_for(incident_id) if a.aircraft_id in aircraft_ids
            ]
            if not placed:
                continue
            for evaluation in _overhead_rules_fired(baseline, incident_id):
                checked += 1
                if evaluation.status is not RequirementStatus.SATISFIED:
                    unsatisfied.append(
                        f"seed {seed}: {evaluation.rule_id} on {incident_id} is "
                        f"{evaluation.status.value} although a No Divert aircraft is there"
                    )

    assert checked, "no seed in the sweep exercises supervision on a No Divert assignment"
    assert not unsatisfied, "the No Divert pass placed aircraft without supervision:\n" + "\n".join(
        unsatisfied[:10]
    )


def test_the_baseline_is_never_less_compliant_than_the_optimized_plan() -> None:
    """The comparison is only fair if both plans obey the same rules.

    A baseline that skips a check looks better than it is on coverage and worse on
    nothing, which quietly flatters every deviation the optimized plan reports.
    """
    unfair: list[str] = []

    for seed in SWEEP:
        result = run_allocation(generate_scenario(seed))
        baseline_codes = {v.code for v in result.baseline_validation.violations}
        optimized_codes = {v.code for v in result.optimized_validation.violations}
        if baseline_codes:
            unfair.append(
                f"seed {seed}: baseline violates {sorted(c.value for c in baseline_codes)}"
            )
        if optimized_codes:
            unfair.append(
                f"seed {seed}: optimized violates {sorted(c.value for c in optimized_codes)}"
            )

    assert not unfair, "\n".join(unfair[:10])


def test_both_engines_agree_on_whether_a_scenario_is_answerable() -> None:
    """The invariant that caught the No Divert supervision bug in the first place."""
    disagreements = [
        seed
        for seed in SWEEP
        for result in [run_allocation(generate_scenario(seed))]
        if (result.baseline_plan.solver_status is SolverStatus.INFEASIBLE)
        != (result.optimized_plan.solver_status is SolverStatus.INFEASIBLE)
    ]
    assert not disagreements, (
        f"baseline and solver disagree on feasibility for seeds {disagreements}"
    )


def test_violation_codes_used_here_still_exist() -> None:
    """Guards the guards: a renamed code would make the assertions above vacuous."""
    for code in (
        ViolationCode.CAPABILITY_MISMATCH,
        ViolationCode.SUPERVISION_OVERHEAD_MISSING,
        ViolationCode.NO_DIVERT_VIOLATED,
        ViolationCode.SITE_MATERIAL_UNAVAILABLE,
    ):
        assert code in set(ViolationCode)
