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
from datetime import datetime, timedelta

from tankerline.config.parameters import OpsParameters
from tankerline.domain.aircraft import Aircraft
from tankerline.domain.enums import (
    AircraftCategory,
    AircraftStatus,
    ApprovedAircraftCode,
    AttackPhase,
    CoverageMode,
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
from tankerline.domain.supervision import ROLE_SPEED_CATEGORY, SupervisionResource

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


def _clock(hhmm: str) -> datetime:
    """A local clock time on the synthetic scenario date.

    Start-up is a time of day, not an offset from sunrise -- the SME's answer was "usually
    around 8am". An offset would drift with the season while a real base schedule does not.
    """
    hour, minute = (int(part) for part in str(hhmm).split(":"))
    return BASE_DATE.replace(hour=hour, minute=minute)


def _light_times(base_site_id: str, params: OpsParameters) -> LightTimes:
    """Official light times for a synthetic base.

    Fabricated, like everything else here. Real scenarios take these from the official
    schedule of the airtanker base nearest the fire.

    The start-up and cutoff OFFSETS now come from ops_parameters.yaml rather than being
    hardcoded here. They were constants, invisible to the placeholder inventory, and the
    start-up one sat at sunrise + 30 -- which made the sunrise half of the low-light
    supervision rule unreachable by 15 minutes and took a step-by-step trace to find.
    """
    sunrise = BASE_DATE.replace(hour=6, minute=45)
    sunset = BASE_DATE.replace(hour=19, minute=20)
    return LightTimes(
        base_site_id=base_site_id,
        sunrise=sunrise,
        start_up=_clock(params.value("synthetic_light_times.start_up_local_time")),
        cutoff=sunset
        + timedelta(minutes=params.value("synthetic_light_times.cutoff_minutes_from_sunset")),
        sunset=sunset,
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


#: Nominal cruise by category, used ONLY to generate plausible synthetic aircraft. The
#: model itself no longer has a category fallback: a real aircraft record must carry its
#: own cruise speed, and one that does not is a validation error rather than an average.
#: How far one fabricated airframe's cruise speed sits from its category figure.
CRUISE_SPREAD = (0.92, 1.08)


def _fabricated_cruise_knots(
    category: AircraftCategory, spread: float, params: OpsParameters
) -> float:
    """A cruise speed for one fabricated airframe.

    The category figure comes from ``synthetic_aircraft.cruise_speed_knots`` rather than
    from a dict in this file. It was a dict in this file, and that is the third time a
    hardcoded constant here has turned out to drive the corpus while being invisible to
    scripts/todo_sme.py -- the low-light start-up offset was the last one, and finding it
    took a step-by-step trace.

    The spread is passed in rather than drawn here, because where it comes from differs
    between aircraft and supervisors and the difference matters. See ``_make_supervision``.
    """
    return round(params.synthetic_cruise_knots(category) * spread)


def _make_aircraft(
    rng: random.Random,
    sites: list[Site],
    count: int,
    decision_time: datetime,
    params: OpsParameters,
) -> list[Aircraft]:
    """A mixed fleet.

    The category mix is chosen to exercise the supervision chart, not to mirror any real
    inventory. MAFFS and foreign-government airtankers appear at low rates because their
    rules are otherwise never triggered, and a rule the corpus never fires is a rule the
    zero-violations result says nothing about.
    """
    airtanker_bases = [s for s in sites if s.site_type is SiteType.AIRTANKER_BASE]
    helibases = [s for s in sites if s.site_type is SiteType.HELIBASE] or airtanker_bases

    def bases_with(code: ApprovedAircraftCode) -> list[Site]:
        return [
            s
            for s in sites
            if not s.compatibility_is_unspecified
            and s.approved_aircraft_codes
            and code in s.approved_aircraft_codes
        ]

    vlat_bases = bases_with(ApprovedAircraftCode.V)
    maffs_bases = bases_with(ApprovedAircraftCode.M)

    aircraft: list[Aircraft] = []
    for index in range(count):
        roll = rng.random()
        foreign = False
        night_capable = False
        capabilities: tuple[MissionCapability, ...]

        if roll < 0.28:
            category = AircraftCategory.MULTI_ENGINE_AIRTANKER
            payload = float(rng.choice([1900, 2400, 3000, 4000]))
            ics = ICSType.TYPE_2 if payload < 3000 else ICSType.TYPE_1
            home = rng.choice(airtanker_bases)
            delivery = DeliverySystem.AIRTANKER_FIXED_TANK
            materials = (Material.RETARDANT,)
            capabilities = (MissionCapability.RETARDANT_DROP,)
            seat_level = None
            # A foreign government airtanker triggers its own supervision requirement.
            foreign = rng.random() < 0.12
        elif roll < 0.46:
            category = AircraftCategory.SINGLE_ENGINE_AIRTANKER
            payload = float(rng.choice([600, 800, 1000]))
            ics = ICSType.TYPE_4 if payload < 800 else ICSType.TYPE_3
            home = rng.choice(airtanker_bases)
            delivery = DeliverySystem.AIRTANKER_FIXED_TANK
            materials = (Material.RETARDANT,)
            capabilities = (MissionCapability.RETARDANT_DROP,)
            seat_level = rng.choice([SeatLevel.LEVEL_1, SeatLevel.LEVEL_2])
        elif roll < 0.55 and vlat_bases:
            category = AircraftCategory.VLAT
            payload = float(rng.choice([7000, 9000, 11000]))
            ics = ICSType.TYPE_1
            home = rng.choice(vlat_bases)
            delivery = DeliverySystem.AIRTANKER_FIXED_TANK
            materials = (Material.RETARDANT,)
            capabilities = (MissionCapability.RETARDANT_DROP,)
            seat_level = None
        elif roll < 0.63 and maffs_bases:
            category = AircraftCategory.MAFFS
            payload = float(rng.choice([3000, 3200]))
            ics = ICSType.TYPE_1
            home = rng.choice(maffs_bases)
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
            seat_level = None
            # Some helicopters are night qualified, so a night-authorised incident has
            # something legal to fly.
            night_capable = rng.random() < 0.35
            base_caps = [MissionCapability.WATER_DROP, MissionCapability.CREW_TRANSPORT]
            if night_capable:
                base_caps.append(MissionCapability.NIGHT_OPERATIONS)
            capabilities = tuple(base_caps)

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
                status_as_of=decision_time - timedelta(minutes=30),
                divertibility=Divertibility.DIVERTIBLE,
                remaining_duty_minutes=rng.randint(180, 480),
                is_manned=True,
                ia_rated=rng.random() > 0.15,
                foreign_government=foreign,
                seat_level=seat_level,
                nominal_payload_gallons=payload,
                payload_basis=PayloadBasis.ASSUMED,
                delivery_system=delivery,
                supported_materials=materials,
                mission_capabilities=capabilities,
                # Every synthetic aircraft carries its own cruise speed. It used to be
                # None, which meant the whole corpus silently ran on category averages --
                # so the per-aircraft path was never exercised and a real record missing
                # the field would have behaved identically to one that had it. Spread
                # around the category figure so the values are not all the average.
                cruise_speed_knots=_fabricated_cruise_knots(
                    category, rng.uniform(*CRUISE_SPREAD), params
                ),
                night_capable=night_capable,
                supervision_roles=(),
                endorsements=(),
                source_ids=(SYNTHETIC,),
                assumption_flags=("SYNTHETIC_AIRCRAFT_SPECIFICATION",),
            )
        )

    return aircraft


