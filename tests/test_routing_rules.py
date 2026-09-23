"""Site routing: the VLAT reload restriction and the blank-cell case."""

from __future__ import annotations

from datetime import datetime

import pytest

from tankerline.domain.aircraft import Aircraft
from tankerline.domain.enums import (
    SOURCE_UNSPECIFIED,
    AircraftCategory,
    AircraftStatus,
    ApprovedAircraftCode,
    DeliverySystem,
    ICSType,
    Material,
    MissionCapability,
    SiteOperationalStatus,
    SiteType,
)
from tankerline.domain.incident import Incident
from tankerline.domain.site import Site
from tankerline.routing import RoutingOutcome, nearest_refill_site, primary_material

WHEN = datetime(2026, 9, 23, 13, 0)


def _tanker(category: AircraftCategory, payload: float, ics: ICSType) -> Aircraft:
    return Aircraft(
        aircraft_id=f"T-{category.value}",
        callsign="TEST",
        owning_agency="TEST",
        aircraft_model="Test",
        aircraft_category=category,
        ics_type=ics,
        home_base_id="BASE",
        current_status=AircraftStatus.AVAILABLE_AT_BASE,
        status_as_of=WHEN,
        remaining_duty_minutes=480,
        nominal_payload_gallons=payload,
        delivery_system=DeliverySystem.AIRTANKER_FIXED_TANK,
        supported_materials=(Material.RETARDANT,),
        mission_capabilities=(MissionCapability.RETARDANT_DROP,),
    )


def _base(site_id: str, lat: float, codes) -> Site:
    return Site(
        site_id=site_id,
        site_name=site_id,
        site_type=SiteType.AIRTANKER_BASE,
        latitude=lat,
        longitude=-120.0,
        operational_status=SiteOperationalStatus.OPEN,
        available_materials=(Material.RETARDANT,),
        approved_aircraft_codes=codes,
    )


@pytest.fixture
def incident() -> Incident:
    return Incident(
        incident_id="INC",
        incident_name="Test",
        latitude=37.0,
        longitude=-120.0,
        jurisdiction="TEST",
        incident_priority=1,
        requested_missions=(MissionCapability.RETARDANT_DROP,),
        max_delivery_aircraft=4,
    )


def test_vlat_skips_a_nearer_base_that_is_not_approved(incident, params) -> None:
    """CA_CISRM_2026 p.91, p.107: a VLAT reloads only where VLAT is approved.

    The nearer base is deliberately the unapproved one, so a routing that ignored the
    codes would pick it.
    """
    near_unapproved = _base(
        "NEAR-NO-V", 37.1, (ApprovedAircraftCode.S2, ApprovedAircraftCode.L)
    )
    far_approved = _base(
        "FAR-V", 38.5, (ApprovedAircraftCode.S2, ApprovedAircraftCode.L, ApprovedAircraftCode.V)
    )

    option = nearest_refill_site(
        _tanker(AircraftCategory.VLAT, 9000, ICSType.TYPE_1),
        incident,
        (near_unapproved, far_approved),
        params,
        at=WHEN,
    )

    assert option.is_usable
    assert option.site is not None and option.site.site_id == "FAR-V"


def test_a_lat_may_use_the_nearer_base(incident, params) -> None:
    """The same two bases, a different aircraft: the restriction is VLAT-specific."""
    near = _base("NEAR-NO-V", 37.1, (ApprovedAircraftCode.S2, ApprovedAircraftCode.L))
    far = _base("FAR-V", 38.5, (ApprovedAircraftCode.V,))

    option = nearest_refill_site(
        _tanker(AircraftCategory.MULTI_ENGINE_AIRTANKER, 3000, ICSType.TYPE_1),
        incident,
        (near, far),
        params,
        at=WHEN,
    )

    assert option.is_usable
    assert option.site is not None and option.site.site_id == "NEAR-NO-V"


