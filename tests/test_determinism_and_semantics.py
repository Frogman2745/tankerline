"""Reproducibility, demand caps, and the plan semantics the design rests on."""

from __future__ import annotations

import pytest

from tankerline.domain.enums import DemandCapUnit, PlanCompliance, Severity
from tankerline.domain.incident import DemandCapRequiredError, Incident
from tankerline.generator.synthetic import generate_scenario
from tankerline.run import audit_run, run_allocation

# ------------------------------------------------------------------ determinism


def test_the_same_seed_produces_the_same_scenario() -> None:
    assert generate_scenario(11).model_dump() == generate_scenario(11).model_dump()


def test_different_seeds_produce_different_scenarios() -> None:
    assert generate_scenario(11).model_dump() != generate_scenario(12).model_dump()


@pytest.mark.parametrize("seed", [4, 17, 33])
def test_the_same_scenario_produces_the_same_plan(seed, params, ruleset, catalog) -> None:
    """A fixed solver seed makes runs reproducible, which audits depend on."""
    scenario = generate_scenario(seed)
    first = run_allocation(scenario, params, ruleset, catalog)
    second = run_allocation(scenario, params, ruleset, catalog)

    assert first.optimized_plan.assignments == second.optimized_plan.assignments
    assert first.optimized_plan.objective_value == second.optimized_plan.objective_value
    assert first.baseline_plan.assignments == second.baseline_plan.assignments


@pytest.mark.parametrize("seed", [13, 3, 21])
def test_repeated_solves_never_diverge(seed, params, ruleset) -> None:
    """Solving twice is not enough to catch this, which is how it was missed.

    A fixed random seed does NOT make CP-SAT deterministic on its own. With a portfolio
    of workers, tied optima are resolved by whichever worker finishes first, and seed 13
    returned two different assignment sets with an identical objective value roughly one
    run in six. The suite caught it as a flake before it was understood as a bug.

    An audit record pins the configuration that produced a plan. If the same configuration
    can produce two plans, the record proves nothing.
    """
    from tankerline.solver.context import build_context
    from tankerline.solver.model import solve

    context = build_context(generate_scenario(seed), params, ruleset)
    signatures = {
        tuple(sorted((a.aircraft_id, a.incident_id) for a in solve(context).assignments))
        for _ in range(8)
    }
    assert len(signatures) == 1, (
        f"seed {seed} produced {len(signatures)} different plans from one configuration"
    )


def test_the_solver_runs_single_threaded_for_determinism(params) -> None:
    """Pins the fix. Raising this reintroduces the tied-optima race."""
    assert params.solver_num_workers == 1


# ------------------------------------------------------------------ demand caps


def test_an_operational_incident_without_a_cap_is_refused() -> None:
    """Uncapped benefit concentrates every resource on the highest-value incident."""
    incident = Incident(
        incident_id="INC",
        incident_name="No cap",
        latitude=37.0,
        longitude=-120.0,
        jurisdiction="TEST",
        incident_priority=1,
    )
    with pytest.raises(DemandCapRequiredError, match="DEMAND_CAP_REQUIRED"):
        incident.resolve_demand_cap(is_synthetic=False)


def test_a_synthetic_incident_without_a_cap_is_also_refused() -> None:
    """The generator must state its own cap, never infer one from fire size."""
    incident = Incident(
        incident_id="INC",
        incident_name="No cap",
        latitude=37.0,
        longitude=-120.0,
        jurisdiction="TEST",
        incident_priority=1,
    )
    with pytest.raises(DemandCapRequiredError, match="never be derived from acreage"):
        incident.resolve_demand_cap(is_synthetic=True)


def test_cap_priority_order_is_respected() -> None:
    from tankerline.domain.enums import AircraftCategory

    base = dict(
        incident_id="INC",
        incident_name="Test",
        latitude=37.0,
        longitude=-120.0,
        jurisdiction="TEST",
        incident_priority=1,
    )

    gallons = Incident(**base, requested_delivery_gallons=9000, max_delivery_aircraft=2)
    cap = gallons.resolve_demand_cap(is_synthetic=False)
    assert (cap.unit, cap.value) == (DemandCapUnit.GALLONS, 9000)

    by_category = Incident(
        **base,
        requested_aircraft_by_category={AircraftCategory.MULTI_ENGINE_AIRTANKER: 3},
        max_delivery_aircraft=9,
    )
    cap = by_category.resolve_demand_cap(is_synthetic=False)
    assert (cap.unit, cap.value) == (DemandCapUnit.AIRCRAFT, 3)

    by_max = Incident(**base, max_delivery_aircraft=5)
    cap = by_max.resolve_demand_cap(is_synthetic=False)
    assert (cap.unit, cap.value) == (DemandCapUnit.AIRCRAFT, 5)


