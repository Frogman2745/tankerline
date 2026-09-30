"""Everything derived from a scenario before any solving happens.

Assembling this is deliberately separate from solving it. The baseline planner and the
CP-SAT solver consume the same context, so the two plans are answers to the same question
rather than to two slightly different ones -- which is what makes comparing them
meaningful.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from math import ceil

from tankerline.capacity import Capacity, MissingCruiseSpeedError, build_capacity_table
from tankerline.config.parameters import OpsParameters
from tankerline.config.rules import RuleSet
from tankerline.domain.aircraft import ResolvedAircraftState
from tankerline.domain.enums import (
    Material,
    Severity,
    SiteOperationalStatus,
    SiteType,
    WingType,
    wing_type_of,
)
from tankerline.domain.incident import DemandCap, Incident
from tankerline.domain.plan import ActionItem, HeldAircraft
from tankerline.domain.provenance import Citation
from tankerline.domain.scenario import Scenario
from tankerline.domain.site import Site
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

    #: Which endurance figure this decision used, and how well established it is.
    #:
    #: The SME specification supplies two verified OV-10 figures and a conservative default
    #: for everything else, and asked that the inheritance carry its verification_status. A
    #: status recorded in configuration and never read anywhere is decoration; carried here,
    #: a plan built on a borrowed figure can say which of its inputs is borrowed.
    endurance_basis: str = ""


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


def supervision_position(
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


@dataclass(frozen=True, slots=True)
class FuelStop:
    """Where a supervision aircraft can refuel after working an incident."""

    site_id: str | None
    distance_nm: float
    reason: str

    @property
    def is_resolvable(self) -> bool:
        return self.site_id is not None


#: Site types a supervision aircraft can refuel at, by wing.
#:
#: MODEL_ASSUMPTION. An OV-10 cannot land at a helibase, so a fixed-wing supervisor is
#: restricted to airport-style sites; a helicopter coordinator may also use rotor sites.
#: Every candidate must additionally stock FUEL, which is what excludes a dip site.
FUELING_SITE_TYPES: dict[WingType, frozenset[SiteType]] = {
    WingType.FIXED_WING: frozenset(
        {SiteType.AIRTANKER_BASE, SiteType.AIRTANKER_RELOAD_BASE, SiteType.HOME_BASE}
    ),
    WingType.ROTOR_WING: frozenset(
        {
            SiteType.AIRTANKER_BASE,
            SiteType.AIRTANKER_RELOAD_BASE,
            SiteType.HOME_BASE,
            SiteType.HELIBASE,
            SiteType.HELITACK_BASE,
        }
    ),
}


def nearest_fueling_site(
    resource: SupervisionResource,
    incident: Incident,
    sites: tuple[Site, ...],
    params: OpsParameters,
) -> FuelStop:
    """The recovery leg of the fuel budget: incident to a compatible fueling location.

    NOT NECESSARILY THE HOME BASE, and the SME specification is explicit about it:
    "incident_to_suitable_fuel_minutes is the recovery leg from the incident to a
    compatible fueling airport. It is not necessarily the flight time back to the
    aircraft's home base."

    That distinction is the whole reason the old formulation was wrong. Charging the
    outbound leg twice assumed the aircraft goes back where it started, which over-states
    the fuel a distant supervisor needs whenever something closer can refuel it.

    A resource with nowhere to refuel is NOT treated as zero distance. The caller decides
    what that means; pretending it lands instantly is the defect this shape of code has
    already produced once, on the delivery side.
    """
    wing = wing_type_of(ROLE_SPEED_CATEGORY[resource.supervision_role])
    candidates = [
        site
        for site in sites
        if site.site_type in FUELING_SITE_TYPES[wing]
        and site.has_coordinates
        and site.operational_status is not SiteOperationalStatus.CLOSED
        and Material.FUEL in site.available_materials
    ]
    if not candidates:
        return FuelStop(None, 0.0, f"no open {wing.value} site stocking FUEL")

    here = (incident.latitude, incident.longitude)
    nearest = min(
        candidates,
        key=lambda site: distance_nm(here, (site.latitude, site.longitude), params, wing),
    )
    return FuelStop(
        nearest.site_id,
        distance_nm(here, (nearest.latitude, nearest.longitude), params, wing),
        f"nearest compatible fueling site is {nearest.site_id}",
    )


def endurance_basis(resource: SupervisionResource, params: OpsParameters) -> str:
    """How well established this resource's endurance figure is, in one readable phrase."""
    if resource.gross_endurance_minutes_before_reserve is not None:
        return f"{resource.supervision_resource_id} states its own gross endurance"
    if resource.platform is not None:
        return f"{resource.platform} (SME-supplied, spot-check pending)"
    role = resource.supervision_role
    platform = params.supervision_platform_for_role(role)
    return (
        f"{platform} inherited for {role.value} "
        f"({params.supervision_endurance_verification_status(role)})"
    )


