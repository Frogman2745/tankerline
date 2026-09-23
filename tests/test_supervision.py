"""The supervision rule set, its severities, and the two counting rules that differ."""

from __future__ import annotations

import pytest

from tankerline.config.rules import RuleSet
from tankerline.domain.enums import PolicyProfile, Severity, SupervisionRole
from tankerline.domain.supervision import (
    DEFAULT_ROLE_SATISFACTION,
    CoverageMode,
    Requirement,
    RequirementGroup,
    SupervisionResource,
    TriggerKind,
)

EXPECTED_RULE_IDS = {
    "CA_GENERAL_THREE_PLUS",
    "CA_NOT_IA_RATED",
    "CA_MAFFS",
    "CA_VLAT",
    "CA_REQUESTED",
    "CA_FOREIGN_GOVERNMENT",
    "CA_LOW_LIGHT_MULTI_ENGINE",
    "CA_LEVEL_2_SEAT",
    "CA_CONGESTED_WUI_RETARDANT",
    "CA_WEATHER_COMPLEXITY",
}


def test_every_chart_row_is_present(ruleset: RuleSet) -> None:
    assert {r.rule_id for r in ruleset.rules} == EXPECTED_RULE_IDS


def test_every_rule_cites_its_own_page(ruleset: RuleSet) -> None:
    for rule in ruleset.rules:
        assert rule.citation.source_id == "CA_CISRM_2026"
        assert rule.citation.page == "89-90", f"{rule.rule_id} cites {rule.citation.page}"


def test_severity_determines_the_enforcement_mechanism(ruleset: RuleSet) -> None:
    """Seven rules reach the solver, one is a penalty, two are action items."""
    assert len(ruleset.hard_rules()) == 7
    assert {r.rule_id for r in ruleset.penalty_rules()} == {"CA_GENERAL_THREE_PLUS"}
    assert {r.rule_id for r in ruleset.action_item_rules()} == {
        "CA_CONGESTED_WUI_RETARDANT",
        "CA_WEATHER_COMPLEXITY",
    }


def test_order_required_rules_never_constrain(ruleset: RuleSet) -> None:
    """CA_CISRM_2026 p.88: operations may continue while an ordered resource is en route."""
    for rule in ruleset.action_item_rules():
        assert rule.severity is Severity.ORDER_REQUIRED
        assert not rule.is_hard
        assert rule.is_action_item_only


def test_the_chart_does_not_apply_to_night_operations(ruleset: RuleSet) -> None:
    """CA_CISRM_2026 p.90 footnote. Night ops are a separate branch, not a relaxed chart."""
    assert ruleset.applicable_to(night_ops_authorized=True) == ()
    assert len(ruleset.applicable_to(night_ops_authorized=False)) == 10


def test_conjunctive_rules_use_nested_requirements(ruleset: RuleSet) -> None:
    """Two rows demand 'Lead/ATCO/ASM AND ATGS'. A flat disjunction cannot express that."""
    for rule_id in ("CA_REQUESTED", "CA_WEATHER_COMPLEXITY"):
        rule = ruleset.by_id(rule_id)
        assert len(rule.requirement.all_of) == 2, f"{rule_id} needs two requirement groups"
        groups = [set(g.any_of) for g in rule.requirement.all_of]
        assert {SupervisionRole.LEAD, SupervisionRole.ATCO, SupervisionRole.ASM} in groups
        assert {SupervisionRole.ATGS} in groups


def test_congested_area_rule_has_a_fallback_not_a_flat_disjunction(ruleset: RuleSet) -> None:
    """'ATGS may be used if no Lead' is a preference with a substitute."""
    rule = ruleset.by_id("CA_CONGESTED_WUI_RETARDANT")
    assert set(rule.requirement.all_of[0].any_of) == {
        SupervisionRole.LEAD,
        SupervisionRole.ATCO,
        SupervisionRole.ASM,
    }
    assert rule.requirement.fallback is not None
    assert set(rule.requirement.fallback.any_of) == {SupervisionRole.ATGS}
    assert "if none available" in rule.requirement.describe()


def test_endorsement_rules_require_the_endorsement(ruleset: RuleSet) -> None:
    assert ruleset.by_id("CA_VLAT").requirement.all_of[0].endorsement == "VLAT_LEAD"
    assert ruleset.by_id("CA_MAFFS").requirement.all_of[0].endorsement == "MAFFS_LEAD"


