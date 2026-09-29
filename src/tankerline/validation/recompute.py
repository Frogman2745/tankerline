"""Independent re-derivation of capacity and refill routing.

This is a DELIBERATE SECOND IMPLEMENTATION of what ``tankerline.capacity`` and
``tankerline.routing`` compute. It shares no code with them, and a test enforces that by
walking this package's import graph.

The duplication is the point. A validator that imported the solver's own capacity function
could only confirm the solver had applied its own arithmetic consistently -- it could never
catch the arithmetic being wrong. Two implementations that agree are evidence; one
implementation checked against itself is not.

Written plainly on purpose: straightforward loops, no shared helpers, no cleverness. The
reference implementation optimises for the solver's needs; this one optimises for being
obviously correct on inspection.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from tankerline.config.parameters import OpsParameters
from tankerline.domain.aircraft import Aircraft
from tankerline.domain.enums import (
    AircraftCategory,
    ApprovedAircraftCode,
    DeliverySystem,
    Material,
    MissionCapability,
    SiteOperationalStatus,
    SiteType,
    WingType,
    wing_type_of,
)
from tankerline.domain.incident import Incident
from tankerline.domain.site import Site
from tankerline.geo import haversine_nm
from tankerline.timeline import IncidentLightWindow


@dataclass(frozen=True, slots=True)
class RecomputedCapacity:
    """What the validator independently believes an aircraft could deliver."""

    reachable: bool
    distance_nm: float
    refill_site_id: str | None
    refill_compatibility_unknown: bool
    material: Material | None
    first_arrival_at: datetime | None
    cycle_minutes: float
    sorties: int
    gallons: float
    first_sortie_minutes: float
    effective_end: datetime | None
    problem: str = ""


def _distance(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
    params: OpsParameters,
    wing: WingType,
) -> float:
    """Re-derived here rather than calling geo.distance_nm, deliberately.

    The validator is a second opinion or it is nothing. Sharing the routing arithmetic
    with the solver would make agreement on it automatic.
    """
    return haversine_nm(
        lat1, lon1, lat2, lon2, earth_radius_nm=params.earth_radius_nm
    ) * params.route_factor(wing)


def _material_for(aircraft: Aircraft, incident: Incident) -> Material | None:
    """What this aircraft would deliver here."""
    can_retardant = (
        Material.RETARDANT in aircraft.supported_materials
        and MissionCapability.RETARDANT_DROP in aircraft.mission_capabilities
    )
    can_water = (
        Material.WATER in aircraft.supported_materials
        and MissionCapability.WATER_DROP in aircraft.mission_capabilities
    )
    wants_retardant = MissionCapability.RETARDANT_DROP in incident.requested_missions
    wants_water = MissionCapability.WATER_DROP in incident.requested_missions

    if wants_retardant and can_retardant:
        return Material.RETARDANT
    if wants_water and can_water:
        return Material.WATER

    # An aircraft that cannot make a requested drop has nothing useful to deliver here.
    if wants_retardant or wants_water:
        return None

    if can_retardant:
        return Material.RETARDANT
    if can_water:
        return Material.WATER
    return None


def _site_types_for(aircraft: Aircraft, material: Material) -> set[SiteType]:
    """Where this aircraft may take on this material."""
    fixed_wing = {
        AircraftCategory.MULTI_ENGINE_AIRTANKER,
        AircraftCategory.SINGLE_ENGINE_AIRTANKER,
        AircraftCategory.VLAT,
        AircraftCategory.MAFFS,
    }
    if aircraft.aircraft_category in fixed_wing:
        return {SiteType.AIRTANKER_BASE, SiteType.AIRTANKER_RELOAD_BASE}

    if aircraft.aircraft_category is not AircraftCategory.HELICOPTER:
        return set()

    if material is Material.RETARDANT:
        # A prepared retardant source. A water dip site is never sufficient.
        return {
            SiteType.AIRTANKER_BASE,
            SiteType.AIRTANKER_RELOAD_BASE,
            SiteType.RETARDANT_RELOAD_SITE,
            SiteType.MOBILE_RETARDANT_BASE,
        }

    if aircraft.delivery_system in {DeliverySystem.BUCKET, DeliverySystem.FIXED_TANK_SNORKEL}:
        return {SiteType.WATER_DIP_SITE, SiteType.PORTABLE_WATER_TANK}

    if aircraft.delivery_system is DeliverySystem.FIXED_TANK_GROUND_FILL:
        return {
            SiteType.HELIBASE,
            SiteType.HELITACK_BASE,
            SiteType.RETARDANT_RELOAD_SITE,
            SiteType.MOBILE_RETARDANT_BASE,
            SiteType.PORTABLE_WATER_TANK,
        }

    return set()


def _codes_admit(aircraft: Aircraft, site: Site) -> bool:
    """Whether a base's approved-aircraft codes admit this aircraft."""
    if site.approved_aircraft_codes is None:
        return True
    if site.compatibility_is_unspecified:
        return False

    approved = set(site.approved_aircraft_codes)
    category = aircraft.aircraft_category

    if category is AircraftCategory.VLAT:
        # CA_CISRM_2026 p.91, p.107: a VLAT reloads only where VLAT is approved.
        return ApprovedAircraftCode.V in approved
    if category is AircraftCategory.MAFFS:
        return ApprovedAircraftCode.M in approved
    if category is AircraftCategory.SINGLE_ENGINE_AIRTANKER:
        return ApprovedAircraftCode.S in approved
    if category is AircraftCategory.MULTI_ENGINE_AIRTANKER:
        return ApprovedAircraftCode.L in approved or ApprovedAircraftCode.S2 in approved
    return True


