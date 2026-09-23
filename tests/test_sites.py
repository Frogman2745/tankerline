"""Real bases: the CISRM tables joined to FAA coordinates.

These tests pin the places where combining two sources could quietly lose information —
the airport that is two sites with different codes, the blank cell that survives the join,
and the MAFFS table's assumed redundancy.
"""

from __future__ import annotations

import pytest

from tankerline.domain.enums import ApprovedAircraftCode, SiteType
from tankerline.generator.synthetic import generate_scenario
from tankerline.routing import nearest_refill_site
from tankerline.run import run_allocation
from tankerline.sites import (
    FAA_SOURCE,
    MissingCoordinatesError,
    load_cisrm_sites,
    maffs_bases_not_in_p107,
    vlat_approved_sites,
)


@pytest.fixture(scope="module")
def sites():
    return load_cisrm_sites()


def test_every_p107_row_becomes_a_site(sites) -> None:
    """19 airtanker bases + 6 reload bases."""
    assert len(sites) == 25
    assert sum(1 for s in sites if s.site_type is SiteType.AIRTANKER_BASE) == 19
    assert sum(1 for s in sites if s.site_type is SiteType.AIRTANKER_RELOAD_BASE) == 6


def test_every_site_is_positioned_from_faa_data(sites) -> None:
    unpositioned = [s.site_id for s in sites if not s.has_coordinates]
    assert not unpositioned, f"sites without ingested coordinates: {unpositioned}"


def test_coordinates_cite_faa_and_codes_cite_cisrm(sites) -> None:
    """Per-field provenance: the two sources do not blur together."""
    for site in sites:
        assert site.field_sources["latitude"] == (FAA_SOURCE,)
        assert site.field_sources["longitude"] == (FAA_SOURCE,)
        assert site.field_sources["approved_aircraft_codes"] == ("CA_CISRM_2026",)


def test_redding_is_two_sites_with_different_codes(sites) -> None:
    """The join must not union the two rows.

    RDD admits SEATs as an airtanker base and does not as a reload base. Merging the rows
    into one record would silently grant SEATs a reload they are not listed for.
    """
    rdd = {s.site_type: s for s in sites if s.faa_arpt_id == "RDD"}
    assert len(rdd) == 2

    airtanker = set(rdd[SiteType.AIRTANKER_BASE].approved_aircraft_codes)
    reload_base = set(rdd[SiteType.AIRTANKER_RELOAD_BASE].approved_aircraft_codes)

    assert ApprovedAircraftCode.S in airtanker
    assert ApprovedAircraftCode.S not in reload_base
    assert airtanker != reload_base

    # Same physical airport, so one position.
    positions = {(s.latitude, s.longitude) for s in rdd.values()}
    assert len(positions) == 1


def test_bishop_keeps_its_blank_cell_through_the_join(sites) -> None:
    """Gaining a coordinate must not gain an approved-aircraft set."""
    bishop = next(s for s in sites if s.faa_arpt_id == "BIH")
    assert bishop.compatibility_is_unspecified
    assert bishop.has_coordinates


def test_vlat_approved_sites_are_exactly_three(sites) -> None:
    """CA_CISRM_2026 p.91, p.107."""
    assert {s.faa_arpt_id for s in vlat_approved_sites(sites)} == {"SBD", "SMX", "MCC"}


def test_chester_has_no_icao_identifier(sites) -> None:
    """Why the join is on ARPT_ID and never on ICAO_ID alone.

    Chester (O05) carries no four-character ICAO identifier in the FAA dataset, so an ICAO
    join would silently drop it.
    """
    chester = next(s for s in sites if s.faa_arpt_id == "O05")
    assert chester.icao_id in (None, "")
    assert chester.has_coordinates


def test_maffs_bases_add_no_new_sites() -> None:
    """The loader's central assumption, checked rather than trusted.

    Every p.108 MAFFS base also appears in the p.107 tables, so the MAFFS table
    contributes remarks rather than sites. If a future edition adds a standalone MAFFS
    base, this fails instead of the base being dropped.
    """
    assert maffs_bases_not_in_p107() == ()


def test_maffs_remarks_reach_the_matching_site(sites) -> None:
    sbd = next(
        s for s in sites if s.faa_arpt_id == "SBD" and s.site_type is SiteType.AIRTANKER_BASE
    )
    assert any("MAFFS operating base" in r for r in sbd.restrictions)
    assert any("p.108" in r for r in sbd.restrictions)


