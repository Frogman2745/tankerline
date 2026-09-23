"""Seeded synthetic scenario generation.

Everything produced here is FABRICATED. No aircraft, base, incident or coordinate
corresponds to anything real, and every record carries SYNTHETIC_SCENARIO provenance so it
cannot be mistaken for operational data. Payload figures are invented to sit inside the
CISRM ICS type bands; they are not any real aircraft's specification.

Coordinates are drawn from a synthetic bounding box. Real base positions come from the FAA
NASR dataset via ``scripts/ingest_faa_apt.py`` and are never recalled from memory.

Demand caps are supplied EXPLICITLY, per incident. The generator is forbidden from
deriving a cap from fire size: there is no defensible basis for that, so a synthetic
scenario must state its own cap and flag it as an assumption.
"""

from __future__ import annotations

import random
from datetime import datetime

from tankerline.domain.aircraft import Aircraft
from tankerline.domain.enums import (
    AircraftCategory,
    AircraftStatus,
    ApprovedAircraftCode,
    AttackPhase,
    DeliverySystem,
    DemandCapSource,
    DemandCapUnit,
    Divertibility,
    ICSType,
    Material,
    MissionCapability,
    PayloadBasis,
    SeatLevel,
    SiteOperationalStatus,
    SiteType,
    SupervisionRole,
    VisibilityCondition,
)
from tankerline.domain.incident import DemandCap, Incident
from tankerline.domain.scenario import LightTimes, Scenario
from tankerline.domain.site import Site
from tankerline.domain.supervision import SupervisionResource

SYNTHETIC = "SYNTHETIC_SCENARIO"

#: A synthetic bounding box. Chosen to give realistic inter-site distances; it denotes no
#: real place.
LAT_RANGE = (34.0, 40.5)
LON_RANGE = (-123.0, -118.5)

BASE_DATE = datetime(2026, 9, 23)


def _point(rng: random.Random) -> tuple[float, float]:
    return (
        round(rng.uniform(*LAT_RANGE), 4),
        round(rng.uniform(*LON_RANGE), 4),
    )


def _light_times(base_site_id: str) -> LightTimes:
    """Official light times for a synthetic base.

    Fabricated, like everything else here. Real scenarios take these from the official
    schedule of the airtanker base nearest the fire.
    """
    return LightTimes(
        base_site_id=base_site_id,
        sunrise=BASE_DATE.replace(hour=6, minute=45),
        start_up=BASE_DATE.replace(hour=7, minute=15),
        cutoff=BASE_DATE.replace(hour=19, minute=0),
        sunset=BASE_DATE.replace(hour=19, minute=20),
        source_ids=(SYNTHETIC,),
    )


