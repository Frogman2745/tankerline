"""A fixed scenario for parsing evaluation.

Held stable so the labeled examples in ``evals/data/nl_constraints.jsonl`` keep meaning
what they meant when they were written. Changing an identifier here invalidates the
labels, so a test asserts the vocabulary has not drifted.

Fabricated like everything else in the generator, but with realistic callsigns, because
how a dispatcher refers to an aircraft is precisely what the parser has to handle. Two
airtankers deliberately share a model designation, so "the S-2T" is genuinely ambiguous
and the parser has something real to refuse.
"""

from __future__ import annotations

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
    SeatLevel,
    SiteOperationalStatus,
    SiteType,
    SupervisionRole,
)
from tankerline.domain.incident import DemandCap, Incident
from tankerline.domain.scenario import LightTimes, Scenario
from tankerline.domain.site import Site
from tankerline.domain.supervision import SupervisionResource

SYNTHETIC = "SYNTHETIC_SCENARIO"
EVAL_DATE = datetime(2026, 9, 23)
DECISION_TIME = EVAL_DATE.replace(hour=13, minute=0)


#: Cruise speeds for the fixture fleet. The model has no category fallback -- a record
#: without its own speed is a validation error -- so fixtures must carry one like any
#: other aircraft record.
_FIXTURE_CRUISE = {
    AircraftCategory.HELICOPTER: 120,
    AircraftCategory.MULTI_ENGINE_AIRTANKER: 300,
    AircraftCategory.SINGLE_ENGINE_AIRTANKER: 150,
    AircraftCategory.VLAT: 440,
    AircraftCategory.MAFFS: 300,
    AircraftCategory.WATER_SCOOPER: 200,
    AircraftCategory.AIR_TACTICAL: 180,
    AircraftCategory.LEAD_PLANE: 200,
    AircraftCategory.ASM: 200,
}


def _site(site_id: str, name: str, lat: float, lon: float, codes) -> Site:
    return Site(
        site_id=site_id,
        site_name=name,
        site_type=SiteType.AIRTANKER_BASE,
        latitude=lat,
        longitude=lon,
        operational_status=SiteOperationalStatus.OPEN,
        available_materials=(Material.RETARDANT, Material.WATER, Material.FUEL),
        approved_aircraft_codes=codes,
        source_ids=(SYNTHETIC,),
    )


def _cap(gallons: float) -> DemandCap:
    return DemandCap(
        value=gallons,
        unit=DemandCapUnit.GALLONS,
        source=DemandCapSource.SYNTHETIC_SCENARIO,
        is_assumption=True,
        source_ids=(SYNTHETIC,),
        assumption_flags=("SYNTHETIC_DEMAND_CAP",),
    )


def _incident(incident_id: str, name: str, lat: float, lon: float, priority: int) -> Incident:
    return Incident(
        incident_id=incident_id,
        incident_name=name,
        latitude=lat,
        longitude=lon,
        jurisdiction="SYNTHETIC JURISDICTION",
        incident_priority=priority,
        attack_phase=AttackPhase.INITIAL_ATTACK,
        requested_missions=(MissionCapability.RETARDANT_DROP, MissionCapability.WATER_DROP),
        explicit_scenario_cap=_cap(12000),
        # A reported, well-within-limits wind. This fixture exists to exercise PARSING --
        # prose in, a different plan out -- and it left wind unset until unreported wind
        # stopped being a pass for new capacity, at which point the fixture produced an
        # empty plan and the parser tests failed for a reason that had nothing to do with
        # parsing. A figure here keeps the weather out of the way of what is being tested.
        sustained_wind_knots=8.0,
        status_as_of=DECISION_TIME,
        source_ids=(SYNTHETIC,),
    )


def _tanker(
    aircraft_id: str,
    callsign: str,
    model: str,
    category: AircraftCategory,
    payload: float,
    ics: ICSType,
    home: str,
    seat_level: SeatLevel | None = None,
) -> Aircraft:
    return Aircraft(
        aircraft_id=aircraft_id,
        callsign=callsign,
        owning_agency="SYNTHETIC AGENCY",
        aircraft_model=model,
        aircraft_category=category,
        cruise_speed_knots=_FIXTURE_CRUISE[category],
        ics_type=ics,
        home_base_id=home,
        current_status=AircraftStatus.AVAILABLE_AT_BASE,
        status_as_of=DECISION_TIME,
        divertibility=Divertibility.DIVERTIBLE,
        remaining_duty_minutes=420,
        ia_rated=True,
        seat_level=seat_level,
        nominal_payload_gallons=payload,
        delivery_system=DeliverySystem.AIRTANKER_FIXED_TANK,
        supported_materials=(Material.RETARDANT,),
        mission_capabilities=(MissionCapability.RETARDANT_DROP,),
        source_ids=(SYNTHETIC,),
    )