def _commit_aircraft(
    rng: random.Random,
    aircraft: list[Aircraft],
    incidents: list[Incident],
) -> tuple[list[Aircraft], list[Incident]]:
    """Put aircraft on incidents before t=0, one protected and one divertible.

    Both are needed, and for different reasons. The protected aircraft exercises the IC
    No Divert path (CA_CISRM_2026 p.79) and the supervision its presence demands. The
    divertible one exercises the divert penalty and the NO_DIVERT_PROTECTED deviation
    reason -- otherwise both are dead code in a corpus where every aircraft starts
    uncommitted at its home base.
    """
    if len(aircraft) < 2 or not incidents:
        return aircraft, incidents

    def commit(index: int, incident: Incident, divertibility: Divertibility) -> None:
        aircraft[index] = aircraft[index].model_copy(
            update={
                "current_status": AircraftStatus.ON_INCIDENT,
                "current_location_id": incident.incident_id,
                "assigned_incident_id": incident.incident_id,
                "divertibility": divertibility,
            }
        )

    protected_index, divertible_index = rng.sample(range(len(aircraft)), 2)
    protected_incident = incidents[rng.randrange(len(incidents))]
    divertible_incident = incidents[rng.randrange(len(incidents))]

    commit(protected_index, protected_incident, Divertibility.NO_DIVERT)
    commit(divertible_index, divertible_incident, Divertibility.DIVERTIBLE)

    protected_id = aircraft[protected_index].aircraft_id
    incidents = [
        i.model_copy(update={"no_divert_aircraft_ids": (protected_id,)})
        if i.incident_id == protected_incident.incident_id
        else i
        for i in incidents
    ]
    return aircraft, incidents


