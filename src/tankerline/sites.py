"""Building real ``Site`` objects from the CISRM base tables and FAA coordinates.

Two files meet here. `data/sites/cisrm_bases.yaml` says which bases exist and what they
admit; `data/sites/faa_coordinates.json` says where they are. Neither is complete alone,
and neither is ever guessed at: a base with no ingested coordinate stays without one rather
than acquiring an approximate position.

## Why an airport can become two sites

Redding appears in both the airtanker-base table and the reload-base table, and the two
rows do not agree: as an airtanker base RDD admits SEATs (`S`), as a reload base it does
not. That is a real operational distinction, so the two rows become two `Site` records
sharing one coordinate rather than one record with the codes unioned. Merging them would
silently grant SEATs a reload they are not listed for.

## Why the MAFFS table adds no sites

Every base on CISRM p.108 already appears in the p.107 tables, and p.108 prints no
approved-aircraft codes. So the MAFFS table contributes its remarks to sites that already
exist rather than creating duplicates whose compatibility would be unknown. A test asserts
the overlap still holds, so a future edition that adds a standalone MAFFS base surfaces as
a failure instead of being dropped.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from tankerline.domain.enums import (
    SOURCE_UNSPECIFIED,
    ApprovedAircraftCode,
    IdProvenance,
    Material,
    SiteOperationalStatus,
    SiteType,
)
from tankerline.domain.site import Site
from tankerline.paths import data_dir

DATA_ROOT = data_dir() / "sites"
DEFAULT_BASES_PATH = DATA_ROOT / "cisrm_bases.yaml"
DEFAULT_COORDINATES_PATH = DATA_ROOT / "faa_coordinates.json"

CISRM_SOURCE = "CA_CISRM_2026"
FAA_SOURCE = "FAA_NASR_APT_BASE_2026_09_03"

#: Prefixes keeping one airport's two roles apart.
AIRTANKER_PREFIX = "CISRM:ATB"
RELOAD_PREFIX = "CISRM:RLD"


class MissingCoordinatesError(FileNotFoundError):
    """Raised when FAA coordinates have not been ingested.

    Deliberately fatal with instructions rather than a silent fallback to positionless
    sites: a scenario built on bases with no coordinates fails in confusing ways much
    later, and an approximate coordinate would be worse than either.
    """


def load_coordinates(path: Path | None = None) -> dict[str, dict]:
    target = path or DEFAULT_COORDINATES_PATH
    if not target.exists():
        raise MissingCoordinatesError(
            f"{target} does not exist. Ingest the FAA NASR APT dataset first:\n"
            "    python scripts/ingest_faa_apt.py <APT_CSV.zip>\n"
            "Coordinates are never approximated or recalled; without the dataset there is "
            "nothing to place these bases with."
        )
    return json.loads(target.read_text(encoding="utf-8"))["airports"]


def _codes(raw: object) -> tuple[ApprovedAircraftCode, ...] | str | None:
    """Approved codes as the source states them, preserving a blank cell."""
    if raw == SOURCE_UNSPECIFIED:
        return SOURCE_UNSPECIFIED
    if not raw:
        return None
    return tuple(ApprovedAircraftCode(code) for code in raw)  # type: ignore[union-attr]


def _maffs_remarks(bases: dict) -> dict[str, str]:
    """MAFFS remarks keyed by FAA identifier."""
    return {
        row["faa_arpt_id"]: row["remarks"]
        for row in bases["maffs_bases"]["rows"]
        if row.get("faa_arpt_id")
    }


def _build(
    row: dict,
    site_type: SiteType,
    prefix: str,
    coordinates: dict[str, dict],
    maffs: dict[str, str],
) -> Site:
    arpt_id = row["faa_arpt_id"]
    position = coordinates.get(arpt_id)

    restrictions: list[str] = []
    if arpt_id in maffs:
        restrictions.append(f"MAFFS operating base (CISRM p.108): {maffs[arpt_id]}")

    field_sources: dict[str, tuple[str, ...]] = {
        "approved_aircraft_codes": (CISRM_SOURCE,),
        "site_name": (CISRM_SOURCE,),
    }
    assumption_flags = ["AVAILABLE_MATERIALS_ASSUMED_FROM_SITE_TYPE"]

    if position is not None:
        field_sources["latitude"] = (FAA_SOURCE,)
        field_sources["longitude"] = (FAA_SOURCE,)
    else:
        assumption_flags.append("COORDINATES_NOT_INGESTED")

    return Site(
        site_id=f"{prefix}:{arpt_id}",
        site_name=row["source_label"],
        site_type=site_type,
        latitude=position["latitude"] if position else None,
        longitude=position["longitude"] if position else None,
        # The source tables state no operational status, so none is asserted.
        operational_status=SiteOperationalStatus.UNKNOWN,
        temporary_site=False,
        # ASSUMPTION: an airtanker or reload base supplies retardant. That is what the site
        # type means, but the tables do not state it, so the flag above travels with it.
        available_materials=(Material.RETARDANT,),
        approved_aircraft_codes=_codes(row.get("approved_codes")),
        restrictions=tuple(restrictions),
        source_label=row["source_label"],
        faa_arpt_id=arpt_id,
        faa_site_no=position["site_id"].removeprefix("FAA:") if position else None,
        icao_id=(position or {}).get("icao_id"),
        gacc=row.get("gacc"),
        agency=row.get("agency"),
        id_provenance=IdProvenance.TRANSCRIBED_FROM_SOURCE,
        source_ids=(CISRM_SOURCE,) + ((FAA_SOURCE,) if position else ()),
        field_sources=field_sources,
        assumption_flags=tuple(assumption_flags),
    )


def load_cisrm_sites(
    bases_path: Path | None = None,
    coordinates_path: Path | None = None,
    *,
    require_coordinates: bool = True,
) -> tuple[Site, ...]:
    """Every airtanker and reload base from CISRM p.107, positioned from FAA data."""
    bases = yaml.safe_load((bases_path or DEFAULT_BASES_PATH).read_text(encoding="utf-8"))

    try:
        coordinates = load_coordinates(coordinates_path)
    except MissingCoordinatesError:
        if require_coordinates:
            raise
        coordinates = {}

    maffs = _maffs_remarks(bases)

    sites = [
        _build(row, SiteType.AIRTANKER_BASE, AIRTANKER_PREFIX, coordinates, maffs)
        for row in bases["airtanker_bases"]["rows"]
    ]
    sites += [
        _build(row, SiteType.AIRTANKER_RELOAD_BASE, RELOAD_PREFIX, coordinates, maffs)
        for row in bases["reload_bases"]["rows"]
    ]
    return tuple(sites)


def maffs_bases_not_in_p107(bases_path: Path | None = None) -> tuple[str, ...]:
    """MAFFS bases that do not appear in the p.107 tables.

    Expected to be empty. If a future CISRM edition lists a MAFFS operating base that is
    not also an airtanker or reload base, this returns it -- so the base is noticed rather
    than silently dropped by a loader that only reads p.107.
    """
    bases = yaml.safe_load((bases_path or DEFAULT_BASES_PATH).read_text(encoding="utf-8"))
    p107 = {
        row["faa_arpt_id"]
        for table in ("airtanker_bases", "reload_bases")
        for row in bases[table]["rows"]
    }
    return tuple(
        sorted(
            row["faa_arpt_id"]
            for row in bases["maffs_bases"]["rows"]
            if row.get("faa_arpt_id") and row["faa_arpt_id"] not in p107
        )
    )


def vlat_approved_sites(sites: tuple[Site, ...]) -> tuple[Site, ...]:
    """Sites carrying approved code V (CA_CISRM_2026 p.91, p.107)."""
    return tuple(
        site
        for site in sites
        if not site.compatibility_is_unspecified
        and site.approved_aircraft_codes
        and ApprovedAircraftCode.V in site.approved_aircraft_codes
    )
