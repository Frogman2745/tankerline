"""Provenance and configuration discipline.

These tests enforce the project's central promise about data: that no operational figure
is stated as fact without a source, and that an unverified source is never presented as
authoritative.
"""

from __future__ import annotations

import pytest

from tankerline.config.parameters import OpsParameters
from tankerline.domain.enums import VerificationStatus
from tankerline.domain.provenance import SourceCatalog, SourceRecord


# ------------------------------------------------------------------ source catalog


def test_every_verified_source_names_its_verifier(catalog: SourceCatalog) -> None:
    """A verification with no verifier is not a verification.

    This matters here specifically: the CISRM and PMS 505 entries were checked by the
    project's subject-matter expert, not by the author of this codebase. Recording who
    verified keeps a transcription from being mistaken for an independent reading.
    """
    for source in catalog.sources:
        if source.verification_status is VerificationStatus.VERIFIED:
            assert source.verified_by, f"{source.source_id} is VERIFIED but names no verifier"
            assert source.verified_on, f"{source.source_id} is VERIFIED but names no date"


def test_unverified_sources_say_so_in_their_notes(catalog: SourceCatalog) -> None:
    for source in catalog.sources:
        if source.verification_status is VerificationStatus.UNVERIFIED:
            assert "UNVERIFIED" in source.notes.upper(), (
                f"{source.source_id} is UNVERIFIED but its notes do not say so"
            )


def test_unverified_sources_are_detectable_in_bulk(catalog: SourceCatalog) -> None:
    """Rendering paths call this rather than checking each record by hand."""
    all_ids = [s.source_id for s in catalog.sources]
    flagged = catalog.unverified_among(all_ids)
    assert set(flagged) == {
        "NIFC_RED_BOOK_2026",
        "NWCG_S270_HELICOPTER_OPERATIONS",
        "CALFIRE_S70_SPEC",
        "CALFIRE_UH1H_SPEC",
    }


def test_cisrm_rules_cite_their_own_pages(catalog: SourceCatalog) -> None:
    """Per-rule citations, not one blanket chapter range."""
    cisrm = catalog.by_id("CA_CISRM_2026")
    expected = {
        "aircraft_status_changes": "76",
        "closest_resource_concept": "77",
        "divert_and_no_divert": "79",
        "required_ordered_over_assigned": "88",
        "supervision_requirements_chart": "89-90",
        "airtanker_ics_types_and_vlat_reload": "91",
        "night_aviation_operations": "97",
        "mobile_retardant_base": "98",
        "airtanker_and_reload_bases": "107",
        "maffs_operating_bases": "108",
    }
    for key, page in expected.items():
        assert cisrm.page_for(key) == page, f"{key} should cite p.{page}"


def test_unknown_source_ids_are_rejected(catalog: SourceCatalog) -> None:
    with pytest.raises(KeyError):
        catalog.by_id("A_SOURCE_NOBODY_WROTE_DOWN")


def test_a_verified_record_without_a_verifier_will_not_construct() -> None:
    with pytest.raises(ValueError, match="names no verifier"):
        SourceRecord(
            source_id="X",
            authority="X",
            document_title="X",
            source_type="PRIMARY_PUBLIC_GUIDANCE",
            retrieved_at="2026-09-23",
            verification_status=VerificationStatus.VERIFIED,
        )


# ------------------------------------------------------------------ ops parameters


def test_every_parameter_carries_a_source(params: OpsParameters) -> None:
    """A configured number with no source is exactly what this file exists to prevent."""
    unsourced = [p.path for p in params.unsourced()]
    assert not unsourced, f"parameters with no source: {unsourced}"


def test_placeholders_are_machine_detectable(params: OpsParameters) -> None:
    """The TODO(SME) inventory must be generatable, not hand-maintained.

    Placeholders were originally marked with YAML comments, which the parser discards --
    so most of them were invisible to the inventory meant to surface them. They now carry
    an explicit field.
    """
    placeholders = params.placeholders()
    assert len(placeholders) > 40, (
        f"only {len(placeholders)} placeholders detected; comment-only markers are "
        "invisible to the parser"
    )
    for placeholder in placeholders:
        assert placeholder.source == "MODEL_ASSUMPTION", (
            f"{placeholder.path} is marked TODO(SME) but claims source "
            f"{placeholder.source}; a placeholder is not a sourced value"
        )


def test_sourced_values_are_not_marked_as_placeholders(params: OpsParameters) -> None:
    """Flagging a cited figure would bury the values that genuinely need attention."""
    for path in (
        "light.low_light_band_minutes",
        "light.seat_on_ground_by_sunset_plus_minutes",
        "airtanker.vlat_requires_approved_reload_base",
    ):
        parameter = params.parameter(path)
        assert parameter.source == "CA_CISRM_2026"
        assert parameter.citation_page
        assert not parameter.is_placeholder, f"{path} is sourced and must not be a TODO"


def test_missing_parameters_raise_rather_than_default(params: OpsParameters) -> None:
    from tankerline.config.parameters import MissingParameterError

    with pytest.raises(MissingParameterError):
        params.value("a.parameter.nobody.configured")


def test_ics_bands_match_the_cited_table(params: OpsParameters) -> None:
    """CA_CISRM_2026 p.91."""
    bands = params.ics_capacity_bands
    assert bands["VLAT"]["minimum"] == 6000
    assert bands["VLAT"]["maximum"] is None
    assert (bands["TYPE_1"]["minimum"], bands["TYPE_1"]["maximum"]) == (3000, 5999)
    assert (bands["TYPE_2"]["minimum"], bands["TYPE_2"]["maximum"]) == (1800, 2999)
    assert (bands["TYPE_3"]["minimum"], bands["TYPE_3"]["maximum"]) == (800, 1799)
    assert bands["TYPE_4"]["maximum"] == 799


def test_no_baseline_deviation_penalty_exists(params: OpsParameters) -> None:
    """Penalising deviation would suppress the tool's core output."""
    weights = params.node("objective.weights")
    offenders = [name for name in weights if "deviation" in name or "baseline" in name]
    assert not offenders, (
        f"objective weights include {offenders}; deviations from the closest-resource "
        "baseline are the product, not an error to be penalised"
    )