#: OV-10 subtypes, for the roles the OV-10 actually flies.
OV10_SUBTYPES = ("CAL_FIRE_OV10A", "CAL_FIRE_OV10D")


def _supervision_platform(role: SupervisionRole, index: int, seed: int) -> str | None:
    """Which airframe a fabricated supervisor is flying, or None for unspecified.

    WHY THIS EXISTS. The SME specification supplies two VERIFIED figures -- OV-10A at 330
    minutes and OV-10D at 240 -- and a conservative default for an unknown subtype. With no
    generated resource naming a platform, both verified figures were read by nothing and
    every reach decision ran on the default. That is the same defect cruise speed had: a
    per-record field no record fills means the per-record path is never exercised, and a
    real scenario supplying its own figure would have behaved identically to one that did
    not.

    ATGS gets an OV-10 because the OV-10 IS the CAL FIRE air-attack platform. Some ASMs do
    too, which is the case the specification calls out: "An OV-10 operating as an ASM
    retains its OV-10 platform endurance." LEAD deliberately gets NONE -- a Lead Plane is
    not an OV-10, so it falls to the temporary category default and carries that default's
    UNVERIFIED_CATEGORY_ASSUMPTION status, which is the honest representation.

    Chosen from the index rather than drawn from ``rng``, for the same reason the cruise
    spread is: adding draws would re-roll every seeded scenario, including the two boards
    checked into docs/ for an SME to judge.
    """
    if role is SupervisionRole.LEAD:
        # A Lead Plane is not an OV-10, so it always falls to the temporary category
        # default and carries that default's UNVERIFIED_CATEGORY_ASSUMPTION status.
        return None
    if role not in {SupervisionRole.ATGS, SupervisionRole.ASM}:
        return None

    # Keyed on BOTH seed and index, and neither drawn from `rng`.
    #
    # The index alone was not enough. supervision_count is 2 to 5, so an ASM is almost
    # always resource 02, and keying on the index made every ASM in the corpus the same
    # subtype -- leaving the inheritance path for ASM never taken and its
    # UNVERIFIED_UNLESS_PLATFORM_IS_OV10 status read by nothing. The consumer audit caught
    # that, which is what it is for.
    #
    # Still no draws from the scenario RNG: adding any would re-roll every seeded scenario,
    # including the two boards checked into docs/ for an SME to judge.
    choice = random.Random(f"{seed}-SYN-SUP-{index:02d}-platform")
    if choice.random() < 0.4:
        # No airframe named. A real dispatch record does not always say which one is flying.
        return None
    return OV10_SUBTYPES[choice.randrange(len(OV10_SUBTYPES))]


