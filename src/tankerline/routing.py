"""Where an aircraft may refill, and which site is nearest among those.

Implements the site-routing rules. The rule that does the most work in practice is the
VLAT restriction (CA_CISRM_2026 p.91, p.107): a VLAT reloads only at a base approved for
VLAT, which in California means San Bernardino, Santa Maria or McClellan. A VLAT sent to a
fire far from those three spends most of the evaluation window in transit, and the
objective sees that as reduced deliverable capacity rather than as an error.

One case deserves its own vocabulary. Bishop's approved-aircraft cell is BLANK in the
source table. That is not an empty approved set: reading it as "nothing approved" invents
a restriction, and reading it as "everything approved" invents a permission. Routing
returns COMPATIBILITY_UNKNOWN and the site is not used, but the reason travels with the
result so the gap is visible rather than silently absorbed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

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
    wing_type_of,
)
from tankerline.domain.incident import Incident
from tankerline.domain.site import Site
from tankerline.geo import distance_nm

#: Site types that can supply water to a dipping or snorkelling helicopter.
DIP_SITE_TYPES = frozenset({SiteType.WATER_DIP_SITE, SiteType.PORTABLE_WATER_TANK})

#: Site types that can supply retardant.
RETARDANT_SITE_TYPES = frozenset(
    {
        SiteType.AIRTANKER_BASE,
        SiteType.AIRTANKER_RELOAD_BASE,
        SiteType.RETARDANT_RELOAD_SITE,
        SiteType.MOBILE_RETARDANT_BASE,
    }
)

#: Site types a helicopter may use for a ground fill.
GROUND_FILL_SITE_TYPES = frozenset(
    {
        SiteType.HELIBASE,
        SiteType.HELITACK_BASE,
        SiteType.RETARDANT_RELOAD_SITE,
        SiteType.MOBILE_RETARDANT_BASE,
        SiteType.PORTABLE_WATER_TANK,
    }
)

#: Airtanker categories that reload at approved airtanker or reload bases.
FIXED_WING_TANKERS = frozenset(
    {
        AircraftCategory.MULTI_ENGINE_AIRTANKER,
        AircraftCategory.SINGLE_ENGINE_AIRTANKER,
        AircraftCategory.VLAT,
        AircraftCategory.MAFFS,
    }
)

#: Which approved-aircraft code a category needs at a base.
CATEGORY_REQUIRED_CODES: dict[AircraftCategory, frozenset[ApprovedAircraftCode]] = {
    AircraftCategory.VLAT: frozenset({ApprovedAircraftCode.V}),
    AircraftCategory.MAFFS: frozenset({ApprovedAircraftCode.M}),
    AircraftCategory.SINGLE_ENGINE_AIRTANKER: frozenset({ApprovedAircraftCode.S}),
    AircraftCategory.MULTI_ENGINE_AIRTANKER: frozenset(
        {ApprovedAircraftCode.L, ApprovedAircraftCode.S2}
    ),
}


class RoutingOutcome(StrEnum):
    OK = "OK"
    NO_COMPATIBLE_SITE = "NO_COMPATIBLE_SITE"
    COMPATIBILITY_UNKNOWN = "COMPATIBILITY_UNKNOWN"
    NO_MATERIAL_MATCH = "NO_MATERIAL_MATCH"


@dataclass(frozen=True, slots=True)
class RefillOption:
    """The refill site selected for one aircraft working one incident."""

    outcome: RoutingOutcome
    site: Site | None
    distance_from_incident_nm: float
    material: Material | None
    reason: str
    #: Sites rejected only because the source left their compatibility blank.
    unknown_compatibility_site_ids: tuple[str, ...] = ()

    @property
    def is_usable(self) -> bool:
        return self.outcome is RoutingOutcome.OK and self.site is not None


def primary_material(aircraft: Aircraft, incident: Incident) -> Material | None:
    """The material this aircraft would deliver to this incident.

    Retardant is preferred when the incident asks for it and the aircraft can carry it;
    otherwise water. An aircraft that can deliver neither has no business being assigned.
    """
    wants_retardant = MissionCapability.RETARDANT_DROP in incident.requested_missions
    can_retardant = (
        Material.RETARDANT in aircraft.supported_materials
        and MissionCapability.RETARDANT_DROP in aircraft.mission_capabilities
    )
    if wants_retardant and can_retardant:
        return Material.RETARDANT

    wants_water = MissionCapability.WATER_DROP in incident.requested_missions
    can_water = (
        Material.WATER in aircraft.supported_materials
        and MissionCapability.WATER_DROP in aircraft.mission_capabilities
    )
    if wants_water and can_water:
        return Material.WATER

    # No fallback when the incident asked for a drop this aircraft cannot make. Sending a
    # water-only helicopter to a retardant-only request delivers nothing the incident
    # wants, so the pair is not merely lower-value -- it is not a usable assignment.
    if wants_retardant or wants_water:
        return None

    # The incident requested no drop mission at all, so anything it can carry applies.
    if can_retardant:
        return Material.RETARDANT
    if can_water:
        return Material.WATER
    return None


#: Where an aircraft may land to recover. A dip site is not a landing site.
RECOVERY_SITE_TYPES = frozenset(
    {
        SiteType.AIRTANKER_BASE,
        SiteType.AIRTANKER_RELOAD_BASE,
        SiteType.HOME_BASE,
        SiteType.HELIBASE,
        SiteType.HELITACK_BASE,
    }
)


def candidate_site_types(aircraft: Aircraft, material: Material) -> frozenset[SiteType]:
    """Site types this aircraft may use to take on ``material``.

    A helibase is not automatically a water or retardant source, and a water dip site is
    never sufficient for a retardant-capable helicopter -- retardant needs a prepared
    source.
    """
    if aircraft.aircraft_category in FIXED_WING_TANKERS:
        return frozenset({SiteType.AIRTANKER_BASE, SiteType.AIRTANKER_RELOAD_BASE})

    if aircraft.aircraft_category is not AircraftCategory.HELICOPTER:
        return frozenset()

    if material is Material.RETARDANT:
        return RETARDANT_SITE_TYPES

    match aircraft.delivery_system:
        case DeliverySystem.BUCKET:
            return DIP_SITE_TYPES
        case DeliverySystem.FIXED_TANK_SNORKEL:
            return DIP_SITE_TYPES
        case DeliverySystem.FIXED_TANK_GROUND_FILL:
            return GROUND_FILL_SITE_TYPES
        case _:
            return frozenset()


def site_admits(aircraft: Aircraft, site: Site) -> tuple[bool, str]:
    """Whether a site's approved-aircraft codes admit this aircraft, and why."""
    if site.compatibility_is_unspecified:
        return False, (
            f"{site.site_id} has a blank approved-aircraft cell in the source; "
            "compatibility is unknown rather than absent"
        )

    if site.approved_aircraft_codes is None:
        # Not an airtanker or reload base; codes do not apply.
        return True, "approved-aircraft codes do not apply to this site type"

    required = CATEGORY_REQUIRED_CODES.get(aircraft.aircraft_category)
    if required is None:
        return True, "category carries no approved-code requirement"

    approved = set(site.approved_aircraft_codes)
    if required & approved:
        return True, f"{site.site_id} is approved for {aircraft.aircraft_category.value}"

    return False, (
        f"{site.site_id} is approved for "
        f"{sorted(c.value for c in approved)} and does not admit "
        f"{aircraft.aircraft_category.value}"
    )


