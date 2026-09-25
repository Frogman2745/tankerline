"""Everything derived from a scenario before any solving happens.

Assembling this is deliberately separate from solving it. The baseline planner and the
CP-SAT solver consume the same context, so the two plans are answers to the same question
rather than to two slightly different ones -- which is what makes comparing them
meaningful.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from tankerline.capacity import Capacity, MissingCruiseSpeedError, build_capacity_table
from tankerline.config.parameters import OpsParameters
from tankerline.config.rules import RuleSet
from tankerline.domain.aircraft import ResolvedAircraftState
from tankerline.domain.enums import wing_type_of
from tankerline.domain.incident import DemandCap, Incident
from tankerline.domain.scenario import Scenario
from tankerline.domain.supervision import ROLE_SPEED_CATEGORY, SupervisionResource
from tankerline.geo import distance_nm, transit_minutes
from tankerline.resolve import allocatable_states
from tankerline.scoring import value_at_risk
from tankerline.timeline import IncidentLightWindow, resolve_all_light_windows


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


def _supervision_knots(resource: SupervisionResource) -> float:
    """This supervisor's cruise speed, or a refusal.

    NO ROLE FALLBACK, for the same reason delivery aircraft have no category fallback: a
    role average silently replaces a missing figure with one that is wrong for this
    airframe, and every reach decision downstream inherits it without saying so. The
    difference here is that reach is a HARD constraint, so the substituted number does
    not merely mis-time a plan -- it decides which plans exist.
    """
    if resource.cruise_speed_knots is None or resource.cruise_speed_knots <= 0:
        raise MissingCruiseSpeedError(
            f"{resource.supervision_resource_id} ({resource.supervision_role.value}) has "
            f"no cruise_speed_knots. Supply it on the resource record rather than falling "
            f"back to a role average, which would be wrong for this airframe and would "
            f"not say so."
        )
    return float(resource.cruise_speed_knots)


def build_supervision_reach(
    scenario: Scenario, params: OpsParameters
) -> dict[tuple[str, str], SupervisionReach]:
    """Which supervision resources can reach which incidents."""
    reach: dict[tuple[str, str], SupervisionReach] = {}

    for resource in scenario.supervision_resources:
        position = _supervision_position(resource, scenario)
        speed_category = ROLE_SPEED_CATEGORY[resource.supervision_role]
        knots = _supervision_knots(resource)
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

            nm = distance_nm(
                position,
                (incident.latitude, incident.longitude),
                params,
                wing_type_of(speed_category),
            )
            leg_minutes = transit_minutes(nm, knots)

            # REACH IS AN ENDURANCE BUDGET, NOT A RADIUS.
            #
            # The parameter this replaced -- max_response_radius_nm for AIR_TACTICAL,
            # LEAD_PLANE and ASM -- had no source. A full-text search of NWCG PMS 505 (135
            # pages) and CISRM 2026 (202 pages) found no dispatch range limit for
            # supervision aircraft. Every distance in PMS 505 is Fire Traffic Area
            # geometry around an incident: the 12 nm communication ring and 7 nm NoCom
            # ring (p.51, p.76, p.102), the 7 nm suggested TFR radius (p.53). None of
            # those limits how far a supervisor may be sent. It was nonetheless ranking in
            # the sensitivity sweep's top ten, precisely because an invented hard cutoff
            # moves plans.
            #
            # What actually limits reach is fuel and time: fly out, hold long enough to be
            # useful, and land with the reserve intact. Every term is per resource and
            # marked TODO(SME), so each is a number somebody can confirm or correct.
            role = resource.supervision_role
            endurance = resource.endurance_minutes or params.supervision_endurance_minutes(role)
            reserve = (
                resource.fuel_reserve_minutes
                if resource.fuel_reserve_minutes is not None
                else params.supervision_fuel_reserve_minutes(role)
            )
            on_station = (
                resource.required_time_on_station_minutes
                if resource.required_time_on_station_minutes is not None
                else params.supervision_time_on_station_minutes(role)
            )

            usable = endurance - reserve
            needed = leg_minutes * 2 + on_station
            if needed > usable:
                reach[key] = SupervisionReach(
                    *key,
                    reachable=False,
                    distance_nm=nm,
                    reason=(
                        f"{needed:.0f} min needed ({leg_minutes:.0f} out, {on_station} on "
                        f"station, {leg_minutes:.0f} back) exceeds the {usable:.0f} min "
                        f"usable endurance for {resource.supervision_resource_id} "
                        f"({endurance} min less a {reserve} min reserve)"
                    ),
                )
                continue

            # SOURCED: CA_CISRM_2026 p.97 -- "Night operations will typically be conducted
            # within one (1) hour of flight time from the aircraft's host base." One hour
            # of FLIGHT TIME, so it converts through this aircraft's own cruise speed and
            # is not a radius. "Typically", with exceptions "considered with appropriate
            # coordination", is why it binds only the plan and not the universe.
            if incident.night_ops_authorized:
                night_limit = params.night_ops_max_flight_time_minutes
                if leg_minutes > night_limit:
                    reach[key] = SupervisionReach(
                        *key,
                        reachable=False,
                        distance_nm=nm,
                        reason=(
                            f"night operations: {leg_minutes:.0f} min flight time from the "
                            f"host base exceeds the {night_limit} min the CISRM p.97 "
                            f"describes as typical"
                        ),
                    )
                    continue

            arrival = available + timedelta(
                minutes=params.mobilization_minutes(speed_category) + leg_minutes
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