def _make_supervision(
    rng: random.Random,
    sites: list[Site],
    count: int,
    decision_time: datetime,
    supervision_groups: list[str],
    params: OpsParameters,
    seed: int,
) -> list[SupervisionResource]:
    """Supervisors, each carrying its own cruise speed.

    THE CRUISE SPREAD IS SEEDED ON THE RESOURCE ID, NOT DRAWN FROM ``rng``. Drawing it
    would add calls to the shared stream and silently re-roll every scenario -- including
    seed 13, which an SME is judging from a printed situation right now. A case somebody
    has already written must not change underneath them because an unrelated field was
    added to the generator. Keyed on the id it is still deterministic and still varies per
    airframe, which is what stops a role average from passing undetected for a record
    read: a mutation that puts the category figure back changes the answer.
    """
    bases = [s for s in sites if s.site_type is SiteType.AIRTANKER_BASE]
    resources: list[SupervisionResource] = []

    for index in range(count):
        role = [SupervisionRole.ATGS, SupervisionRole.LEAD, SupervisionRole.ASM][index % 3]
        endorsements: list[str] = []
        if role in {SupervisionRole.LEAD, SupervisionRole.ASM}:
            endorsements = ["VLAT_LEAD", "MAFFS_LEAD"]

        extra: dict = {}
        # One ATGS may cover a declared group of starts. Never inferred from proximity:
        # the scenario has to say so.
        if role is SupervisionRole.ATGS and supervision_groups and index == 0:
            extra = {
                "coverage_mode": CoverageMode.MULTIPLE_STARTS,
                "supervision_group_id": supervision_groups[0],
                "max_simultaneous_incidents": 2,
                "coverage_basis": "incidents managed as one area of operation",
                "manual_approval_required": True,
            }

        resources.append(
            SupervisionResource(
                supervision_resource_id=f"SYN-SUP-{index:02d}",
                supervision_role=role,
                current_location_id=rng.choice(bases).site_id,
                available_at=decision_time,
                cruise_speed_knots=_fabricated_cruise_knots(
                    ROLE_SPEED_CATEGORY[role],
                    random.Random(f"SYN-SUP-{index:02d}").uniform(*CRUISE_SPREAD),
                    params,
                ),
                platform=_supervision_platform(role, index, seed),
                endorsements=tuple(endorsements),
                source_ids=(SYNTHETIC,),
                **extra,
            )
        )

    return resources


def _make_incidents(
    rng: random.Random,
    count: int,
    decision_time: datetime,
) -> tuple[list[Incident], list[str]]:
    """Incidents, plus any supervision groups they declare.

    A group is what lets one ATGS cover more than one start. It is stated here rather than
    inferred later, because proximity alone never implies shared coverage.
    """
    incidents: list[Incident] = []
    groups: list[str] = []

    # Two nearby starts occasionally get managed as one area of operation.
    grouped = rng.random() < 0.25 and count >= 2
    group_id = "SYN-GROUP-A" if grouped else None
    if group_id:
        groups.append(group_id)

    for index in range(count):
        latitude, longitude = _point(rng)
        wants_retardant = rng.random() > 0.35
        missions = (
            (MissionCapability.RETARDANT_DROP,)
            if wants_retardant
            else (MissionCapability.WATER_DROP,)
        )
        # Night operations are a separate branch: requested by the IC or aerial supervisor
        # and approved (CA_CISRM_2026 p.97), never a default.
        night = rng.random() < 0.12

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
                # Wind is reported on most incidents and occasionally high enough to
                # ground the lower-limit categories. A constraint the corpus never
                # reaches contributes zero violations and looks identical to one that
                # always passes -- the lesson from the three supervision rules that
                # never fired. tests/test_wind.py asserts this range still bites.
                sustained_wind_knots=(
                    None if rng.random() > 0.85 else round(rng.uniform(3.0, 38.0), 1)
                ),
                night_ops_authorized=night,
                supervision_requested_by=((SupervisionRole.ATGS,) if rng.random() > 0.85 else ()),
                supervision_group_id=group_id if index < 2 else None,
                status_as_of=decision_time - timedelta(minutes=15),
                source_ids=(SYNTHETIC,),
            )
        )

    return incidents, groups


