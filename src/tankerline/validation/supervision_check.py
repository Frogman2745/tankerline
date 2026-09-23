"""Independent supervision checking.

A second implementation of trigger evaluation and requirement satisfaction, sharing no
code with the solver's. It works from the plan and the scenario alone -- no solver
variables, no solve context.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from tankerline.config.parameters import OpsParameters
from tankerline.config.rules import RuleSet
from tankerline.domain.enums import (
    AircraftCategory,
    MissionCapability,
    SeatLevel,
    Severity,
    VisibilityCondition,
)
from tankerline.domain.incident import Incident
from tankerline.domain.plan import AssignmentPlan
from tankerline.domain.scenario import Scenario
from tankerline.domain.supervision import SupervisionRule, TriggerKind
from tankerline.timeline import IncidentLightWindow
from tankerline.validation.recompute import RecomputedCapacity


@dataclass(frozen=True, slots=True)
class RuleCheck:
    """What the validator concluded about one rule on one incident."""

    rule_id: str
    incident_id: str
    severity: Severity
    fired: bool
    satisfied: bool
    unmet_group_descriptions: tuple[str, ...] = ()


def _known(scenario: Scenario, aircraft_id: str) -> bool:
    return any(a.aircraft_id == aircraft_id for a in scenario.aircraft)


def _drops_in_low_light(
    capacity: RecomputedCapacity, light: IncidentLightWindow, band_minutes: int
) -> bool:
    if capacity.first_arrival_at is None or capacity.sorties <= 0:
        return False
    for k in range(capacity.sorties):
        moment = capacity.first_arrival_at + timedelta(minutes=capacity.cycle_minutes * k)
        if light.is_in_low_light_band(moment, band_minutes):
            return True
    return False


def rule_fired(
    rule: SupervisionRule,
    incident: Incident,
    scenario: Scenario,
    plan: AssignmentPlan,
    light: IncidentLightWindow,
    capacities: dict[str, RecomputedCapacity],
    params: OpsParameters,
) -> bool:
    """Whether this rule fires for this incident under this plan."""
    # Assignments naming aircraft the scenario does not contain are skipped here. The
    # per-assignment pass has already reported them; a checker that raised on malformed
    # input would abandon the remaining checks and report fewer problems than exist.
    here = [
        a
        for a in plan.assignments_for(incident.incident_id)
        if _known(scenario, a.aircraft_id)
    ]
    aircraft = [scenario.aircraft_by_id(a.aircraft_id) for a in here]
    trigger = rule.trigger

    if trigger.kind is TriggerKind.CATEGORY_ASSIGNED:
        return any(a.aircraft_category is trigger.category for a in aircraft)

    if trigger.kind is TriggerKind.AIRCRAFT_FLAG:
        return any(
            getattr(a, trigger.flag_name or "", None) is trigger.flag_value for a in aircraft
        )

    if trigger.kind is TriggerKind.SUPERVISION_REQUESTED_BY_NONEMPTY:
        # CA_CISRM_2026 p.88: Required means over the incident WHEN AIR TACTICAL
        # OPERATIONS ARE CONDUCTED. No aircraft assigned, no operations, no requirement.
        return bool(incident.supervision_requested_by) and bool(here)

    if trigger.kind is TriggerKind.CONGESTED_WUI_RETARDANT:
        return incident.congested_or_wui and any(
            MissionCapability.RETARDANT_DROP in a.mission_capabilities for a in aircraft
        )

    if trigger.kind is TriggerKind.WEATHER_COMPLEXITY:
        return bool(here) and (
            incident.visibility_condition
            in {VisibilityCondition.MARGINAL, VisibilityCondition.POOR}
            or incident.turbulence_or_weather_complexity
        )

    if trigger.kind is TriggerKind.DROP_IN_LOWLIGHT_BAND:
        band = params.low_light_band_minutes
        for assignment in here:
            craft = scenario.aircraft_by_id(assignment.aircraft_id)
            if craft.aircraft_category is not trigger.category:
                continue
            capacity = capacities.get(assignment.aircraft_id)
            if capacity and _drops_in_low_light(capacity, light, band):
                return True
        return False

    if trigger.kind is TriggerKind.AIRCRAFT_COUNT_AT_LEAST:
        # Counts aircraft. Supervision included when the rule says so.
        count = sum(1 for a in aircraft if a.is_manned)
        if trigger.count_supervision_aircraft:
            count += len(plan.supervision_for(incident.incident_id))
        return count >= (trigger.threshold or 0)

    if trigger.kind is TriggerKind.LEVEL_2_SEAT_WITH_OTHER_TACTICAL:
        # Counts OTHER TACTICAL aircraft. Supervision excluded.
        threshold = trigger.threshold or 0
        for assignment in here:
            craft = scenario.aircraft_by_id(assignment.aircraft_id)
            if craft.aircraft_category is not AircraftCategory.SINGLE_ENGINE_AIRTANKER:
                continue
            if craft.seat_level is not SeatLevel.LEVEL_2:
                continue
            others = 0
            for other in here:
                if other.aircraft_id == assignment.aircraft_id:
                    continue
                if scenario.aircraft_by_id(other.aircraft_id).is_tactical_resource:
                    others += 1
            if others >= threshold:
                return True
        return False

    return False


def check_rules(
    scenario: Scenario,
    plan: AssignmentPlan,
    ruleset: RuleSet,
    params: OpsParameters,
    light_windows: dict[str, IncidentLightWindow],
    capacities: dict[tuple[str, str], RecomputedCapacity],
) -> tuple[RuleCheck, ...]:
    """Check every applicable supervision rule against the plan."""
    checks: list[RuleCheck] = []
    if not scenario.supervision_constraints_enabled:
        return ()

    for incident in scenario.incidents:
        incident_id = incident.incident_id
        light = light_windows[incident_id]
        per_incident = {
            aircraft_id: capacity
            for (aircraft_id, inc_id), capacity in capacities.items()
            if inc_id == incident_id
        }

        for rule in ruleset.applicable_to(night_ops_authorized=incident.night_ops_authorized):
            fired = rule_fired(
                rule, incident, scenario, plan, light, per_incident, params
            )
            if not fired:
                checks.append(
                    RuleCheck(rule.rule_id, incident_id, rule.severity, fired=False, satisfied=True)
                )
                continue

            placed_roles = []
            for placement in plan.supervision_for(incident_id):
                try:
                    resource = scenario.supervision_resource(
                        placement.supervision_resource_id
                    )
                except KeyError:
                    continue
                placed_roles.append((resource.supervision_role, resource.endorsements))

            unmet: list[str] = []
            for group in rule.requirement.all_of:
                if not any(
                    group.is_satisfied_by(role, endorsements, ruleset.role_satisfaction)
                    for role, endorsements in placed_roles
                ):
                    unmet.append(group.describe())

            checks.append(
                RuleCheck(
                    rule.rule_id,
                    incident_id,
                    rule.severity,
                    fired=True,
                    satisfied=not unmet,
                    unmet_group_descriptions=tuple(unmet),
                )
            )

    return tuple(checks)
