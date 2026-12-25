"""Every supervision rule is checked against the document it cites.

This is the strongest provenance claim in the project, and the only one that does not rest
on trusting a transcription. The rules were encoded from the subject-matter expert's
reading of CISRM Chapter 50; these tests open the actual PDF and confirm that the phrases
justifying each rule really do appear on the page the rule cites.

A citation nobody checks is decoration. Worse, it is decoration that looks authoritative,
so a reader is *less* likely to verify it than an uncited claim. These tests are what stop
the citations from rotting silently as the source is revised.

They skip when the PDFs have not been fetched, because requiring a 5 MB download to run
the unit suite would be obnoxious. `scripts/fetch_sources.py` gets them.
"""

from __future__ import annotations

import pytest

from tankerline.sop.document import coverage, find_page
from tankerline.sop.provenance import (
    check_rule_anchors,
    parse_page_range,
    phrase_on_page,
)

CISRM = "CA_CISRM_2026"
PMS505 = "NWCG_PMS_505_2026"


# ------------------------------------------------------------------ page numbering


def test_printed_pages_are_not_pdf_indices(cisrm_pages) -> None:
    """The offset that makes naive citation wrong.

    CISRM front matter shifts everything by two, so the supervision chart is PDF page 91
    and prints 89. Anything that assumed they were the same would cite the wrong page
    while looking perfectly precise.
    """
    chart = find_page(cisrm_pages, 89)
    assert chart is not None
    assert chart.pdf_page != chart.printed_page
    assert chart.pdf_page == 91


def test_most_pages_declare_their_own_number(cisrm_pages, pms505_pages) -> None:
    """Not all: covers and dividers legitimately print nothing."""
    assert coverage(cisrm_pages) > 0.90
    assert coverage(pms505_pages) > 0.90


@pytest.mark.parametrize("printed", [76, 77, 79, 88, 89, 90, 91, 97, 98, 107, 108])
def test_every_cisrm_page_the_sme_cited_exists(cisrm_pages, printed) -> None:
    page = find_page(cisrm_pages, printed)
    assert page is not None, f"printed page {printed} was not found in the document"
    assert page.text.strip(), f"printed page {printed} extracted no text"


@pytest.mark.parametrize("printed", [41, 42, 98])
def test_every_pms505_page_the_sme_cited_exists(pms505_pages, printed) -> None:
    page = find_page(pms505_pages, printed)
    assert page is not None
    assert page.text.strip()


@pytest.mark.parametrize(
    ("printed", "phrase"),
    [
        (41, "Deviations from this table may be authorized by the agencies"),
        (41, "more than one other tactical aircraft on"),
        (42, "shall be over the incident"),
        (42, "used during night flying operations"),
        (51, "12 nm"),
        (98, "multiple fire starts"),
    ],
)
def test_each_pms505_page_says_what_it_is_cited_for(pms505_pages, printed, phrase) -> None:
    """A page existing is not enough. The December 2026 edition dropped a section, and what
    was printed on p.99 moved to p.98 while a p.99 still existed."""
    assert phrase_on_page(phrase, find_page(pms505_pages, printed))


def test_a_page_with_no_printed_number_cites_its_pdf_index(cisrm_pages) -> None:
    """Better an honest 'pdf:3' than an invented printed number."""
    unnumbered = [p for p in cisrm_pages if not p.has_printed_number]
    assert unnumbered, "expected at least a cover page with no printed number"
    assert unnumbered[0].citation_page.startswith("pdf:")


# ------------------------------------------------------------------ the rule anchors


def test_every_rule_carries_source_anchors(ruleset) -> None:
    """A rule with no anchors has an uncheckable citation."""
    missing = [rule.rule_id for rule in ruleset.rules if not rule.source_anchors]
    assert not missing, f"rules with no verifiable anchor: {missing}"


