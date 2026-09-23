"""The FAA ingest script.

Tested against a small fixture rather than the real 8 MB archive, so the suite stays fast
and works offline. The fixture reproduces the two properties that make the join non-trivial:
a location with no ICAO identifier, and rows the CISRM tables do not reference.
"""

from __future__ import annotations

import csv
import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import ingest_faa_apt  # noqa: E402

COLUMNS = ingest_faa_apt.REQUIRED_COLUMNS

ROWS = [
    # Chester: a real CISRM base with NO ICAO identifier. An ICAO join would drop it.
    {
        "SITE_NO": "00001.*A",
        "ARPT_ID": "O05",
        "ICAO_ID": "",
        "ARPT_NAME": "ROGERS FLD",
        "CITY": "CHESTER",
        "STATE_CODE": "CA",
        "LAT_DECIMAL": "40.2824",
        "LONG_DECIMAL": "-121.2412",
    },
    {
        "SITE_NO": "00002.*A",
        "ARPT_ID": "SBD",
        "ICAO_ID": "KSBD",
        "ARPT_NAME": "SAN BERNARDINO INTL",
        "CITY": "SAN BERNARDINO",
        "STATE_CODE": "CA",
        "LAT_DECIMAL": "34.0954",
        "LONG_DECIMAL": "-117.2349",
    },
    # An airport no CISRM table references; must not appear in the output.
    {
        "SITE_NO": "00003.*A",
        "ARPT_ID": "JFK",
        "ICAO_ID": "KJFK",
        "ARPT_NAME": "JOHN F KENNEDY INTL",
        "CITY": "NEW YORK",
        "STATE_CODE": "NY",
        "LAT_DECIMAL": "40.6398",
        "LONG_DECIMAL": "-73.7789",
    },
]


def _write_csv(path: Path) -> Path:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(COLUMNS))
        writer.writeheader()
        for row in ROWS:
            writer.writerow({column: row.get(column, "") for column in COLUMNS})
    return path


@pytest.fixture
def apt_csv(tmp_path: Path) -> Path:
    return _write_csv(tmp_path / "APT_BASE.csv")


def _run(source: Path, output: Path) -> dict:
    assert ingest_faa_apt.main([str(source), "--output", str(output)]) == 0
    return json.loads(output.read_text(encoding="utf-8"))


def test_it_resolves_referenced_airports(apt_csv, tmp_path) -> None:
    payload = _run(apt_csv, tmp_path / "out.json")
    assert set(payload["airports"]) == {"O05", "SBD"}


def test_it_ignores_airports_no_cisrm_table_references(apt_csv, tmp_path) -> None:
    payload = _run(apt_csv, tmp_path / "out.json")
    assert "JFK" not in payload["airports"]


def test_a_missing_icao_identifier_is_preserved_as_null(apt_csv, tmp_path) -> None:
    """Chester's case: the reason the join is on ARPT_ID."""
    payload = _run(apt_csv, tmp_path / "out.json")
    assert payload["airports"]["O05"]["icao_id"] is None
    assert payload["joined_on"] == "ARPT_ID"


def test_unresolved_identifiers_are_reported_not_filled_in(apt_csv, tmp_path) -> None:
    """A base the dataset does not cover stays without coordinates."""
    payload = _run(apt_csv, tmp_path / "out.json")
    assert payload["resolved_count"] == 2
    assert payload["requested_count"] == 24
    assert "RDD" in payload["unresolved_arpt_ids"]
    assert len(payload["unresolved_arpt_ids"]) == 22


def test_site_id_uses_the_faa_record_key(apt_csv, tmp_path) -> None:
    payload = _run(apt_csv, tmp_path / "out.json")
    assert payload["airports"]["SBD"]["site_id"] == "FAA:00002.*A"


def test_it_reads_the_subscription_archive(tmp_path) -> None:
    """The real download is a zip, so that path must work too."""
    csv_path = _write_csv(tmp_path / "APT_BASE.csv")
    archive = tmp_path / "APT_CSV.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.write(csv_path, "APT_BASE.csv")

    payload = _run(archive, tmp_path / "out.json")
    assert set(payload["airports"]) == {"O05", "SBD"}


def test_a_file_with_the_wrong_columns_is_refused(tmp_path) -> None:
    """Better to refuse than to emit an empty ingest that looks like a clean run."""
    wrong = tmp_path / "APT_BASE.csv"
    with wrong.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["FOO", "BAR"])
        writer.writeheader()
        writer.writerow({"FOO": "1", "BAR": "2"})

    with pytest.raises(SystemExit, match="missing expected APT_BASE columns"):
        ingest_faa_apt.main([str(wrong), "--output", str(tmp_path / "out.json")])


def test_the_committed_ingest_covers_every_cisrm_base() -> None:
    """The checked-in artefact, not the fixture: all 24 identifiers resolved."""
    payload = json.loads(
        (Path(__file__).resolve().parents[1] / "data" / "sites" / "faa_coordinates.json").read_text(
            encoding="utf-8"
        )
    )
    assert payload["unresolved_arpt_ids"] == []
    assert payload["resolved_count"] == payload["requested_count"] == 24
    assert payload["dataset_effective_date"] == "2026-09-03"
