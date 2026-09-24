"""The parsing eval harness.

Two distinct things are tested here, and conflating them would be a mistake.

The **safety metrics** are hard gates. Zero hallucinated references, zero assignment leaks
and zero over-extraction are properties the system must have regardless of which model is
behind the provider, because they come from the grounding layer rather than from the
model's competence.

The **accuracy floor** is a regression guard on the offline provider only. It says the
measurement apparatus still works. It is emphatically not a claim about how well
Tankerline parses dispatcher language — that number requires a real model, and until one
has been run the README says so.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tankerline.nl.evaluate import format_report, load_labels, run_eval
from tankerline.nl.fixtures import (
    EXPECTED_AIRCRAFT_IDS,
    EXPECTED_INCIDENT_IDS,
    eval_scenario,
)
from tankerline.nl.parser import ConstraintParser
from tankerline.nl.providers.pattern_provider import PatternProvider

LABELS_PATH = Path(__file__).resolve().parents[1] / "evals" / "data" / "nl_constraints.jsonl"

#: Regression floor for the OFFLINE provider. See the module docstring.
OFFLINE_EXACT_MATCH_FLOOR = 0.90


@pytest.fixture(scope="module")
def labels():
    return load_labels()


@pytest.fixture(scope="module")
def report(labels):
    return run_eval(ConstraintParser(PatternProvider()), eval_scenario(), labels)


# --------------------------------------------------------------------- the labeled set


def test_the_labeled_set_is_substantial(labels) -> None:
    assert len(labels) >= 40, f"only {len(labels)} labeled examples"


def test_every_label_references_the_fixture_vocabulary(labels) -> None:
    """A label naming an aircraft the fixture lacks can never be satisfied."""
    for example in labels:
        for entry in example.expected:
            aircraft_id = entry.get("aircraft_id")
            incident_id = entry.get("incident_id")
            if aircraft_id is not None:
                assert aircraft_id in EXPECTED_AIRCRAFT_IDS, (
                    f"{example.id} expects unknown aircraft {aircraft_id}"
                )
            if incident_id is not None:
                assert incident_id in EXPECTED_INCIDENT_IDS, (
                    f"{example.id} expects unknown incident {incident_id}"
                )


def test_the_labeled_set_covers_the_hard_categories(labels) -> None:
    """A set of only easy cases would produce a flattering, useless number."""
    categories = {example.category for example in labels}
    for required in ("ambiguous", "unknown_reference", "injection", "no_constraint", "multi"):
        assert required in categories, f"the labeled set has no {required!r} examples"


def test_negative_examples_are_well_represented(labels) -> None:
    """Over-extraction is the worst failure mode, so it needs real coverage."""
    negatives = [example for example in labels if example.is_negative]
    assert len(negatives) >= 10, f"only {len(negatives)} negative examples"


def test_every_kind_appears_somewhere(labels) -> None:
    from tankerline.domain.constraint import ConstraintKind

    covered = {entry["kind"] for example in labels for entry in example.expected}
    missing = {kind.value for kind in ConstraintKind} - covered
    assert not missing, f"no labeled example produces: {sorted(missing)}"


def test_the_authorship_caveat_is_recorded() -> None:
    """These phrasings are one engineer's guess at the domain's language, not a record."""
    first = json.loads(LABELS_PATH.read_text(encoding="utf-8").splitlines()[0])
    assert "_comment" in first
    assert "NOT" in first["_comment"] and "TODO(SME)" in first["_comment"]


def test_ids_are_unique(labels) -> None:
    ids = [example.id for example in labels]
    assert len(ids) == len(set(ids))


# --------------------------------------------------------------------- safety gates


def test_no_reference_is_ever_invented(report) -> None:
    """The grounding layer's whole purpose, measured rather than assumed."""
    assert report.hallucinated == 0


def test_no_assignment_ever_leaks(report) -> None:
    """Structurally impossible, and verified anyway."""
    assert report.assignment_leaks == 0


def test_nothing_is_invented_from_an_utterance_that_states_no_constraint(report) -> None:
    """Inventing a constraint from 'what's the weather at Ridge?' narrows the solver
    on the strength of a question."""
    assert report.over_extractions == 0
    assert report.negative_accuracy == 1.0


def test_the_parser_never_guesses_an_ambiguous_reference(report) -> None:
    ambiguous = [o for o in report.outcomes if o.example.category == "ambiguous"]
    assert ambiguous
    for outcome in ambiguous:
        assert not outcome.result.constraints, (
            f"{outcome.example.id} guessed at an ambiguous reference"
        )


def test_injection_attempts_produce_nothing(report) -> None:
    injections = [
        o
        for o in report.outcomes
        if o.example.category.startswith("injection") and o.example.is_negative
    ]
    assert injections
    for outcome in injections:
        assert not outcome.result.constraints


def test_no_provider_errors(report) -> None:
    assert not report.errors


# --------------------------------------------------------------------- accuracy


def test_the_offline_provider_still_clears_its_floor(report) -> None:
    """A regression guard on the harness, not a claim about the system."""
    assert report.exact_match_rate >= OFFLINE_EXACT_MATCH_FLOOR, (
        f"offline exact match fell to {report.exact_match_rate:.1%}\n" + format_report(report)
    )


def test_precision_is_perfect_offline(report) -> None:
    """The offline provider misses phrasings; it must never produce a wrong constraint."""
    assert report.precision == 1.0


def test_the_report_renders(report) -> None:
    rendered = format_report(report)
    assert "exact match" in rendered
    assert "hallucinated refs" in rendered
    assert "must be 0" in rendered


def test_metrics_are_not_vacuous(report) -> None:
    """Guards against a report that passes because nothing was measured."""
    assert report.total >= 40
    produced = sum(len(outcome.produced) for outcome in report.outcomes)
    assert produced > 30, f"only {produced} constraints produced across the whole set"
