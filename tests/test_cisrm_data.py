"""Fidelity of the transcribed CISRM base tables.

A transcription that drifts is worse than no transcription, because it still looks
authoritative. These tests pin the cases where the temptation to "clean up" the source is
strongest.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

BASES_PATH = Path(__file__).resolve().parents[1] / "data" / "sites" / "cisrm_bases.yaml"


@pytest.fixture(scope="module")
def bases() -> dict:
    return yaml.safe_load(BASES_PATH.read_text(encoding="utf-8"))


def test_airtanker_and_reload_tables_are_complete(bases: dict) -> None:
    assert len(bases["airtanker_bases"]["rows"]) == 19
    assert len(bases["reload_bases"]["rows"]) == 6
    assert len(bases["maffs_bases"]["rows"]) == 10


def test_tables_cite_their_own_pages(bases: dict) -> None:
    assert bases["airtanker_bases"]["source_page"] == "107"
    assert bases["reload_bases"]["source_page"] == "107"
    assert bases["maffs_bases"]["source_page"] == "108"


def test_redding_label_keeps_the_sources_typography(bases: dict) -> None:
    """The source prints 'T95' without a hyphen. Normalising it would be a silent edit."""
    row = next(r for r in bases["airtanker_bases"]["rows"] if r["faa_arpt_id"] == "RDD")
    assert row["source_label"] == "T-94, T95 Redding (RDD)"
    assert "T-95" not in row["source_label"]


def test_bishop_blank_cell_is_not_an_empty_approved_set(bases: dict) -> None:
    """A blank cell states neither a restriction nor a permission.

    Reading it as 'nothing approved' invents a restriction the source does not make;
    reading it as 'everything approved' invents a permission. Either would be a fabricated
    operational fact.
    """
    bishop = next(r for r in bases["reload_bases"]["rows"] if r["faa_arpt_id"] == "BIH")
    assert bishop["approved_codes"] == "SOURCE_UNSPECIFIED"
    assert bishop["approved_codes"] != []


def test_vlat_approved_bases_are_exactly_those_carrying_code_v(bases: dict) -> None:
    """CA_CISRM_2026 p.91, p.107: a VLAT reloads only where VLAT is approved."""
    vlat_airtanker = {
        r["faa_arpt_id"]
        for r in bases["airtanker_bases"]["rows"]
        if isinstance(r["approved_codes"], list) and "V" in r["approved_codes"]
    }
    vlat_reload = {
        r["faa_arpt_id"]
        for r in bases["reload_bases"]["rows"]
        if isinstance(r["approved_codes"], list) and "V" in r["approved_codes"]
    }
    assert vlat_airtanker == {"SBD", "SMX"}
    assert vlat_reload == {"MCC"}


def test_maffs_identifiers_are_marked_as_a_crosswalk(bases: dict) -> None:
    """CISRM p.108 prints no FAA identifiers, so every one here is a cross-reference."""
    for row in bases["maffs_bases"]["rows"]:
        assert row["id_provenance"] == "FAA_APT_BASE_CROSSWALK", (
            f"{row['airport_name']} must not imply its FAA id was transcribed from p.108"
        )


def test_approved_code_legend_matches_the_source(bases: dict) -> None:
    assert bases["aircraft_code_legend"] == {
        "S2": "CAL FIRE Air Tanker",
        "L": "Large Air Tanker (LAT)",
        "M": "MAFFS",
        "S": "Single Engine Air Tanker (SEAT)",
        "V": "Very Large Air Tanker (VLAT)",
    }


def test_maffs_remark_legend_matches_the_source(bases: dict) -> None:
    assert bases["maffs_remark_legend"] == {"R": "Reload", "H": "Hub", "F": "Full Activation"}


def test_no_coordinates_are_stored_in_the_transcription(bases: dict) -> None:
    """Coordinates come from the FAA dataset, never from the CISRM table or from memory."""
    for table in ("airtanker_bases", "reload_bases", "maffs_bases"):
        for row in bases[table]["rows"]:
            assert "latitude" not in row and "longitude" not in row, (
                f"{table} carries coordinates; they belong to FAA_NASR_APT_BASE, joined "
                "on ARPT_ID by scripts/ingest_faa_apt.py"
            )