def test_vlat_with_no_approved_base_is_refused_not_approximated(incident, params) -> None:
    option = nearest_refill_site(
        _tanker(AircraftCategory.VLAT, 9000, ICSType.TYPE_1),
        incident,
        (_base("NO-V", 37.1, (ApprovedAircraftCode.S2, ApprovedAircraftCode.L)),),
        params,
        at=WHEN,
    )
    assert not option.is_usable
    assert option.outcome is RoutingOutcome.NO_COMPATIBLE_SITE


def test_blank_source_cell_reports_unknown_rather_than_refusing_silently(
    incident, params
) -> None:
    """Bishop's case. The site is not used, but the reason travels with the result."""
    blank = _base("BIH-LIKE", 37.05, SOURCE_UNSPECIFIED)

    option = nearest_refill_site(
        _tanker(AircraftCategory.MULTI_ENGINE_AIRTANKER, 3000, ICSType.TYPE_1),
        incident,
        (blank,),
        params,
        at=WHEN,
    )

    assert not option.is_usable
    assert option.outcome is RoutingOutcome.COMPATIBILITY_UNKNOWN
    assert option.unknown_compatibility_site_ids == ("BIH-LIKE",)
    assert "blank" in option.reason or "compatibility" in option.reason


def test_a_closed_site_is_not_used(incident, params) -> None:
    closed = _base("CLOSED", 37.05, (ApprovedAircraftCode.L,))
    closed = closed.model_copy(update={"operational_status": SiteOperationalStatus.CLOSED})
    option = nearest_refill_site(
        _tanker(AircraftCategory.MULTI_ENGINE_AIRTANKER, 3000, ICSType.TYPE_1),
        incident,
        (closed,),
        params,
        at=WHEN,
    )
    assert not option.is_usable


def test_water_only_aircraft_is_refused_for_a_retardant_request(incident) -> None:
    """No permissive fallback: it would deliver nothing the incident asked for."""
    helicopter = Aircraft(
        aircraft_id="H-1",
        callsign="H1",
        owning_agency="TEST",
        aircraft_model="Test Helicopter",
        aircraft_category=AircraftCategory.HELICOPTER,
        home_base_id="BASE",
        current_status=AircraftStatus.AVAILABLE_AT_BASE,
        status_as_of=WHEN,
        remaining_duty_minutes=300,
        nominal_payload_gallons=360,
        delivery_system=DeliverySystem.BUCKET,
        supported_materials=(Material.WATER,),
        mission_capabilities=(MissionCapability.WATER_DROP,),
    )
    assert primary_material(helicopter, incident) is None


def test_a_retardant_helicopter_will_not_use_a_water_dip_site(params) -> None:
    """Retardant needs a prepared source; a dip site is never sufficient."""
    helicopter = Aircraft(
        aircraft_id="H-R",
        callsign="HR",
        owning_agency="TEST",
        aircraft_model="Test Helicopter",
        aircraft_category=AircraftCategory.HELICOPTER,
        home_base_id="BASE",
        current_status=AircraftStatus.AVAILABLE_AT_BASE,
        status_as_of=WHEN,
        remaining_duty_minutes=300,
        nominal_payload_gallons=700,
        delivery_system=DeliverySystem.FIXED_TANK_GROUND_FILL,
        supported_materials=(Material.RETARDANT,),
        mission_capabilities=(MissionCapability.RETARDANT_DROP,),
    )
    incident = Incident(
        incident_id="INC",
        incident_name="Test",
        latitude=37.0,
        longitude=-120.0,
        jurisdiction="TEST",
        incident_priority=1,
        requested_missions=(MissionCapability.RETARDANT_DROP,),
        max_delivery_aircraft=2,
    )
    dip = Site(
        site_id="DIP",
        site_name="Dip",
        site_type=SiteType.WATER_DIP_SITE,
        latitude=37.01,
        longitude=-120.0,
        operational_status=SiteOperationalStatus.OPEN,
        available_materials=(Material.WATER, Material.RETARDANT),
    )

    option = nearest_refill_site(helicopter, incident, (dip,), params, at=WHEN)
    assert not option.is_usable
