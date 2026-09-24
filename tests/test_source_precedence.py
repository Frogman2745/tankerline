"""Jurisdiction precedence between public sources.

Two of the citation eval's failures were the retriever answering a California question
from the national standard. The correction is a stable demotion applied above the index.

The tests that matter here are the ones asserting what demotion is *not*: it never drops
a result, never invents one, and never reorders within a source. A filter would have been
easier to write and would have been able to lose the only document that answers a
question. Reordering can cost a rank; filtering can cost the answer.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from tankerline.sop.precedence import (
    DEFAULT_PRECEDENCE_PATH,
    PrecedenceRule,
    SourcePrecedence,
    default_precedence,
)

GOVERNS = "CA_CISRM_2026"
YIELDS = "NWCG_PMS_505_2025"


@dataclass(frozen=True)
class FakeHit:
    source_id: str
    tag: str


def hits(*pairs: tuple[str, str]) -> list[FakeHit]:
    return [FakeHit(source_id=source, tag=tag) for source, tag in pairs]


@pytest.fixture
def precedence() -> SourcePrecedence:
    return SourcePrecedence(
        rules=(
            PrecedenceRule(
                rule_id="TEST",
                governs=GOVERNS,
                yields_to=frozenset({YIELDS}),
                jurisdiction="California",
            ),
        )
    )


def reorder(precedence: SourcePrecedence, items: list[FakeHit]) -> list[FakeHit]:
    return precedence.reorder(items, lambda hit: hit.source_id)


# ------------------------------------------------------------------ what it must not do


def test_reordering_never_drops_a_result(precedence) -> None:
    """The safety property. A filter could lose the only document that answers."""
    original = hits((YIELDS, "a"), (GOVERNS, "b"), (YIELDS, "c"), (GOVERNS, "d"))
    assert sorted(reorder(precedence, original), key=lambda h: h.tag) == sorted(
        original, key=lambda h: h.tag
    )


def test_reordering_never_invents_a_result(precedence) -> None:
    assert reorder(precedence, []) == []
    assert len(reorder(precedence, hits((YIELDS, "a")))) == 1


def test_order_within_a_source_is_preserved(precedence) -> None:
    """Demotion must not disturb the ranking the retriever produced inside each source."""
    original = hits(
        (YIELDS, "p1"), (GOVERNS, "c1"), (YIELDS, "p2"), (GOVERNS, "c2"), (YIELDS, "p3")
    )
    result = reorder(precedence, original)

    assert [h.tag for h in result if h.source_id == GOVERNS] == ["c1", "c2"]
    assert [h.tag for h in result if h.source_id == YIELDS] == ["p1", "p2", "p3"]


def test_a_yielding_source_still_answers_when_it_is_the_only_one(precedence) -> None:
    """A question only the national standard covers must still be answered by it.

    This is the case the rule is most likely to be blamed for breaking, and the reason
    demotion was chosen over exclusion.
    """
    only_federal = hits((YIELDS, "a"), (YIELDS, "b"))
    assert [h.tag for h in reorder(precedence, only_federal)] == ["a", "b"]


# ------------------------------------------------------------------ what it must do


def test_the_governing_source_outranks_the_yielding_one(precedence) -> None:
    original = hits((YIELDS, "federal"), (GOVERNS, "california"))
    assert [h.tag for h in reorder(precedence, original)] == ["california", "federal"]


def test_disabled_precedence_changes_nothing() -> None:
    original = hits((YIELDS, "a"), (GOVERNS, "b"), (YIELDS, "c"))
    assert reorder(SourcePrecedence.disabled(), original) == original


def test_a_disabled_rule_is_not_applied() -> None:
    off = SourcePrecedence(
        rules=(
            PrecedenceRule(
                rule_id="TEST",
                governs=GOVERNS,
                yields_to=frozenset({YIELDS}),
                jurisdiction="California",
                enabled=False,
            ),
        )
    )
    original = hits((YIELDS, "a"), (GOVERNS, "b"))
    assert reorder(off, original) == original


# ------------------------------------------------------------------ the shipped config


def test_the_shipped_rule_loads_and_demotes_the_national_standard() -> None:
    shipped = default_precedence()
    assert shipped.active, f"{DEFAULT_PRECEDENCE_PATH} has no enabled rule"
    assert YIELDS in shipped.demoted_sources
    assert GOVERNS not in shipped.demoted_sources


def test_the_shipped_rule_does_not_claim_the_spec_states_it() -> None:
    """The rule extends DATA_SPEC section 9; it does not quote it.

    Section 9 is a data-provenance hierarchy -- which SOURCE wins when two disagree about
    a field value. The CISRM sits at level 2 and PMS 505 at level 3, so the ordering does
    support this rule, but applying a field-value hierarchy to search-result ranking is an
    extension. This test exists because the original instruction said section 9 stated the
    rule outright, the config recorded that claim, and it was wrong. The distinction
    between "the spec says this" and "this follows from the spec" is the first thing to
    disappear when somebody tidies a config comment.
    """
    import yaml

    from tankerline.paths import resource_root

    raw = yaml.safe_load((resource_root() / DEFAULT_PRECEDENCE_PATH).read_text(encoding="utf-8"))
    provenance = raw["rules"][0]["provenance"]

    assert provenance["quotes_the_document"] is False, (
        "the config claims to quote DATA_SPEC section 9. It does not -- section 9 orders "
        "sources, not search results."
    )
    assert provenance["stated_by"] == "EXTENSION_OF_SPEC"
    assert provenance["todo_sme"] is True, "the extension still needs SME sign-off"