def test_every_anchor_appears_on_its_cited_page(ruleset, cisrm_pages) -> None:
    """The headline check: encoded rules still match the primary source."""
    checks = check_rule_anchors(ruleset.rules, {CISRM: cisrm_pages})
    assert checks, "no anchors were checked"

    failures = [check.describe() for check in checks if not check.ok]
    assert not failures, "rule citations have drifted from the source:\n  " + "\n  ".join(failures)


def test_the_anchor_check_can_actually_fail(cisrm_pages) -> None:
    """Guards against a check that passes because it matches everything."""
    chart = find_page(cisrm_pages, 89)
    assert phrase_on_page("Airtanker not IA rated", chart)
    assert not phrase_on_page("aircraft must be painted chartreuse", chart)


# ------------------------------------------------- the source says what the rules encode


def test_the_chart_excludes_night_operations(cisrm_pages) -> None:
    """The footnote behind applies_to_night_ops: false on every rule (D-004)."""
    page = find_page(cisrm_pages, 90)
    assert phrase_on_page("does not apply to Night Aviation Operations", page)


def test_the_source_states_the_nearest_base_light_times_rule(cisrm_pages) -> None:
    """Behind timeline.py resolving light times from the nearest airtanker base."""
    page = find_page(cisrm_pages, 90)
    assert phrase_on_page(
        "use the official sunrise, start-up, cutoff, and sunset times of the Airtanker "
        "Base nearest the fire",
        page,
    )


def test_the_source_states_the_asm_dual_role(cisrm_pages) -> None:
    """Behind ASM satisfying both LEAD and ATGS requirements."""
    page = find_page(cisrm_pages, 90)
    assert phrase_on_page(
        "An ASM can perform Lead Plane duties and Air Attack duties at the same time", page
    )


def test_the_source_states_the_seat_sunset_deadline(cisrm_pages) -> None:
    """Behind seat_on_ground_by_sunset_plus_minutes, which is a hard deadline rather
    than a supervision rule."""
    page = find_page(cisrm_pages, 89)
    assert phrase_on_page("SEATs are required to be", page)
    assert phrase_on_page("hour after sunset", page)


def test_the_requested_row_requires_both_roles(cisrm_pages) -> None:
    """The conjunction behind D-005's nested requirements.

    The row reads "When requested by ... Required Required" — both columns, which a flat
    disjunction could not express.
    """
    page = find_page(cisrm_pages, 89)
    assert phrase_on_page("When requested by airtanker, ATGS, Lead, ATCO, or ASM", page)
    assert phrase_on_page("Required Required", page)


def test_the_congested_area_row_states_a_fallback(cisrm_pages) -> None:
    """The permitted substitute behind D-005's fallback slot.

    "Order" in the Lead column and "May use if no Lead/ATCO/ASM" in the ATGS column is a
    preference with a substitute, not a four-way disjunction.
    """
    page = find_page(cisrm_pages, 89)
    assert phrase_on_page("Retardant drops in congested", page)
    assert phrase_on_page("May use if no", page)


def test_the_level_2_seat_row_counts_other_tactical_aircraft(cisrm_pages) -> None:
    """Behind D-006: this row counts tactical aircraft, not aircraft."""
    page = find_page(cisrm_pages, 89)
    assert phrase_on_page("more than one other tactical aircraft on", page)


def test_the_three_plus_rule_says_should_not_shall(cisrm_pages) -> None:
    """Why CA_GENERAL_THREE_PLUS is RECOMMENDED rather than required (D-004)."""
    page = find_page(cisrm_pages, 89)
    assert phrase_on_page(
        "three or more aircraft over/assigned to them should have aerial supervision", page
    )


# ------------------------------------------------------------------ page range parsing


@pytest.mark.parametrize(
    ("citation", "expected"),
    [
        ("89", (89,)),
        ("89-90", (89, 90)),
        ("107", (107,)),
        ("41, 42", (41, 42)),
        ("89–90", (89, 90)),
        ("", ()),
        ("pdf:12", ()),
    ],
)
def test_page_ranges_parse(citation, expected) -> None:
    assert parse_page_range(citation) == expected
