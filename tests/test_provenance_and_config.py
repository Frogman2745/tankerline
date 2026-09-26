"""Provenance and configuration discipline.

These tests enforce the project's central promise about data: that no operational figure
is stated as fact without a source, and that an unverified source is never presented as
authoritative.
"""

from __future__ import annotations

import pytest

from tankerline.config.parameters import OpsParameters
from tankerline.domain.enums import SourceType, VerificationStatus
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
        # SME-supplied from CAL FIRE's published OV-10 page, spot-check still open. A
        # figure is not verified because a knowledgeable person quoted it.
        "CAL_FIRE_PUBLISHED_SPECIFICATION",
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
        "night_operations.max_flight_time_from_host_base_minutes",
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


def test_no_sme_judgment_without_a_recorded_quote() -> None:
    """Crediting a value to the SME requires evidence that they said it.

    THE FAILURE THIS PREVENTS has already happened twice in this repository, in different
    disguises. The source catalog claimed `verified_by: SME` for page anchors an AI
    assistant had checked. A route factor was labelled SME_JUDGMENT on one wing and
    carried across to the other, where nobody had said anything at all.

    Both were caught late, and the second was caught by a test that checks LABELS -- which
    cannot tell a true attribution from a false one. This one checks EVIDENCE: every
    SME_JUDGMENT value must carry the verbatim message it came from and the date. It is
    still possible to fabricate a quote, but it is no longer possible to do it by
    accident, and a reviewer has something to check against.
    """
    import yaml

    from tankerline.paths import resource_root

    raw = yaml.safe_load(
        (resource_root() / "config" / "ops_parameters.yaml").read_text(encoding="utf-8")
    )

    unevidenced: list[str] = []

    def walk(node, path: str) -> None:
        if not isinstance(node, dict):
            return
        if "value" in node and not isinstance(node["value"], dict):
            if node.get("source") == "SME_JUDGMENT":
                quote = str(node.get("sme_quote", "")).strip()
                date = str(node.get("sme_date", "")).strip()
                if not quote or not date:
                    unevidenced.append(path)
            return
        for key, child in node.items():
            walk(child, f"{path}.{key}" if path else key)

    walk(raw.get("parameters", {}), "")

    assert not unevidenced, (
        "these values are credited to the SME with no recorded quote or date:\n  "
        + "\n  ".join(unevidenced)
        + "\n\nEither record the message they said it in, or label the value "
        "MODEL_ASSUMPTION. An attribution nobody can check is worse than no attribution, "
        "because it reads as authority."
    )


def test_the_sme_evidence_test_would_catch_a_bare_attribution() -> None:
    """Proves the test above is not vacuous.

    A guard that has never been seen to fail is a hypothesis. This constructs the exact
    defect -- an SME_JUDGMENT with no quote -- and confirms the walk finds it.
    """
    fabricated = {
        "parameters": {
            "geometry": {
                "route_factor": {"value": 1.15, "source": "SME_JUDGMENT"},
            }
        }
    }

    found: list[str] = []

    def walk(node, path: str) -> None:
        if not isinstance(node, dict):
            return
        if "value" in node and not isinstance(node["value"], dict):
            if node.get("source") == "SME_JUDGMENT" and not node.get("sme_quote"):
                found.append(path)
            return
        for key, child in node.items():
            walk(child, f"{path}.{key}" if path else key)

    walk(fabricated["parameters"], "")
    assert found == ["geometry.route_factor"], (
        "the evidence check does not detect a bare SME attribution"
    )