def nearest_refill_site(
    aircraft: Aircraft,
    incident: Incident,
    sites: tuple[Site, ...],
    params: OpsParameters,
    *,
    at: datetime | None = None,
) -> RefillOption:
    """The nearest site this aircraft may use to refill while working this incident."""
    material = primary_material(aircraft, incident)
    if material is None:
        carried = sorted(m.value for m in aircraft.supported_materials)
        return RefillOption(
            outcome=RoutingOutcome.NO_MATERIAL_MATCH,
            site=None,
            distance_from_incident_nm=0.0,
            material=None,
            reason=(
                f"{aircraft.aircraft_id} supports {carried} and cannot deliver what "
                f"{incident.incident_id} requests"
            ),
        )

    allowed_types = candidate_site_types(aircraft, material)
    unknown: list[str] = []
    usable: list[tuple[Site, float]] = []

    for site in sites:
        if site.site_type not in allowed_types:
            continue
        if not site.has_coordinates:
            continue
        if site.operational_status is SiteOperationalStatus.CLOSED:
            continue
        if not site.supplies(material, at):
            continue

        admitted, _why = site_admits(aircraft, site)
        if site.compatibility_is_unspecified:
            unknown.append(site.site_id)
            continue
        if not admitted:
            continue

        usable.append(
            (
                site,
                distance_nm(
                    (incident.latitude, incident.longitude),
                    (site.latitude, site.longitude),  # type: ignore[arg-type]
                    params,
                    wing_type_of(aircraft.aircraft_category),
                ),
            )
        )

    if not usable:
        outcome = (
            RoutingOutcome.COMPATIBILITY_UNKNOWN if unknown else RoutingOutcome.NO_COMPATIBLE_SITE
        )
        reason = (
            f"no site admits {aircraft.aircraft_id} for {material.value}; "
            f"{len(unknown)} candidate(s) rejected only because the source left their "
            "compatibility blank"
            if unknown
            else f"no site admits {aircraft.aircraft_id} for {material.value}"
        )
        return RefillOption(
            outcome=outcome,
            site=None,
            distance_from_incident_nm=0.0,
            material=material,
            reason=reason,
            unknown_compatibility_site_ids=tuple(unknown),
        )

    site, distance = min(usable, key=lambda pair: pair[1])
    return RefillOption(
        outcome=RoutingOutcome.OK,
        site=site,
        distance_from_incident_nm=distance,
        material=material,
        reason=f"nearest site admitting {aircraft.aircraft_category.value} for {material.value}",
        unknown_compatibility_site_ids=tuple(unknown),
    )