def _gross_endurance_minutes(resource: SupervisionResource, params: OpsParameters) -> int:
    """This airframe's gross endurance before reserve.

    Order: the record's own figure, then the platform it names, then the role's temporary
    category default. The default is the conservative OV-10 figure and carries a
    verification_status saying so -- for an ASM, UNVERIFIED_UNLESS_PLATFORM_IS_OV10, which
    is exactly true: name an OV-10 on the record and the figure becomes the verified one.
    """
    if resource.gross_endurance_minutes_before_reserve is not None:
        return int(resource.gross_endurance_minutes_before_reserve)
    platform = resource.platform or params.supervision_platform_for_role(resource.supervision_role)
    return params.supervision_gross_endurance_minutes(platform)


def build_supervision_reach(
    scenario: Scenario, params: OpsParameters
) -> dict[tuple[str, str], SupervisionReach]:
    """Which supervision resources can reach which incidents."""
    reach: dict[tuple[str, str], SupervisionReach] = {}

    for resource in scenario.supervision_resources:
        position = supervision_position(resource, scenario)
        speed_category = ROLE_SPEED_CATEGORY[resource.supervision_role]
        knots = _supervision_knots(resource)
        basis = endurance_basis(resource, params)
        available = resource.available_at or scenario.decision_time

        for incident in scenario.incidents:
            key = (resource.supervision_resource_id, incident.incident_id)

            if not resource.may_cover(incident.supervision_group_id):
                reach[key] = SupervisionReach(
                    *key,
                    endurance_basis=basis,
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
                    endurance_basis=basis,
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
                        endurance_basis=basis,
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

            # THE SINGLE AUTHORITATIVE FUEL BUDGET. SME specification, 2026-09-26:
            #
            #   available_on_scene_minutes = gross_endurance_minutes_before_reserve
            #                              - fuel_reserve_minutes
            #                              - outbound_flight_minutes
            #                              - incident_to_suitable_fuel_minutes
            #   fuel_feasible = available_on_scene_minutes >= minimum_useful_on_scene
            #
            # "This is the only distance/endurance feasibility calculation. Do not
            # implement a separate maximum-radius rule or a second `endurance - reserve >=
            # outbound + on_scene + return` constraint; that equation is already
            # represented by the calculation above."
            #
            # WHAT IT REPLACED, and why each change matters. The old form was
            # `endurance - reserve >= out + on_station + back` with all three terms keyed
            # by ROLE and all three MODEL_ASSUMPTION. It charged the outbound leg twice,
            # because it assumed the aircraft returns where it came from; the real second
            # leg is incident to a compatible FUELING location, which may be neither the
            # origin nor the home base. And it keyed endurance to the role rather than the
            # airframe, so an OV-10 flying as an ASM did not get OV-10 endurance.
            #
            # tests/test_supervision_reach.py fails if a second reach model reappears.
            gross = _gross_endurance_minutes(resource, params)
            reserve = params.supervision_fuel_reserve_minutes(
                night=incident.night_ops_authorized, wing=wing_type_of(speed_category)
            )
            fuel_stop = nearest_fueling_site(resource, incident, scenario.sites, params)
            if not fuel_stop.is_resolvable:
                reach[key] = SupervisionReach(
                    *key,
                    endurance_basis=basis,
                    reachable=False,
                    distance_nm=nm,
                    reason=(
                        f"{resource.supervision_resource_id} has nowhere to refuel after "
                        f"working {incident.incident_id}: {fuel_stop.reason}"
                    ),
                )
                continue

            # WHOLE MINUTES, ROUNDED UP, and the arithmetic is done on the same integers
            # the refusal prints. Floats here made the reason unreconcilable: a dispatcher
            # shown "120 less 30 less 79 less 21" could compute -10 while the model had
            # acted on -9.2, and a reason whose numbers do not add up is worse than a
            # reason with fewer numbers. Rounding UP is the conservative direction for a
            # fuel budget -- a longer leg than flown, never shorter.
            out_minutes = ceil(transit_minutes(nm, knots))
            recovery_minutes = ceil(transit_minutes(fuel_stop.distance_nm, knots))
            available_on_scene = gross - reserve - out_minutes - recovery_minutes
            minimum_on_scene = params.supervision_minimum_useful_on_scene_minutes

            if available_on_scene < minimum_on_scene:
                reach[key] = SupervisionReach(
                    *key,
                    endurance_basis=basis,
                    reachable=False,
                    distance_nm=nm,
                    reason=(
                        f"fuel budget: {available_on_scene} min available on scene is "
                        f"below the {minimum_on_scene} min minimum "
                        f"({gross} min gross endurance, less a {reserve} min reserve, less "
                        f"{out_minutes} min out, less {recovery_minutes} min to "
                        f"{fuel_stop.site_id} to refuel)"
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
                        endurance_basis=basis,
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
                    endurance_basis=basis,
                    reachable=False,
                    distance_nm=nm,
                    arrival_at=arrival,
                    reason="arrives after the evaluation window closes",
                )
                continue

            reach[key] = SupervisionReach(
                *key,
                reachable=True,
                distance_nm=nm,
                arrival_at=arrival,
                endurance_basis=basis,
            )

    return reach


#: The rule id carried by an unreported-wind action item. Not a supervision rule.
WIND_NOT_REPORTED_RULE_ID = "WIND_NOT_REPORTED"


def unreported_wind_action_items(
    ctx: SolveContext, assigned_incident_ids: set[str]
) -> list[ActionItem]:
    """One item per worked incident whose sustained wind was never reported.

    FIX (d). The wind gate is skipped when no figure was supplied, because a limit cannot be
    evaluated against a figure nobody gave -- and that was the whole of it, so a plan for a
    fire with no observation was indistinguishable from a plan for a fire measured at 5 kt.
    Measured over 120 scenarios: fires with unreported wind received aircraft 68% of the
    time against 57% for fires with a figure. Absence of data was the most permissive input
    in the model.

    REFUSAL WAS TRIED FIRST AND REVERTED. It removed the bias outright, 68% to 0%, and it
    contradicted the SME's judgment 1: seed 118's priority 1 fire reports no wind, and
    refusing grounded the protected tanker the SME said to keep committed to it. A model
    that will not plan for a fire because nobody has filed a weather report is wrong in a
    way that gets the tool ignored.

    So the permissiveness stays and the SILENCE goes. `None` means NOT REPORTED, the plan
    says so per incident, and the dispatcher decides -- the same shape as an ORDER_REQUIRED
    action item, which never blocks a plan either.
    """
    items: list[ActionItem] = []
    for incident in ctx.scenario.incidents:
        if incident.incident_id not in assigned_incident_ids:
            continue
        if incident.sustained_wind_knots is not None:
            continue
        items.append(
            ActionItem(
                incident_id=incident.incident_id,
                rule_id=WIND_NOT_REPORTED_RULE_ID,
                text=(
                    f"Confirm surface wind at {incident.incident_id} before launching. No "
                    f"sustained figure was reported, so no category wind limit was evaluated "
                    f"for any aircraft assigned here. This plan is NOT evidence that the "
                    f"wind is within limits."
                ),
                severity=Severity.ORDER_REQUIRED,
                citation=Citation(source_id="MODEL_ASSUMPTION", page=""),
            )
        )
    return items


#: An IC commitment the model cannot act on. Not a policy rule -- a statement about this
#: model's own reach, which is why the citation is MODEL_ASSUMPTION rather than the CISRM.
COMMITMENT_WITHOUT_CAPACITY_RULE_ID = "COMMITMENT_WITHOUT_CAPACITY"


def commitments_without_capacity(
    ctx: SolveContext,
) -> tuple[list[HeldAircraft], list[ActionItem]]:
    """No Divert aircraft that cannot deliver to the incident they are committed to.

    FOUND BY AN SME JUDGING SEED 100 BLIND. They wrote "keep AC-009 in place"; scoring said
    the plan disagreed. It had not diverted the aircraft -- it had no representation for it
    at all. SYN-AC-009 is a water-only helicopter under an IC No Divert on a fire requesting
    retardant, so no productive pair exists, no decision variable is created, and the
    `flying + held == 1` commitment has nothing to attach to. The solver correctly blocked it
    from going anywhere else and then said NOTHING: not assigned, not held, no action item.

    A dispatcher reading that plan could not tell the aircraft existed. That is the same
    false-assurance shape as unreported wind reading as wind-compliant, and the answer is the
    same one: the plan says what it cannot do, rather than omitting it.

    Held is the honest state. The aircraft IS committed and IS unavailable to everything
    else -- both already enforced -- and it delivers nothing. `unmet_demand` already carries
    the resulting shortfall. What was missing was the aircraft's own row and the reason.

    Deterministic, not solver-derived: with no variable there is nothing to read a value
    from, so this walks the commitments directly. Both engines call it for that reason.
    """
    held: list[HeldAircraft] = []
    items: list[ActionItem] = []

    for incident in ctx.scenario.incidents:
        for aircraft_id in incident.no_divert_aircraft_ids:
            try:
                state = ctx.state(aircraft_id)
            except KeyError:
                # Not an allocatable aircraft at all. Nothing to say about a commitment to
                # an aircraft this scenario does not offer.
                continue
            if state.current_assignment != incident.incident_id:
                continue
            capacity = ctx.capacity(aircraft_id, incident.incident_id)
            if capacity is not None and capacity.is_productive:
                # A variable exists, so the solver decides flying vs held and `_held`
                # reports it. Reporting it here too would double-count the aircraft.
                continue

            detail = (capacity.detail if capacity is not None else "").strip()
            why = detail or "no productive assignment to this incident could be derived"
            reason = (
                f"{aircraft_id} is under an IC No Divert on {incident.incident_id} and is "
                f"held there, but it cannot fly the mission this incident requests: {why}. "
                f"It is committed, unavailable to every other incident, and delivering "
                f"nothing."
            )
            held.append(
                HeldAircraft(
                    aircraft_id=aircraft_id,
                    incident_id=incident.incident_id,
                    reason=reason,
                    # No supervision rule is blocking this one. Claiming one would be wrong.
                    unmet_rule_ids=(),
                )
            )
            items.append(
                ActionItem(
                    incident_id=incident.incident_id,
                    rule_id=COMMITMENT_WITHOUT_CAPACITY_RULE_ID,
                    text=(
                        f"Resolve the commitment of {aircraft_id} to "
                        f"{incident.incident_id} with the IC. The aircraft is held under "
                        f"No Divert and cannot work this incident as requested: {why}. "
                        f"This plan counts no gallons from it. Either release it, change "
                        f"what the incident is asking for, or confirm it stays committed "
                        f"and unproductive."
                    ),
                    severity=Severity.ORDER_REQUIRED,
                    citation=Citation(source_id="MODEL_ASSUMPTION", page=""),
                )
            )
    return held, items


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