def generate_scenario(
    seed: int,
    *,
    incident_count: int | None = None,
    aircraft_count: int | None = None,
    site_count: int | None = None,
    supervision_count: int | None = None,
    evaluation_window_minutes: int = 240,
    use_real_bases: bool = False,
    decision_hour: int | None = None,
    params: OpsParameters | None = None,
) -> Scenario:
    """Build one reproducible synthetic scenario.

    The same seed always produces exactly the same scenario.

    With ``use_real_bases``, airtanker and reload bases come from CISRM p.107 positioned
    by FAA NASR coordinates, while incidents, aircraft and supervision stay fabricated.
    The scenario's ``default_field_source`` remains SYNTHETIC_SCENARIO and the real sites
    carry per-record source overrides -- which is exactly what the provenance design is
    for, and what stops a mixed scenario from claiming more authority than it has.

    ``decision_hour`` moves t=0 through the day. It matters more than it looks: a corpus
    decided only at midday can never place a drop inside the low-light band either side of
    sunset, so the multi-engine low-light rule would never fire and the zero-violations
    result would say nothing about it.
    """
    rng = random.Random(seed)
    # Generation reads parameters too -- fabricated cruise speeds and the synthetic light
    # times. Taking them as an argument is what lets scripts/sensitivity_sweep.py vary a
    # value that now lives on a RECORD rather than in the solver's config: without it,
    # moving cruise speed onto the aircraft would have made the single most influential
    # figure in the model invisible to the ranking that exists to find it.
    params = params if params is not None else OpsParameters.load()

    site_count = site_count if site_count is not None else rng.randint(3, 6)
    incident_count = incident_count if incident_count is not None else rng.randint(2, 6)
    aircraft_count = aircraft_count if aircraft_count is not None else rng.randint(5, 14)
    supervision_count = supervision_count if supervision_count is not None else rng.randint(2, 5)

    if decision_hour is None:
        # A realistic operational window, from ops_parameters.yaml rather than a literal
        # here. The list it replaced was [6, 6, 7, 9, 11, 13, 15, 17], and the double
        # weight on 06:00 was tuning for the sunrise low-light band -- which the SME's
        # 08:00 start-up closed. See synthetic_decision_window in the config for what that
        # cost and why this is uniform.
        decision_hour = rng.randint(
            int(params.value("synthetic_decision_window.first_hour_local")),
            int(params.value("synthetic_decision_window.last_hour_local")),
        )
    decision_time = BASE_DATE.replace(hour=decision_hour, minute=0)

    if use_real_bases:
        from tankerline.sites import load_cisrm_sites

        sites = [s for s in load_cisrm_sites() if s.has_coordinates]
        sites += _support_sites(rng, site_count)
    else:
        sites = _make_sites(rng, site_count)

    # Incidents first: aircraft may already be committed to one, and a supervisor may
    # cover a declared group of them.
    incidents, groups = _make_incidents(rng, incident_count, decision_time)
    aircraft = _make_aircraft(rng, sites, aircraft_count, decision_time, params)
    aircraft, incidents = _commit_aircraft(rng, aircraft, incidents)
    supervision = _make_supervision(
        rng, sites, supervision_count, decision_time, groups, params, seed
    )

    light_times = tuple(
        _light_times(site.site_id, params)
        for site in sites
        if site.site_type in {SiteType.AIRTANKER_BASE, SiteType.AIRTANKER_RELOAD_BASE}
    )

    return Scenario(
        scenario_id=f"{'REALBASE' if use_real_bases else 'SYN'}-{seed:06d}",
        decision_time=decision_time,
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
