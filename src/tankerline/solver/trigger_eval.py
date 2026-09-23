"""Whether a supervision rule fires against a concrete plan.

The CP-SAT model reifies the same conditions as boolean literals so it can constrain them.
This module evaluates them directly, after the fact, for reporting. Both must agree, which
is a thing a test can check.
"""

from __future__ import annotations

from tankerline.domain.enums import (
    AircraftCategory,
    MissionCapability,
    SeatLevel,
    VisibilityCondition,
)
from tankerline.domain.plan import Assignment, SupervisionAssignment
from tankerline.domain.supervision import SupervisionRule, TriggerKind
from tankerline.solver.context import SolveContext


def rule_fires_for(
    ctx: SolveContext,
    rule: SupervisionRule,
    incident_id: str,
    assignments: list[Assignment],
    supervision_assignments: list[SupervisionAssignment],
) -> bool:
    """Whether ``rule`` is triggered for ``incident_id`` under this plan."""
    incident = ctx.scenario.incident(incident_id)
    trigger = rule.trigger
    here = [a for a in assignments if a.incident_id == incident_id]
    aircraft = [ctx.state(a.aircraft_id).aircraft for a in here]

    match trigger.kind:
        case TriggerKind.CATEGORY_ASSIGNED:
            return any(a.aircraft_category is trigger.category for a in aircraft)

        case TriggerKind.AIRCRAFT_FLAG:
            return any(
                getattr(a, trigger.flag_name or "", None) is trigger.flag_value for a in aircraft
            )

        case TriggerKind.SUPERVISION_REQUESTED_BY_NONEMPTY:
            # Requirements bind only when air tactical operations are conducted
            # (CA_CISRM_2026 p.88).
            return bool(incident.supervision_requested_by) and bool(here)

        case TriggerKind.CONGESTED_WUI_RETARDANT:
            return incident.congested_or_wui and any(
                MissionCapability.RETARDANT_DROP in a.mission_capabilities for a in aircraft
            )

        case TriggerKind.WEATHER_COMPLEXITY:
            return bool(here) and (
                incident.visibility_condition
                in {VisibilityCondition.MARGINAL, VisibilityCondition.POOR}
                or incident.turbulence_or_weather_complexity
            )

        case TriggerKind.DROP_IN_LOWLIGHT_BAND:
            band = ctx.params.low_light_band_minutes
            light = ctx.light_windows[incident_id]
            for assignment in here:
                craft = ctx.state(assignment.aircraft_id).aircraft
                if craft.aircraft_category is not trigger.category:
                    continue
                capacity = ctx.capacity(assignment.aircraft_id, incident_id)
                if capacity is None:
                    continue
                if any(light.is_in_low_light_band(t, band) for t in capacity.drop_times):
                    return True
            return False

        case TriggerKind.AIRCRAFT_COUNT_AT_LEAST:
            # Counts AIRCRAFT. Supervision is included when the rule says so, and a
            # supervisor may satisfy the requirement while also being counted -- the rule
            # is evaluated against the completed set, so this does not recurse.
            count = sum(1 for a in aircraft if a.is_manned)
            if trigger.count_supervision_aircraft:
                count += sum(1 for s in supervision_assignments if s.incident_id == incident_id)
            return count >= (trigger.threshold or 0)

        case TriggerKind.LEVEL_2_SEAT_WITH_OTHER_TACTICAL:
            # Counts OTHER TACTICAL aircraft. Supervision is excluded here, per PMS 505.
            threshold = trigger.threshold or 0
            for assignment in here:
                craft = ctx.state(assignment.aircraft_id).aircraft
                if (
                    craft.aircraft_category is not AircraftCategory.SINGLE_ENGINE_AIRTANKER
                    or craft.seat_level is not SeatLevel.LEVEL_2
                ):
                    continue
                others = sum(
                    1
                    for other in here
                    if other.aircraft_id != assignment.aircraft_id
                    and ctx.state(other.aircraft_id).aircraft.is_tactical_resource
                )
                if others >= threshold:
                    return True
            return False

    return False