def test_the_two_counting_rules_count_differently(ruleset: RuleSet) -> None:
    """The distinction that stops supervision from demanding more supervision.

    California's general rule counts AIRCRAFT, supervision included. The Level 2 SEAT rule
    counts OTHER TACTICAL aircraft, and PMS 505 separates supervision resources from
    tactical ones -- so a supervisor does not count there.
    """
    general = ruleset.by_id("CA_GENERAL_THREE_PLUS")
    assert general.trigger.kind is TriggerKind.AIRCRAFT_COUNT_AT_LEAST
    assert general.trigger.threshold == 3
    assert general.trigger.count_supervision_aircraft is True

    seat = ruleset.by_id("CA_LEVEL_2_SEAT")
    assert seat.trigger.kind is TriggerKind.LEVEL_2_SEAT_WITH_OTHER_TACTICAL
    assert seat.trigger.count_supervision_aircraft is False


def test_asm_satisfies_lead_and_atgs_requirements(ruleset: RuleSet) -> None:
    """CA_CISRM_2026 p.90: an ASM performs Lead and ATGS duties simultaneously."""
    atgs_only = RequirementGroup(any_of=(SupervisionRole.ATGS,))
    lead_only = RequirementGroup(any_of=(SupervisionRole.LEAD,))

    assert atgs_only.is_satisfied_by(SupervisionRole.ASM, (), ruleset.role_satisfaction)
    assert lead_only.is_satisfied_by(SupervisionRole.ASM, (), ruleset.role_satisfaction)
    assert not atgs_only.is_satisfied_by(SupervisionRole.LEAD, (), ruleset.role_satisfaction)
    assert not lead_only.is_satisfied_by(SupervisionRole.ATGS, (), ruleset.role_satisfaction)


def test_endorsement_gate_is_enforced_for_asm_too(ruleset: RuleSet) -> None:
    group = RequirementGroup(
        any_of=(SupervisionRole.LEAD, SupervisionRole.ASM), endorsement="VLAT_LEAD"
    )
    assert not group.is_satisfied_by(SupervisionRole.ASM, (), ruleset.role_satisfaction)
    assert group.is_satisfied_by(SupervisionRole.ASM, ("VLAT_LEAD",), ruleset.role_satisfaction)


def test_requirement_descriptions_read_correctly() -> None:
    both = Requirement(
        all_of=(
            RequirementGroup(any_of=(SupervisionRole.LEAD, SupervisionRole.ATCO)),
            RequirementGroup(any_of=(SupervisionRole.ATGS,)),
        )
    )
    assert both.describe() == "LEAD/ATCO and ATGS"


# --------------------------------------------------------------- coverage


def test_shared_coverage_requires_an_explicit_group() -> None:
    """Proximity never implies shared supervision."""
    with pytest.raises(ValueError, match="supervision_group_id"):
        SupervisionResource(
            supervision_resource_id="SUP-1",
            supervision_role=SupervisionRole.ATGS,
            coverage_mode=CoverageMode.MULTIPLE_STARTS,
            max_simultaneous_incidents=3,
        )


def test_single_incident_coverage_is_the_default() -> None:
    resource = SupervisionResource(
        supervision_resource_id="SUP-1", supervision_role=SupervisionRole.ATGS
    )
    assert resource.coverage_mode is CoverageMode.SINGLE_INCIDENT
    assert resource.max_simultaneous_incidents == 1


def test_grouped_supervisor_only_covers_its_own_group() -> None:
    resource = SupervisionResource(
        supervision_resource_id="SUP-1",
        supervision_role=SupervisionRole.ATGS,
        coverage_mode=CoverageMode.MULTIPLE_STARTS,
        supervision_group_id="GROUP-A",
        max_simultaneous_incidents=3,
    )
    assert resource.may_cover("GROUP-A")
    assert not resource.may_cover("GROUP-B")
    assert not resource.may_cover(None)


# --------------------------------------------------------------- profile fencing


def test_a_rule_file_will_not_load_under_a_different_profile() -> None:
    """California's fallback must never be applied federally."""
    with pytest.raises(ValueError, match="not portable between jurisdictions"):
        RuleSet.load(policy_profile=PolicyProfile.FEDERAL_PMS_505_2025)


def test_role_satisfaction_default_matches_the_rule_file(ruleset: RuleSet) -> None:
    assert ruleset.role_satisfaction == DEFAULT_ROLE_SATISFACTION