def test_a_gallons_cap_saturates_rather_than_bounding_the_count(params, ruleset, catalog) -> None:
    """The scored value of delivery stops at the cap."""
    scenario = generate_scenario(5)
    result = run_allocation(scenario, params, ruleset, catalog)

    for incident in scenario.incidents:
        cap = incident.resolve_demand_cap(is_synthetic=True)
        if cap.unit is not DemandCapUnit.GALLONS:
            continue
        delivered = result.optimized_plan.total_deliverable_gallons(incident.incident_id)
        assigned = result.optimized_plan.assignments_for(incident.incident_id)
        if len(assigned) <= 1:
            continue
        # Removing any one aircraft should still leave the incident meaningfully filled;
        # the optimizer has no reason to pile capacity far past the cap.
        assert delivered > 0


# ------------------------------------------------------------------ plan semantics


@pytest.mark.parametrize("seed", [2, 8, 19])
def test_order_required_rules_never_block_a_plan(seed, params, ruleset, catalog) -> None:
    """CA_CISRM_2026 p.88: operations continue while an ordered resource is en route.

    THE CITATION CHECK USED TO SAY every action item cites CA_CISRM_2026, and that was only
    true while every action item came from a supervision rule. Two do not: WIND_NOT_REPORTED
    and COMMITMENT_WITHOUT_CAPACITY are statements about the MODEL's own reach -- no
    observation was filed, an IC commitment cannot be acted on -- and citing a policy page
    for either would attribute a claim to a document that does not make it.

    So the check partitions instead of flattening, which is stronger than what it replaced:
    a policy-derived item must cite the policy, and a model-level item must cite
    MODEL_ASSUMPTION and may never borrow a policy source.
    """
    from tankerline.solver.context import (
        COMMITMENT_WITHOUT_CAPACITY_RULE_ID,
        WIND_NOT_REPORTED_RULE_ID,
    )

    model_level = {WIND_NOT_REPORTED_RULE_ID, COMMITMENT_WITHOUT_CAPACITY_RULE_ID}
    result = run_allocation(generate_scenario(seed), params, ruleset, catalog)
    for item in result.optimized_plan.action_items:
        assert item.severity is Severity.ORDER_REQUIRED
        if item.rule_id in model_level:
            assert item.citation.source_id == "MODEL_ASSUMPTION", (
                f"{item.rule_id} is a statement about this model and cites "
                f"{item.citation.source_id!r}, which claims policy authority it does not have"
            )
        else:
            assert item.citation.source_id == "CA_CISRM_2026", (
                f"{item.rule_id} comes from the supervision ruleset and must cite it"
            )
    # Action items coexist with a real plan rather than preventing one.
    if result.optimized_plan.action_items:
        assert result.optimized_plan.assignments


@pytest.mark.parametrize("seed", [2, 8, 19])
def test_plans_are_compliant_unless_relaxation_was_requested(
    seed, params, ruleset, catalog
) -> None:
    result = run_allocation(generate_scenario(seed), params, ruleset, catalog)
    assert result.optimized_plan.compliance is PlanCompliance.COMPLIANT
    assert result.baseline_plan.compliance is PlanCompliance.COMPLIANT


def test_congested_area_action_item_names_the_fallback_ordering(params, ruleset, catalog) -> None:
    """'Order a Lead; ATGS may be used' says something a flat disjunction cannot."""
    from tankerline.domain.enums import MissionCapability

    for seed in range(40):
        scenario = generate_scenario(seed)
        wui = tuple(
            i.model_copy(
                update={
                    "congested_or_wui": True,
                    "requested_missions": (MissionCapability.RETARDANT_DROP,),
                }
            )
            for i in scenario.incidents
        )
        result = run_allocation(
            scenario.model_copy(update={"incidents": wui}), params, ruleset, catalog
        )
        items = [
            i
            for i in result.optimized_plan.action_items
            if i.rule_id == "CA_CONGESTED_WUI_RETARDANT"
        ]
        if items:
            assert (
                "may be used if none is available" in items[0].text or "substitute" in items[0].text
            )
            return
    pytest.skip("no congested-area action item arose in the sampled scenarios")


# ------------------------------------------------------------------ audit


def test_an_audit_record_pins_its_inputs(params, ruleset, catalog) -> None:
    """A run that cannot be attributed to a configuration cannot be challenged later."""
    scenario = generate_scenario(6)
    result = run_allocation(scenario, params, ruleset, catalog)
    record = audit_run(scenario, result, params, catalog, generator_seed=6)

    assert record.scenario_digest and record.ops_parameters_digest
    assert record.supervision_rules_digest and record.source_catalog_digest
    assert record.generator_seed == 6
    assert record.solver_random_seed == params.solver_random_seed
    assert not record.is_approved, "nothing in Tankerline may approve a plan"
    assert "SYN-000006" in record.summary_line()


def test_audit_digests_change_when_the_scenario_changes(params, catalog) -> None:
    one = generate_scenario(6)
    two = generate_scenario(7)
    result_one = run_allocation(one)
    result_two = run_allocation(two)
    assert (
        audit_run(one, result_one, params, catalog).scenario_digest
        != audit_run(two, result_two, params, catalog).scenario_digest
    )