def eval_scenario() -> Scenario:
    """The scenario every labeled parsing example is written against."""
    sites = (
        _site(
            "BASE-NORTH",
            "North Synthetic Base",
            38.60,
            -121.40,
            (
                ApprovedAircraftCode.S2,
                ApprovedAircraftCode.L,
                ApprovedAircraftCode.S,
                ApprovedAircraftCode.V,
            ),
        ),
        _site(
            "BASE-SOUTH",
            "South Synthetic Base",
            34.10,
            -117.23,
            (ApprovedAircraftCode.S2, ApprovedAircraftCode.L, ApprovedAircraftCode.S),
        ),
        Site(
            site_id="DIP-VALLEY",
            site_name="Valley Dip Site",
            site_type=SiteType.WATER_DIP_SITE,
            latitude=36.50,
            longitude=-119.50,
            operational_status=SiteOperationalStatus.OPEN,
            available_materials=(Material.WATER,),
            source_ids=(SYNTHETIC,),
        ),
    )

    helicopters = tuple(
        Aircraft(
            aircraft_id=aircraft_id,
            callsign=callsign,
            owning_agency="SYNTHETIC AGENCY",
            aircraft_model="Synthetic Type 1 Helicopter",
            aircraft_category=AircraftCategory.HELICOPTER,
            cruise_speed_knots=_FIXTURE_CRUISE[AircraftCategory.HELICOPTER],
            home_base_id="BASE-SOUTH",
            current_status=AircraftStatus.AVAILABLE_AT_BASE,
            status_as_of=DECISION_TIME,
            divertibility=Divertibility.DIVERTIBLE,
            remaining_duty_minutes=360,
            nominal_payload_gallons=1000,
            delivery_system=DeliverySystem.BUCKET,
            supported_materials=(Material.WATER,),
            mission_capabilities=(MissionCapability.WATER_DROP,),
            source_ids=(SYNTHETIC,),
        )
        for aircraft_id, callsign in (("COPTER-205", "COPTER 205"), ("COPTER-206", "COPTER 206"))
    )

    aircraft = (
        _tanker(
            "TANKER-910",
            "TANKER 910",
            "DC-10",
            AircraftCategory.VLAT,
            9400,
            ICSType.TYPE_1,
            "BASE-NORTH",
        ),
        # These two share a model designation on purpose: "the S-2T" must be ambiguous.
        _tanker(
            "TANKER-101",
            "TANKER 101",
            "S-2T",
            AircraftCategory.MULTI_ENGINE_AIRTANKER,
            1200,
            ICSType.TYPE_3,
            "BASE-NORTH",
        ),
        _tanker(
            "TANKER-102",
            "TANKER 102",
            "S-2T",
            AircraftCategory.MULTI_ENGINE_AIRTANKER,
            1200,
            ICSType.TYPE_3,
            "BASE-SOUTH",
        ),
        _tanker(
            "SEAT-820",
            "SEAT 820",
            "AT-802F",
            AircraftCategory.SINGLE_ENGINE_AIRTANKER,
            800,
            ICSType.TYPE_3,
            "BASE-SOUTH",
            SeatLevel.LEVEL_2,
        ),
        *helicopters,
    )

    incidents = (
        _incident("INC-HOBO", "Hobo", 38.90, -121.10, 1),
        _incident("INC-RIDGE", "Ridge", 34.40, -117.60, 2),
        _incident("INC-CEDAR", "Cedar", 36.70, -119.30, 3),
    )

    # Supervision, so the VLAT is actually flyable. Without a VLAT-endorsed Lead the
    # solver correctly refuses to assign TANKER 910 at all (CA_CISRM_2026 pp.89-90), which
    # would make it a poor subject for parsing examples.
    supervision = (
        SupervisionResource(
            supervision_resource_id="ATGS-01",
            supervision_role=SupervisionRole.ATGS,
            current_location_id="BASE-NORTH",
            available_at=DECISION_TIME,
            cruise_speed_knots=_FIXTURE_CRUISE[AircraftCategory.AIR_TACTICAL],
            source_ids=(SYNTHETIC,),
        ),
        SupervisionResource(
            supervision_resource_id="LEAD-01",
            supervision_role=SupervisionRole.LEAD,
            current_location_id="BASE-NORTH",
            available_at=DECISION_TIME,
            cruise_speed_knots=_FIXTURE_CRUISE[AircraftCategory.LEAD_PLANE],
            endorsements=("VLAT_LEAD", "MAFFS_LEAD"),
            source_ids=(SYNTHETIC,),
        ),
    )

    light_times = tuple(
        LightTimes(
            base_site_id=site.site_id,
            sunrise=EVAL_DATE.replace(hour=6, minute=45),
            start_up=EVAL_DATE.replace(hour=7, minute=15),
            cutoff=EVAL_DATE.replace(hour=19, minute=0),
            sunset=EVAL_DATE.replace(hour=19, minute=20),
            source_ids=(SYNTHETIC,),
        )
        for site in sites
        if site.site_type is SiteType.AIRTANKER_BASE
    )

    return Scenario(
        scenario_id="EVAL-NL-001",
        decision_time=DECISION_TIME,
        evaluation_window_minutes=240,
        incidents=incidents,
        aircraft=aircraft,
        sites=sites,
        supervision_resources=supervision,
        official_light_times=light_times,
        default_field_source=SYNTHETIC,
        assumptions=("Fixed scenario for natural-language parsing evaluation.",),
        source_ids=(SYNTHETIC,),
    )


#: Identifiers the labeled set depends on. A test pins these, so renaming one is a visible
#: break rather than a silent drop in measured accuracy.
EXPECTED_AIRCRAFT_IDS = frozenset(
    {"TANKER-910", "TANKER-101", "TANKER-102", "SEAT-820", "COPTER-205", "COPTER-206"}
)
EXPECTED_INCIDENT_IDS = frozenset({"INC-HOBO", "INC-RIDGE", "INC-CEDAR"})