def _support_sites(rng: random.Random, count: int) -> list[Site]:
    """Dip sites and helibases.

    Always synthetic, even alongside real bases: CISRM p.107 lists airtanker and reload
    bases only, so there is no public table of dip sites to draw real ones from. Inventing
    them is acceptable because they are flagged; inventing a *base* would not be.
    """
    sites: list[Site] = []

    for index in range(max(2, count // 2)):
        latitude, longitude = _point(rng)
        sites.append(
            Site(
                site_id=f"SYN-DIP-{index:02d}",
                site_name=f"Synthetic Water Dip Site {index:02d}",
                site_type=SiteType.WATER_DIP_SITE,
                latitude=latitude,
                longitude=longitude,
                operational_status=SiteOperationalStatus.OPEN,
                available_materials=(Material.WATER,),
                source_ids=(SYNTHETIC,),
            )
        )

    for index in range(max(1, count // 3)):
        latitude, longitude = _point(rng)
        sites.append(
            Site(
                site_id=f"SYN-HEL-{index:02d}",
                site_name=f"Synthetic Helibase {index:02d}",
                site_type=SiteType.HELIBASE,
                latitude=latitude,
                longitude=longitude,
                operational_status=SiteOperationalStatus.OPEN,
                available_materials=(Material.WATER, Material.FUEL),
                source_ids=(SYNTHETIC,),
            )
        )

    return sites


def _make_sites(rng: random.Random, count: int) -> list[Site]:
    """Airtanker bases, reload bases, dip sites and helibases."""
    sites: list[Site] = []

    for index in range(count):
        latitude, longitude = _point(rng)
        vlat_approved = index % 3 == 0
        codes = [ApprovedAircraftCode.S2, ApprovedAircraftCode.L, ApprovedAircraftCode.S]
        if vlat_approved:
            codes.append(ApprovedAircraftCode.V)
        if index % 2 == 0:
            codes.append(ApprovedAircraftCode.M)

        sites.append(
            Site(
                site_id=f"SYN-ATB-{index:02d}",
                site_name=f"Synthetic Airtanker Base {index:02d}",
                site_type=SiteType.AIRTANKER_BASE,
                latitude=latitude,
                longitude=longitude,
                operational_status=SiteOperationalStatus.OPEN,
                temporary_site=False,
                available_materials=(Material.RETARDANT, Material.WATER, Material.FUEL),
                approved_aircraft_codes=tuple(codes),
                simultaneous_aircraft_capacity=rng.randint(2, 6),
                source_ids=(SYNTHETIC,),
            )
        )

    for index in range(max(2, count // 2)):
        latitude, longitude = _point(rng)
        sites.append(
            Site(
                site_id=f"SYN-DIP-{index:02d}",
                site_name=f"Synthetic Water Dip Site {index:02d}",
                site_type=SiteType.WATER_DIP_SITE,
                latitude=latitude,
                longitude=longitude,
                operational_status=SiteOperationalStatus.OPEN,
                available_materials=(Material.WATER,),
                source_ids=(SYNTHETIC,),
            )
        )

    for index in range(max(1, count // 3)):
        latitude, longitude = _point(rng)
        sites.append(
            Site(
                site_id=f"SYN-HEL-{index:02d}",
                site_name=f"Synthetic Helibase {index:02d}",
                site_type=SiteType.HELIBASE,
                latitude=latitude,
                longitude=longitude,
                operational_status=SiteOperationalStatus.OPEN,
                available_materials=(Material.WATER, Material.FUEL),
                source_ids=(SYNTHETIC,),
            )
        )

    return sites


def _make_aircraft(rng: random.Random, sites: list[Site], count: int) -> list[Aircraft]:
    airtanker_bases = [s for s in sites if s.site_type is SiteType.AIRTANKER_BASE]
    helibases = [s for s in sites if s.site_type is SiteType.HELIBASE] or airtanker_bases
    vlat_bases = [
        s
        for s in sites
        if not s.compatibility_is_unspecified
        and s.approved_aircraft_codes
        and ApprovedAircraftCode.V in s.approved_aircraft_codes
    ]

    aircraft: list[Aircraft] = []
    for index in range(count):
        roll = rng.random()

        if roll < 0.32:
            category = AircraftCategory.MULTI_ENGINE_AIRTANKER
            payload = float(rng.choice([1900, 2400, 3000, 4000]))
            ics = ICSType.TYPE_2 if payload < 3000 else ICSType.TYPE_1
            home = rng.choice(airtanker_bases)
            delivery = DeliverySystem.AIRTANKER_FIXED_TANK
            materials = (Material.RETARDANT,)
            capabilities = (MissionCapability.RETARDANT_DROP,)
            seat_level = None
        elif roll < 0.50:
            category = AircraftCategory.SINGLE_ENGINE_AIRTANKER
            payload = float(rng.choice([600, 800, 1000]))
            ics = ICSType.TYPE_4 if payload < 800 else ICSType.TYPE_3
            home = rng.choice(airtanker_bases)
            delivery = DeliverySystem.AIRTANKER_FIXED_TANK
            materials = (Material.RETARDANT,)
            capabilities = (MissionCapability.RETARDANT_DROP,)
            seat_level = rng.choice([SeatLevel.LEVEL_1, SeatLevel.LEVEL_2])
        elif roll < 0.60 and vlat_bases:
            category = AircraftCategory.VLAT
            payload = float(rng.choice([7000, 9000, 11000]))
            ics = ICSType.TYPE_1
            home = rng.choice(vlat_bases)
            delivery = DeliverySystem.AIRTANKER_FIXED_TANK
            materials = (Material.RETARDANT,)
            capabilities = (MissionCapability.RETARDANT_DROP,)
            seat_level = None
        else:
            category = AircraftCategory.HELICOPTER
            payload = float(rng.choice([300, 360, 700, 1000]))
            ics = None
            home = rng.choice(helibases)
            delivery = rng.choice([DeliverySystem.BUCKET, DeliverySystem.FIXED_TANK_SNORKEL])
            materials = (Material.WATER,)
            capabilities = (MissionCapability.WATER_DROP, MissionCapability.CREW_TRANSPORT)
            seat_level = None

        aircraft.append(
            Aircraft(
                aircraft_id=f"SYN-AC-{index:03d}",
                callsign=f"SYN{index:03d}",
                owning_agency="SYNTHETIC AGENCY",
                aircraft_model=f"Synthetic {category.value.title()} {index:03d}",
                aircraft_category=category,
                ics_type=ics,
                home_base_id=home.site_id,
                current_status=AircraftStatus.AVAILABLE_AT_BASE,
                status_as_of=BASE_DATE.replace(hour=12, minute=30),
                divertibility=Divertibility.DIVERTIBLE,
                remaining_duty_minutes=rng.randint(180, 480),
                is_manned=True,
                ia_rated=rng.random() > 0.15,
                foreign_government=False,
                seat_level=seat_level,
                nominal_payload_gallons=payload,
                payload_basis=PayloadBasis.ASSUMED,
                delivery_system=delivery,
                supported_materials=materials,
                mission_capabilities=capabilities,
                cruise_speed_knots=None,
                night_capable=False,
                supervision_roles=(),
                endorsements=(),
                source_ids=(SYNTHETIC,),
                assumption_flags=("SYNTHETIC_AIRCRAFT_SPECIFICATION",),
            )
        )

    return aircraft


def _make_supervision(
    rng: random.Random, sites: list[Site], count: int
) -> list[SupervisionResource]:
    bases = [s for s in sites if s.site_type is SiteType.AIRTANKER_BASE]
    resources: list[SupervisionResource] = []

    for index in range(count):
        role = [SupervisionRole.ATGS, SupervisionRole.LEAD, SupervisionRole.ASM][index % 3]
        endorsements: list[str] = []
        if role in {SupervisionRole.LEAD, SupervisionRole.ASM}:
            endorsements = ["VLAT_LEAD", "MAFFS_LEAD"]

        resources.append(
            SupervisionResource(
                supervision_resource_id=f"SYN-SUP-{index:02d}",
                supervision_role=role,
                current_location_id=rng.choice(bases).site_id,
                available_at=BASE_DATE.replace(hour=13, minute=0),
                endorsements=tuple(endorsements),
                source_ids=(SYNTHETIC,),
            )
        )

    return resources


def _make_incidents(rng: random.Random, count: int) -> list[Incident]:
    incidents: list[Incident] = []
    for index in range(count):
        latitude, longitude = _point(rng)
        wants_retardant = rng.random() > 0.35
        missions = (
            (MissionCapability.RETARDANT_DROP,)
            if wants_retardant
            else (MissionCapability.WATER_DROP,)
        )

        # An EXPLICIT, documented cap. Never derived from acreage or incident level.
        cap = DemandCap(
            value=float(rng.choice([4000, 8000, 12000, 20000])),
            unit=DemandCapUnit.GALLONS,
            source=DemandCapSource.SYNTHETIC_SCENARIO,
            is_assumption=True,
            source_ids=(SYNTHETIC,),
            assumption_flags=("SYNTHETIC_DEMAND_CAP",),
        )

        incidents.append(
            Incident(
                incident_id=f"SYN-INC-{index:02d}",
                incident_name=f"Synthetic Incident {index:02d}",
                latitude=latitude,
                longitude=longitude,
                jurisdiction="SYNTHETIC JURISDICTION",
                incident_priority=rng.randint(1, 4),
                attack_phase=AttackPhase.INITIAL_ATTACK,
                requested_missions=missions,
                explicit_scenario_cap=cap,
                congested_or_wui=rng.random() > 0.7,
                visibility_condition=(
                    VisibilityCondition.MARGINAL
                    if rng.random() > 0.85
                    else VisibilityCondition.GOOD
                ),
                turbulence_or_weather_complexity=rng.random() > 0.9,
                night_ops_authorized=False,
                supervision_requested_by=((SupervisionRole.ATGS,) if rng.random() > 0.85 else ()),
                status_as_of=BASE_DATE.replace(hour=12, minute=45),
                source_ids=(SYNTHETIC,),
            )
        )

    return incidents


def generate_scenario(
    seed: int,
    *,
    incident_count: int | None = None,
    aircraft_count: int | None = None,
    site_count: int | None = None,
    supervision_count: int | None = None,
    evaluation_window_minutes: int = 240,
    use_real_bases: bool = False,
) -> Scenario:
    """Build one reproducible synthetic scenario.

    The same seed always produces exactly the same scenario.

    With ``use_real_bases``, airtanker and reload bases come from CISRM p.107 positioned
    by FAA NASR coordinates, while incidents, aircraft and supervision stay fabricated.
    The scenario's ``default_field_source`` remains SYNTHETIC_SCENARIO and the real sites
    carry per-record source overrides -- which is exactly what the provenance design is
    for, and what stops a mixed scenario from claiming more authority than it has.
    """
    rng = random.Random(seed)

    site_count = site_count if site_count is not None else rng.randint(3, 6)
    incident_count = incident_count if incident_count is not None else rng.randint(2, 6)
    aircraft_count = aircraft_count if aircraft_count is not None else rng.randint(5, 14)
    supervision_count = supervision_count if supervision_count is not None else rng.randint(2, 5)

    if use_real_bases:
        from tankerline.sites import load_cisrm_sites

        sites = [s for s in load_cisrm_sites() if s.has_coordinates]
        sites += _support_sites(rng, site_count)
    else:
        sites = _make_sites(rng, site_count)

    aircraft = _make_aircraft(rng, sites, aircraft_count)
    supervision = _make_supervision(rng, sites, supervision_count)
    incidents = _make_incidents(rng, incident_count)

    light_times = tuple(
        _light_times(site.site_id)
        for site in sites
        if site.site_type in {SiteType.AIRTANKER_BASE, SiteType.AIRTANKER_RELOAD_BASE}
    )

    return Scenario(
        scenario_id=f"{'REALBASE' if use_real_bases else 'SYN'}-{seed:06d}",
        decision_time=BASE_DATE.replace(hour=13, minute=0),
        evaluation_window_minutes=evaluation_window_minutes,
        supervision_constraints_enabled=True,
        allow_policy_relaxation=False,
        incidents=tuple(incidents),
        aircraft=tuple(aircraft),
        sites=tuple(sites),
        supervision_resources=tuple(supervision),
        official_light_times=light_times,
        default_field_source=SYNTHETIC,
        assumptions=(
            "All data is fabricated. No aircraft, base, incident or coordinate is real.",
            "Payload figures are invented to sit inside the CISRM ICS type bands.",
            "Official light times are fabricated, not taken from any published schedule.",
            "Demand caps are explicit synthetic values, never derived from fire size.",
        ),
        source_ids=(SYNTHETIC,),
    )


def generate_many(count: int, *, start_seed: int = 0) -> list[Scenario]:
    """A reproducible batch of scenarios."""
    return [generate_scenario(start_seed + i) for i in range(count)]
