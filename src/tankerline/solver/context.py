"""Everything derived from a scenario before any solving happens.

Assembling this is deliberately separate from solving it. The baseline planner and the
CP-SAT solver consume the same context, so the two plans are answers to the same question
rather than to two slightly different ones -- which is what makes comparing them
meaningful.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from tankerline.capacity import Capacity, build_capacity_table
from tankerline.config.parameters import OpsParameters
from tankerline.config.rules import RuleSet
from tankerline.domain.aircraft import ResolvedAircraftState
from tankerline.domain.enums import AircraftCategory, SupervisionRole
from tankerline.domain.incident import DemandCap, Incident
from tankerline.domain.scenario import Scenario
from tankerline.domain.supervision import SupervisionResource
from tankerline.geo import distance_nm, transit_minutes
from tankerline.resolve import allocatable_states
from tankerline.scoring import value_at_risk
from tankerline.timeline import IncidentLightWindow, resolve_all_light_windows

#: Which aircraft category's cruise speed stands in for each supervision role.
#:
#: TODO(SME): verify. Supervision platforms vary; this maps a role onto the speed profile
#: used for its transit estimate.
ROLE_SPEED_CATEGORY: dict[SupervisionRole, AircraftCategory] = {
    SupervisionRole.ATGS: AircraftCategory.AIR_TACTICAL,
    SupervisionRole.ATCO: AircraftCategory.AIR_TACTICAL,
    SupervisionRole.LEAD: AircraftCategory.LEAD_PLANE,
    SupervisionRole.ASM: AircraftCategory.ASM,
    SupervisionRole.HLCO: AircraftCategory.HELICOPTER,
}


@dataclass(frozen=True, slots=True)
class SupervisionReach:
    """Whether one supervision resource can reach one incident, and when."""

    supervision_resource_id: str
    incident_id: str
    reachable: bool
    distance_nm: float = 0.0
    arrival_at: datetime | None = None
    reason: str = ""


@dataclass(frozen=True, slots=True)
class SolveContext:
    """The fully derived problem, ready to be solved or greedily filled."""

    scenario: Scenario
    params: OpsParameters
    ruleset: RuleSet

    states: tuple[ResolvedAircraftState, ...]
    capacities: dict[tuple[str, str], Capacity]
    light_windows: dict[str, IncidentLightWindow]
    demand_caps: dict[str, DemandCap]
    value_scores: dict[str, int]
    supervision_reach: dict[tuple[str, str], SupervisionReach]

    @property
    def incidents(self) -> tuple[Incident, ...]:
        return self.scenario.incidents

    @property
    def supervision_resources(self) -> tuple[SupervisionResource, ...]:
        return self.scenario.supervision_resources

    def capacity(self, aircraft_id: str, incident_id: str) -> Capacity | None:
        return self.capacities.get((aircraft_id, incident_id))

    def productive_pairs(self) -> tuple[tuple[str, str], ...]:
        """Pairs worth giving a decision variable.

        A pair that can deliver nothing inside the window gets no variable at all. There
        is no sense asking the solver to consider an assignment that is legal but empty,
        and excluding them keeps the model small.
        """
        return tuple(key for key, cap in self.capacities.items() if cap.is_productive)

    def eligible_supervision_pairs(self) -> tuple[tuple[str, str], ...]:
        return tuple(key for key, reach in self.supervision_reach.items() if reach.reachable)

    def state(self, aircraft_id: str) -> ResolvedAircraftState:
        for state in self.states:
            if state.aircraft_id == aircraft_id:
                return state
        raise KeyError(f"unknown aircraft_id {aircraft_id!r}")


def _supervision_position(
    resource: SupervisionResource, scenario: Scenario
) -> tuple[float, float] | None:
    if resource.current_latitude is not None and resource.current_longitude is not None:
        return resource.current_latitude, resource.current_longitude
    if resource.current_location_id is not None:
        for site in scenario.sites:
            if site.site_id == resource.current_location_id and site.has_coordinates:
                return site.latitude, site.longitude  # type: ignore[return-value]
        for incident in scenario.incidents:
            if incident.incident_id == resource.current_location_id:
                return incident.latitude, incident.longitude
    return None


def build_supervision_reach(
    scenario: Scenario, params: OpsParameters
) -> dict[tuple[str, str], SupervisionReach]:
    """Which supervision resources can reach which incidents."""
    reach: dict[tuple[str, str], SupervisionReach] = {}

    for resource in scenario.supervision_resources:
        position = _supervision_position(resource, scenario)
        speed_category = ROLE_SPEED_CATEGORY[resource.supervision_role]
        knots = params.default_cruise_knots(speed_category)
        available = resource.available_at or scenario.decision_time

        for incident in scenario.incidents:
            key = (resource.supervision_resource_id, incident.incident_id)

            if not resource.may_cover(incident.supervision_group_id):
                reach[key] = SupervisionReach(
                    *key,
                    reachable=False,
                    reason=(
                        f"{resource.supervision_resource_id} covers "
                        f"{resource.coverage_mode.value} and this incident is not in its "
                        "supervision group"
                    ),
                )
                continue

            if position is None:
                reach[key] = SupervisionReach(
                    *key,
                    reachable=False,
                    reason=f"{resource.supervision_resource_id} has no resolvable position",
                )
                continue

            # Wind grounds a supervisor exactly as it grounds a delivery aircraft, and
            # ROLE_SPEED_CATEGORY already maps each role to the category whose limits
            # apply. Without this, three of the nine wind parameters stay wired to
            # nothing -- the defect this whole change set exists to remove.
            if incident.sustained_wind_knots is not None:
                wind_limit = params.max_wind_knots(speed_category)
                if incident.sustained_wind_knots > wind_limit:
                    reach[key] = SupervisionReach(
                        *key,
                        reachable=False,
                        reason=(
                            f"{incident.sustained_wind_knots:.0f} kt sustained exceeds the "
                            f"{wind_limit:.0f} kt limit for {speed_category.value}"
                        ),
                    )
                    continue

            nm = distance_nm(position, (incident.latitude, incident.longitude), params)
            limit = params.max_response_radius_nm(speed_category)
            if nm > limit:
                reach[key] = SupervisionReach(
                    *key,
                    reachable=False,
                    distance_nm=nm,
                    reason=f"{nm:.0f} nm exceeds the {limit:.0f} nm radius",
                )
                continue

            arrival = available + timedelta(
                minutes=params.mobilization_minutes(speed_category) + transit_minutes(nm, knots)
            )
            if arrival > scenario.window_end:
                reach[key] = SupervisionReach(
                    *key,
                    reachable=False,
                    distance_nm=nm,
                    arrival_at=arrival,
                    reason="arrives after the evaluation window closes",
                )
                continue

            reach[key] = SupervisionReach(*key, reachable=True, distance_nm=nm, arrival_at=arrival)

    return reach


def build_context(
    scenario: Scenario,
    params: OpsParameters,
    ruleset: RuleSet,
) -> SolveContext:
    """Derive everything needed to produce a plan.

    Demand caps are resolved here, so a scenario that states no bound on what an incident
    can absorb fails before any solving rather than producing a concentrated plan nobody
    asked for.
    """
    states = allocatable_states(scenario)
    light_windows = resolve_all_light_windows(scenario, params)

    capacities = build_capacity_table(
        states,
        scenario.incidents,
        scenario.sites,
        light_windows,
        scenario.window_end,
        params,
    )

    demand_caps = {
        incident.incident_id: incident.resolve_demand_cap(is_synthetic=scenario.is_synthetic)
        for incident in scenario.incidents
    }

    value_scores = {
        incident.incident_id: int(round(value_at_risk(incident, params)))
        for incident in scenario.incidents
    }

    return SolveContext(
        scenario=scenario,
        params=params,
        ruleset=ruleset,
        states=states,
        capacities=capacities,
        light_windows=light_windows,
        demand_caps=demand_caps,
        value_scores=value_scores,
        supervision_reach=build_supervision_reach(scenario, params),
    )


def plan_compliance(ctx, *, relaxation_fired: bool):
    """Whether a plan may be labelled compliant.

    Two ways a plan can fail to earn the label, and only one of them was handled:

    1. A supervision relaxation fired -- the solver was permitted to break a rule and did.
    2. **Supervision was never checked at all.** ``supervision_constraints_enabled=False``
       builds no supervision model, so no relaxation can fire, so the old derivation
       concluded COMPLIANT. That produced a plan with zero supervision, zero rule
       evaluations and zero violations, labelled compliant -- a false assurance, and the
       most dangerous output this system can emit. Unchecked is not the same as clean.

    The baseline previously hardcoded COMPLIANT, which had the same hole.
    """
    from tankerline.domain.enums import PlanCompliance

    if relaxation_fired or not ctx.scenario.supervision_constraints_enabled:
        return PlanCompliance.NONCOMPLIANT_EXPLORATORY
    return PlanCompliance.COMPLIANT