@dataclass(frozen=True)
class Recovery:
    """Where an aircraft lands after its last drop, and how far that is."""

    site: Site | None
    distance_nm: float
    reason: str

    @property
    def is_resolvable(self) -> bool:
        return self.site is not None


def recovery_site(
    aircraft: Aircraft,
    incident: Incident,
    sites: tuple[Site, ...],
    params: OpsParameters,
    at: datetime | None = None,
) -> Recovery:
    """Where this aircraft recovers after working this incident.

    SME answers 2026-09-25, and they differ by aircraft type:

        general -- "usually homebase or nearest compatible if issues or not near main fire"
        SEATs   -- "SEAT recovers to nearest compatible base"

    So a SEAT takes the nearest compatible base outright, and everything else prefers its
    home base unless that base is unavailable, incompatible, or too far.

    This exists because the model previously had no concept of an aircraft going home, so
    every time-of-day limit was enforced against the last drop rather than the landing --
    scoring as legal a plan whose aircraft was still airborne well past the cutoff.

    A recovery that cannot be resolved is NOT silently treated as zero distance. The
    caller must decide what an aircraft with nowhere to land means; pretending it lands
    instantly is how the original defect worked.
    """
    candidates = [
        site
        for site in sites
        if site.site_type in RECOVERY_SITE_TYPES
        and site.has_coordinates
        and site.operational_status is not SiteOperationalStatus.CLOSED
        and site_admits(aircraft, site)[0]
    ]
    if not candidates:
        return Recovery(None, 0.0, f"no open compatible base admits {aircraft.aircraft_id}")

    here = (incident.latitude, incident.longitude)
    wing = wing_type_of(aircraft.aircraft_category)

    def leg(site: Site) -> float:
        return distance_nm(here, (site.latitude, site.longitude), params, wing)

    nearest = min(candidates, key=leg)
    nearest_nm = leg(nearest)

    if not params.home_base_recovery_preferred(aircraft.aircraft_category):
        return Recovery(nearest, nearest_nm, "nearest compatible base")

    home = next((s for s in candidates if s.site_id == aircraft.home_base_id), None)
    if home is None:
        return Recovery(
            nearest,
            nearest_nm,
            f"home base {aircraft.home_base_id} is unavailable or does not admit this "
            f"aircraft; nearest compatible base used",
        )

    home_nm = leg(home)
    detour = home_nm - nearest_nm
    if detour > params.max_home_base_detour_nm:
        return Recovery(
            nearest,
            nearest_nm,
            f"home base {home.site_id} is {detour:.0f} nm further than the nearest "
            f"compatible base, beyond the {params.max_home_base_detour_nm:.0f} nm "
            f"threshold; nearest used",
        )

    return Recovery(home, home_nm, f"home base {home.site_id}")