def test_source_labels_survive_verbatim(sites) -> None:
    rdd = next(
        s for s in sites if s.faa_arpt_id == "RDD" and s.site_type is SiteType.AIRTANKER_BASE
    )
    assert rdd.source_label == "T-94, T95 Redding (RDD)"


def test_material_assumption_is_flagged(sites) -> None:
    """The tables never state what a base stocks, so the inference is flagged."""
    for site in sites:
        assert "AVAILABLE_MATERIALS_ASSUMED_FROM_SITE_TYPE" in site.assumption_flags


def test_missing_coordinates_raise_with_instructions(tmp_path) -> None:
    """A positionless fallback would fail confusingly much later."""
    with pytest.raises(MissingCoordinatesError, match="ingest_faa_apt"):
        load_cisrm_sites(coordinates_path=tmp_path / "absent.json")


# ------------------------------------------------------- end to end on real geography


def test_a_vlat_reloads_only_at_an_approved_base(sites, params) -> None:
    """The VLAT restriction, exercised against the real base network.

    The incident sits near Hemet, which is not VLAT-approved. The nearest approved base is
    San Bernardino, so that is where the VLAT must be routed.
    """
    from datetime import datetime

    from tankerline.domain.aircraft import Aircraft
    from tankerline.domain.enums import (
        AircraftCategory,
        AircraftStatus,
        DeliverySystem,
        ICSType,
        Material,
        MissionCapability,
    )
    from tankerline.domain.incident import Incident

    vlat = Aircraft(
        aircraft_id="VLAT-1",
        callsign="TANKER 910",
        owning_agency="TEST",
        aircraft_model="Test VLAT",
        aircraft_category=AircraftCategory.VLAT,
        ics_type=ICSType.TYPE_1,
        home_base_id="CISRM:ATB:SBD",
        current_status=AircraftStatus.AVAILABLE_AT_BASE,
        status_as_of=datetime(2026, 9, 23, 13, 0),
        remaining_duty_minutes=480,
        nominal_payload_gallons=9400,
        delivery_system=DeliverySystem.AIRTANKER_FIXED_TANK,
        supported_materials=(Material.RETARDANT,),
        mission_capabilities=(MissionCapability.RETARDANT_DROP,),
    )
    near_hemet = Incident(
        incident_id="INC",
        incident_name="Test",
        latitude=33.75,
        longitude=-117.02,
        jurisdiction="TEST",
        incident_priority=1,
        requested_missions=(MissionCapability.RETARDANT_DROP,),
        max_delivery_aircraft=3,
    )

    positioned = tuple(s for s in sites if s.has_coordinates)
    option = nearest_refill_site(vlat, near_hemet, positioned, params)

    assert option.is_usable
    assert option.site is not None
    assert option.site.faa_arpt_id in {"SBD", "SMX", "MCC"}
    # Hemet is far nearer than San Bernardino, and must not be chosen.
    assert option.site.faa_arpt_id != "HMT"


@pytest.mark.parametrize("seed", [1, 42, 77])
def test_real_base_scenarios_validate_clean(seed, params, ruleset, catalog) -> None:
    scenario = generate_scenario(seed, use_real_bases=True)
    result = run_allocation(scenario, params, ruleset, catalog)

    assert result.baseline_validation.is_clean, [
        str(v) for v in result.baseline_validation.violations
    ]
    assert result.optimized_validation.is_clean, [
        str(v) for v in result.optimized_validation.violations
    ]


def test_real_base_scenarios_keep_synthetic_provenance() -> None:
    """A mixed scenario must not claim more authority than it has.

    Sites are real and cite CISRM and the FAA; everything else is fabricated, and the
    scenario default stays SYNTHETIC_SCENARIO so nothing inherits a real source by
    accident.
    """
    scenario = generate_scenario(42, use_real_bases=True)

    assert scenario.default_field_source == "SYNTHETIC_SCENARIO"
    assert scenario.is_synthetic

    real = [s for s in scenario.sites if s.site_id.startswith("CISRM:")]
    assert real
    for site in real:
        assert "CA_CISRM_2026" in site.source_ids
        assert FAA_SOURCE in site.source_ids

    for incident in scenario.incidents:
        assert incident.source_ids == ("SYNTHETIC_SCENARIO",)
    for aircraft in scenario.aircraft:
        assert aircraft.source_ids == ("SYNTHETIC_SCENARIO",)


def test_real_base_scenarios_are_reproducible() -> None:
    assert (
        generate_scenario(42, use_real_bases=True).model_dump()
        == generate_scenario(42, use_real_bases=True).model_dump()
    )