def test_the_readme_placeholder_count_is_the_real_one() -> None:
    """The README said "60 of 75" while the inventory said 79 of 110.

    Nobody wrote a wrong number: the count grew as supervision endurance, wind limits and
    recovery were modelled, and the sentence stayed still. That is how every stale claim
    in this repository has happened, and it is the one kind of error a reader cannot
    detect, because a confident wrong number looks exactly like a confident right one.

    This does not pin the count. It pins the README to the count.
    """
    import re
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "scripts/todo_sme.py"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    match = re.search(r"(\d+) of (\d+) parameters await SME verification", result.stdout)
    assert match, f"todo_sme.py no longer prints a count:\n{result.stdout[-500:]}"
    awaiting, total = match.group(1), match.group(2)

    readme = (root / "README.md").read_text(encoding="utf-8")
    table_claim = r"awaiting SME verification \| \*\*(\d+) of (\d+)\*\*"
    claimed = set(re.findall(r"(\d+) of (\d+) (?:operational )?parameters", readme))
    claimed |= set(re.findall(table_claim, readme))
    wrong = {pair for pair in claimed if pair != (awaiting, total)}
    assert not wrong, (
        f"README claims {sorted(wrong)} placeholders; scripts/todo_sme.py counts "
        f"{awaiting} of {total}"
    )


# ------------------------------------------- interview evidence is not a specification


def test_no_interview_sourced_value_is_used_as_a_specification(
    params: OpsParameters, catalog: SourceCatalog
) -> None:
    """An operator's recollection is corroborating context, never a number to build on.

    A 2020 FAA podcast records CAL FIRE's Tactical Air Operations Division Chief describing
    an OV-10 mission as roughly four to five hours on one tank. That brackets the published
    240 to 330 minute figures, which is why it is worth recording at all -- and it is exactly
    the kind of quote that becomes a parameter if nobody stops it. "Four to five hours" is a
    range, not a limit, and a fuel budget built on the upper end would authorise a sortie the
    aircraft cannot finish.

    So the restriction is a FIELD on the source record rather than a note, because a note
    cannot be tested. This walks every parameter and fails if any draws its value from a
    record where `use_as_aircraft_specification` is False.
    """
    restricted = {
        record.source_id for record in catalog.sources if not record.use_as_aircraft_specification
    }
    assert restricted, (
        "no source is marked unusable as a specification, so this test cannot fail and "
        "proves nothing; the FAA podcast record is supposed to be one"
    )

    offenders = [
        parameter.path for parameter in params.iter_leaves() if parameter.source in restricted
    ]
    assert not offenders, (
        f"{offenders} take their value from {restricted}, which is corroborating context "
        "only. An operator describing a typical sortie is not an endurance specification."
    )


def test_the_interview_is_recorded_rather_than_discarded(catalog: SourceCatalog) -> None:
    """Keeping it matters as much as not using it.

    Discarding the interview would lose the one piece of independent evidence that the
    published figures are plausible. It corroborates 240-330 minutes from a different kind
    of source, which is worth more than either the number or the quote alone.
    """
    record = next(s for s in catalog.sources if s.source_id == "FAA_PODCAST_NETTLES_2020")
    assert record.source_type is SourceType.OPERATOR_INTERVIEW
    assert record.use_as_aircraft_specification is False
    assert "CORROBORATING CONTEXT ONLY" in record.notes.upper()
    assert "four to five hours" in record.notes


def test_the_interview_guard_would_catch_a_real_violation(catalog: SourceCatalog) -> None:
    """Proves the walk finds an offender, rather than passing because it found nothing.

    The same vacuity trap as the SME-quote check below: a test that scans a clean tree and
    reports success looks identical to one whose scan is broken.
    """
    restricted = {
        record.source_id for record in catalog.sources if not record.use_as_aircraft_specification
    }
    fabricated = OpsParameters(
        {
            "parameters": {
                "supervision": {
                    "fuel_budget": {
                        "aircraft_endurance": {
                            "CAL_FIRE_OV10A": {
                                "gross_endurance_minutes_before_reserve": {
                                    "value": 300,
                                    "source": "FAA_PODCAST_NETTLES_2020",
                                }
                            }
                        }
                    }
                }
            }
        }
    )
    offenders = [p.path for p in fabricated.iter_leaves() if p.source in restricted]
    assert offenders == [
        "supervision.fuel_budget.aircraft_endurance.CAL_FIRE_OV10A"
        ".gross_endurance_minutes_before_reserve"
    ], offenders
