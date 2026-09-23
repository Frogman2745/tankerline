"""Ingest base coordinates from the FAA NASR APT_BASE dataset.

    python scripts/ingest_faa_apt.py path/to/APT_BASE.csv
    python scripts/ingest_faa_apt.py path/to/03_Sep_2026_APT_CSV.zip

Coordinates for CISRM bases come from this dataset and from nowhere else. They are never
recalled from memory, approximated, or geocoded from a place name -- an airport reference
point is a surveyed figure, and a remembered one is a guess wearing its clothes.

The join is on ARPT_ID, never on ICAO_ID alone: locations such as Chester (O05) carry no
four-character ICAO identifier in this dataset, so an ICAO join would silently drop them.
SITE_NO is retained as the authoritative record key.

The dataset is a large redistributable-by-the-FAA archive, so it is NOT committed. This
script is the reproducible bridge between it and the repository.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import zipfile
from collections.abc import Iterator
from datetime import date
from io import TextIOWrapper
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
BASES_PATH = REPO_ROOT / "data" / "sites" / "cisrm_bases.yaml"
OUTPUT_PATH = REPO_ROOT / "data" / "sites" / "faa_coordinates.json"

SOURCE_ID = "FAA_NASR_APT_BASE_2026_09_03"
DATASET_EFFECTIVE_DATE = "2026-09-03"

#: Columns carried through, per the source specification.
REQUIRED_COLUMNS = (
    "EFF_DATE",
    "SITE_NO",
    "ARPT_ID",
    "ICAO_ID",
    "ARPT_NAME",
    "CITY",
    "STATE_CODE",
    "COUNTRY_CODE",
    "LAT_DECIMAL",
    "LONG_DECIMAL",
    "ARPT_STATUS",
    "FACILITY_USE_CODE",
    "SURVEY_METHOD_CODE",
    "ARPT_PSN_SOURCE",
    "POSITION_SRC_DATE",
)


def wanted_arpt_ids() -> set[str]:
    """Every FAA identifier the CISRM tables reference."""
    bases = yaml.safe_load(BASES_PATH.read_text(encoding="utf-8"))
    ids: set[str] = set()
    for table in ("airtanker_bases", "reload_bases", "maffs_bases"):
        for row in bases[table]["rows"]:
            if row.get("faa_arpt_id"):
                ids.add(row["faa_arpt_id"])
    return ids


def rows_from(path: Path) -> Iterator[dict[str, str]]:
    """Stream APT_BASE rows from a CSV file or from the subscription archive."""
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            names = [n for n in archive.namelist() if n.upper().endswith("APT_BASE.CSV")]
            if not names:
                raise SystemExit(f"{path} contains no APT_BASE.csv")
            with archive.open(names[0]) as handle:
                yield from csv.DictReader(TextIOWrapper(handle, encoding="utf-8-sig"))
        return

    with path.open(encoding="utf-8-sig", newline="") as handle:
        yield from csv.DictReader(handle)


def normalise(row: dict[str, str]) -> dict[str, object]:
    """One FAA record, reduced to the fields Tankerline uses."""
    return {
        "site_id": f"FAA:{row['SITE_NO']}",
        "faa_arpt_id": row["ARPT_ID"],
        "icao_id": row.get("ICAO_ID") or None,
        "name": row["ARPT_NAME"],
        "city": row.get("CITY", ""),
        "state": row.get("STATE_CODE", ""),
        "latitude": float(row["LAT_DECIMAL"]),
        "longitude": float(row["LONG_DECIMAL"]),
        "status": row.get("ARPT_STATUS", ""),
        "facility_use_code": row.get("FACILITY_USE_CODE", ""),
        "survey_method_code": row.get("SURVEY_METHOD_CODE", ""),
        "position_source": row.get("ARPT_PSN_SOURCE", ""),
        "position_source_date": row.get("POSITION_SRC_DATE", ""),
        "effective_date": row.get("EFF_DATE", ""),
        "coordinate_source": "FAA_NASR_APT_BASE",
        "dataset_effective_date": DATASET_EFFECTIVE_DATE,
        "source_ids": [SOURCE_ID],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="APT_BASE.csv or the APT CSV subscription zip")
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args(argv)

    if not args.source.exists():
        raise SystemExit(f"{args.source} does not exist")

    wanted = wanted_arpt_ids()
    found: dict[str, dict[str, object]] = {}
    checked_columns = False

    for row in rows_from(args.source):
        if not checked_columns:
            missing = [c for c in REQUIRED_COLUMNS if c not in row]
            if missing:
                raise SystemExit(
                    f"{args.source} is missing expected APT_BASE columns: {missing}. "
                    "Confirm this is the APT_BASE.csv from the NASR APT subscription."
                )
            checked_columns = True

        arpt_id = row.get("ARPT_ID")
        if arpt_id in wanted and arpt_id not in found:
            found[arpt_id] = normalise(row)

    missing = sorted(wanted - set(found))

    payload = {
        "source_id": SOURCE_ID,
        "dataset_effective_date": DATASET_EFFECTIVE_DATE,
        "ingested_on": date.today().isoformat(),
        "joined_on": "ARPT_ID",
        "join_note": (
            "Joined on ARPT_ID, not ICAO_ID: locations such as Chester (O05) carry no "
            "four-character ICAO identifier in this dataset."
        ),
        "requested_count": len(wanted),
        "resolved_count": len(found),
        "unresolved_arpt_ids": missing,
        "airports": dict(sorted(found.items())),
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    print(f"resolved {len(found)}/{len(wanted)} CISRM identifiers -> {args.output}")
    if missing:
        # Reported, never filled in. A base whose coordinates cannot be resolved stays
        # without coordinates rather than acquiring approximate ones.
        print(f"UNRESOLVED (left without coordinates): {', '.join(missing)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