def find_refill_site(
    aircraft: Aircraft,
    incident: Incident,
    sites: tuple[Site, ...],
    params: OpsParameters,
    at: datetime | None = None,
) -> tuple[Site | None, float, bool, Material | None]:
    """Nearest usable refill site, its distance, whether any candidate was unknown."""
    material = _material_for(aircraft, incident)
    if material is None:
        return None, 0.0, False, None

    allowed = _site_types_for(aircraft, material)
    best_site: Site | None = None
    best_distance = float("inf")
    saw_unknown = False

    for site in sites:
        if site.site_type not in allowed:
            continue
        if site.latitude is None or site.longitude is None:
            continue
        if site.operational_status is SiteOperationalStatus.CLOSED:
            continue
        if material not in site.available_materials:
            continue
        if site.availability_windows and at is not None:
            windows = [w for w in site.availability_windows if material in w.materials]
            if windows and not any(w.start <= at <= w.end for w in windows):
                continue
        if site.compatibility_is_unspecified:
            saw_unknown = True
            continue
        if not _codes_admit(aircraft, site):
            continue

        d = _distance(
            incident.latitude,
            incident.longitude,
            site.latitude,
            site.longitude,
            params,
            wing_type_of(aircraft.aircraft_category),
        )
        if d < best_distance:
            best_distance = d
            best_site = site

    if best_site is None:
        return None, 0.0, saw_unknown, material
    return best_site, best_distance, saw_unknown, material


def recompute_capacity(
    aircraft: Aircraft,
    origin: tuple[float, float],
    available_at: datetime,
    remaining_duty_minutes: int,
    incident: Incident,
    sites: tuple[Site, ...],
    light: IncidentLightWindow,
    window_end: datetime,
    params: OpsParameters,
) -> RecomputedCapacity:
    """Independently derive what this aircraft could deliver to this incident."""
    category = aircraft.aircraft_category

    def nothing(problem: str, *, reachable: bool = True, distance: float = 0.0):
        return RecomputedCapacity(
            reachable=reachable,
            distance_nm=distance,
            refill_site_id=None,
            refill_compatibility_unknown=False,
            material=None,
            first_arrival_at=None,
            cycle_minutes=0.0,
            sorties=0,
            gallons=0.0,
            first_sortie_minutes=0.0,
            effective_end=None,
            problem=problem,
        )

    # Night operations are a separate branch (CA_CISRM_2026 p.97). An aircraft that may not
    # legally fly this incident delivers nothing to it, so its capacity here is zero rather
    # than "whatever the daylight arithmetic would have given".
    if incident.night_ops_authorized:
        if not aircraft.night_capable:
            return nothing(f"{aircraft.aircraft_id} is not night capable")
        if MissionCapability.NIGHT_OPERATIONS not in aircraft.mission_capabilities:
            return nothing(f"{aircraft.aircraft_id} lacks the NIGHT_OPERATIONS capability")

    # Wind, re-derived here rather than read from the solver's capacity object. An
    # aircraft that may not fly this wind delivers nothing, so its capacity is zero rather
    # than whatever the timing arithmetic would otherwise produce.
    #
    # No reported figure is a REFUSAL for new capacity and a PASS for an aircraft already
    # committed to this incident. Stated from the rule rather than copied from
    # capacity.py: an optimizer must not read the absence of an observation as permission
    # to launch, but nor should it ground a crew already overhead for want of a report
    # they are in the best position to make -- the crew is there, observing the conditions
    # the model has no figure for. Endorsed by the SME 2026-09-29 as seed 109 judgment 3;
    # the supporting rationale was relayed by them, not written by them.
    if incident.sustained_wind_knots is None:
        if aircraft.assigned_incident_id != incident.incident_id:
            return nothing(
                f"no sustained wind reported for {incident.incident_id} and "
                f"{aircraft.aircraft_id} is not already committed there"
            )
    else:
        wind_limit = params.max_wind_knots(category)
        if incident.sustained_wind_knots > wind_limit:
            return nothing(
                f"{incident.sustained_wind_knots:.0f} kt sustained exceeds the "
                f"{wind_limit:.0f} kt limit for {category.value}"
            )

    distance = _distance(
        origin[0],
        origin[1],
        incident.latitude,
        incident.longitude,
        params,
        wing_type_of(category),
    )
    radius = params.max_response_radius_nm(category)
    if distance > radius:
        return RecomputedCapacity(
            reachable=False,
            distance_nm=distance,
            refill_site_id=None,
            refill_compatibility_unknown=False,
            material=None,
            first_arrival_at=None,
            cycle_minutes=0.0,
            sorties=0,
            gallons=0.0,
            first_sortie_minutes=0.0,
            effective_end=None,
            problem=f"{distance:.0f} nm exceeds the {radius:.0f} nm radius for {category.value}",
        )

    site, refill_distance, unknown, material = find_refill_site(
        aircraft, incident, sites, params, available_at
    )
    if site is None:
        return RecomputedCapacity(
            reachable=True,
            distance_nm=distance,
            refill_site_id=None,
            refill_compatibility_unknown=unknown,
            material=material,
            first_arrival_at=None,
            cycle_minutes=0.0,
            sorties=0,
            gallons=0.0,
            first_sortie_minutes=0.0,
            effective_end=None,
            problem=(
                "no compatible refill site"
                if not unknown
                else "the only candidate refill sites have unknown compatibility in the source"
            ),
        )

    # Independently: the validator refuses an invented speed too. A category average
    # here would make the two engines agree on a number neither of them was given.
    if aircraft.cruise_speed_knots is None or aircraft.cruise_speed_knots <= 0:
        return nothing(f"{aircraft.aircraft_id} has no cruise_speed_knots")
    speed = float(aircraft.cruise_speed_knots)
    minutes_to_fire = (distance / speed) * 60.0
    minutes_to_refill = (refill_distance / speed) * 60.0
    mobilization = params.mobilization_minutes(category)

    departure = available_at if incident.night_ops_authorized else max(available_at, light.start_up)
    first_arrival = departure + timedelta(minutes=mobilization + minutes_to_fire)

    cycle = (
        minutes_to_refill * 2
        + params.reload_minutes(aircraft, site)
        + params.turnaround_minutes(category)
    )
    if cycle <= 0:
        cycle = params.turnaround_minutes(category) or 1.0

    ends = [window_end]
    if not incident.night_ops_authorized:
        ends.append(light.cutoff)
    if category is AircraftCategory.SINGLE_ENGINE_AIRTANKER:
        ends.append(light.sunset + timedelta(minutes=params.seat_sunset_grace_minutes))
    ends.append(departure + timedelta(minutes=remaining_duty_minutes))
    if aircraft.endurance_minutes:
        ends.append(departure + timedelta(minutes=aircraft.endurance_minutes))
    effective_end = min(ends)

    first_sortie = mobilization + minutes_to_fire + minutes_to_refill

    # DUTY GATE, re-derived. An aircraft whose crew cannot complete even the first sortie
    # delivers nothing, so its capacity is zero rather than whatever the timing arithmetic
    # would otherwise give. This was computed here and then not acted on: the solver
    # rejected such pairs while the validator returned one sortie, and the two only
    # disagreed once the return-leg correction pushed a first sortie past a duty limit.
    # A quantity computed and ignored is a disagreement waiting for the numbers to move.
    duty_forbids_first_sortie = first_sortie > remaining_duty_minutes

    # THE RETURN LEG, re-derived here rather than taken from the solver's capacity. The
    # aircraft must be wheels down by effective_end, so the last drop has to fall a full
    # leg home before it. Recomputed independently -- including which base it recovers to
    # -- because a validator that shares this arithmetic agrees by construction.
    recovery = _recovery_leg_minutes(aircraft, incident, sites, params, speed)
    if recovery is None:
        return nothing(f"{aircraft.aircraft_id} has nowhere to land after its last drop")
    latest_last_drop = effective_end - timedelta(minutes=recovery)

    if duty_forbids_first_sortie or first_arrival > latest_last_drop:
        # Zero SORTIES, but first_sortie_minutes is still reported. validate_plan compares
        # that figure against remaining duty to raise INSUFFICIENT_DUTY_FOR_FIRST_SORTIE,
        # and an early return here blanked it -- silencing the very violation this gate
        # exists to agree with. Zeroing the count and keeping the evidence is the whole
        # distinction.
        sorties = 0
        available_minutes = 0.0
    else:
        available_minutes = (latest_last_drop - first_arrival).total_seconds() / 60.0
        sorties = 1 + int(available_minutes // cycle)

    return RecomputedCapacity(
        reachable=True,
        distance_nm=distance,
        refill_site_id=site.site_id,
        refill_compatibility_unknown=unknown,
        material=material,
        first_arrival_at=first_arrival,
        cycle_minutes=cycle,
        sorties=sorties,
        gallons=sorties * aircraft.payload_gallons,
        first_sortie_minutes=first_sortie,
        effective_end=effective_end,
    )


def _recovery_leg_minutes(
    aircraft: Aircraft,
    incident: Incident,
    sites: tuple[Site, ...],
    params: OpsParameters,
    speed_knots: float,
) -> float | None:
    """Minutes from the incident to wherever this aircraft lands, or None if nowhere.

    Deliberately NOT a call to routing.recovery_site. The validator re-derives the whole
    decision -- which bases are candidates, whether the home base is admissible, whether
    the detour is too far -- so that agreement with the solver is a finding rather than a
    consequence of shared code.
    """
    wing = wing_type_of(aircraft.aircraft_category)
    landing_types = {
        SiteType.AIRTANKER_BASE,
        SiteType.AIRTANKER_RELOAD_BASE,
        SiteType.HOME_BASE,
        SiteType.HELIBASE,
        SiteType.HELITACK_BASE,
    }
    usable = [
        site
        for site in sites
        if site.site_type in landing_types
        and site.has_coordinates
        and site.operational_status is not SiteOperationalStatus.CLOSED
        and _codes_admit(aircraft, site)
    ]
    if not usable:
        return None

    def leg(site: Site) -> float:
        return _distance(
            incident.latitude, incident.longitude, site.latitude, site.longitude, params, wing
        )

    nearest_nm = min(leg(site) for site in usable)

    if params.home_base_recovery_preferred(aircraft.aircraft_category):
        home = next((s for s in usable if s.site_id == aircraft.home_base_id), None)
        if home is not None:
            home_nm = leg(home)
            if home_nm - nearest_nm <= params.max_home_base_detour_nm:
                return (home_nm / speed_knots) * 60.0

    return (nearest_nm / speed_knots) * 60.0
