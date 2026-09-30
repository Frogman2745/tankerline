"""Every deviation says something a reader can act on.

The comparison against the closest-resource baseline is the tool's core after-action output,
so a deviation whose reason is "no single cause was isolated" is the one row on the page that
wastes the reader's time. It was 36 of 171 deviations across the corpus -- 21% -- and three
of the four on seed 100, the board an SME judged.

UNEXPLAINED is still the right answer when nothing is known, and it is deliberately still
reachable. What changed is that "the aircraft went to other fires" stopped being classed as
nothing known: the causal rungs above it claim a reason and only fire when the evidence
supports one, while REDEPLOYED_ACROSS_INCIDENTS claims only what was observed and names the
destinations.
"""

from __future__ import annotations

from collections import Counter

import pytest

from tankerline.domain.enums import DeviationReason
from tankerline.generator.synthetic import generate_scenario
from tankerline.run import run_allocation

SWEEP = range(120)


@pytest.fixture(scope="module")
def corpus(params, ruleset):
    rows = []
    for seed in SWEEP:
        for deviation in run_allocation(generate_scenario(seed), params, ruleset).deviations:
            rows.append((seed, deviation))
    return rows


def test_the_corpus_actually_produces_deviations(corpus) -> None:
    """Vacuity guard: every assertion below is empty if the two engines always agree."""
    assert len(corpus) >= 50, (
        f"only {len(corpus)} deviations across {len(SWEEP)} seeds; these tests would pass "
        "on a corpus where the baseline and the optimizer never disagree"
    )


def test_no_deviation_in_the_corpus_is_unexplained(corpus) -> None:
    """Was 36 of 171. The two redeployment rungs took it to zero."""
    unexplained = [
        (seed, d.incident_id) for seed, d in corpus if d.reason is DeviationReason.UNEXPLAINED
    ]
    counts = Counter(d.reason.value for _, d in corpus)
    assert not unexplained, (
        f"{len(unexplained)} of {len(corpus)} deviations explain nothing, e.g. "
        f"{unexplained[:5]}. Distribution: {dict(counts)}"
    )


def test_every_explanation_names_something_concrete(corpus) -> None:
    """A reason with no aircraft and no number is a sentence, not an explanation."""
    vague = []
    for seed, deviation in corpus:
        text = deviation.explanation
        names_aircraft = "SYN-AC-" in text
        names_incident = "SYN-INC-" in text
        has_number = any(ch.isdigit() for ch in text)
        if not (names_aircraft or names_incident or has_number):
            vague.append((seed, deviation.incident_id, text))
    assert not vague, f"explanations with nothing concrete in them: {vague[:3]}"


def test_a_redeployment_names_where_the_aircraft_went(corpus) -> None:
    redeployed = [d for _, d in corpus if d.reason is DeviationReason.REDEPLOYED_ACROSS_INCIDENTS]
    assert redeployed, "no redeployment in the corpus, so this rung is untested"
    for deviation in redeployed:
        assert "SYN-AC-" in deviation.explanation, (
            f"a redeployment that names no aircraft: {deviation.explanation!r}"
        )
        assert "SYN-INC-" in deviation.explanation, (
            f"a redeployment that names no destination: {deviation.explanation!r}"
        )


def test_the_causal_rungs_still_outrank_the_observational_one(corpus) -> None:
    """REDEPLOYED is the fallback, not the answer to everything.

    If it swallowed the cases above it the comparison would get *less* informative while
    looking like it improved -- every deviation explained, none of them by a cause.
    """
    counts = Counter(d.reason.value for _, d in corpus)
    causal = (
        counts.get("DEMAND_CAP_REACHED", 0)
        + counts.get("HIGHER_VALUE_AT_RISK_ELSEWHERE", 0)
        + counts.get("ORDER_TYPE_MATCH", 0)
        + counts.get("NO_DIVERT_PROTECTED", 0)
        + counts.get("DUTY_OR_DAYLIGHT_LIMIT", 0)
    )
    observational = counts.get("REDEPLOYED_ACROSS_INCIDENTS", 0)
    assert causal > observational, (
        f"the observational rung ({observational}) now outnumbers every causal rung "
        f"combined ({causal}); it is absorbing cases that had a real reason. {dict(counts)}"
    )


def test_unexplained_is_a_defensive_branch_and_still_behaves() -> None:
    """It is no longer reachable through `build_deviations`, and that is worth stating.

    Trace the ladder with the two redeployment rungs in place. A deviation exists only when
    the aircraft sets differ, so `removed` or `added` is non-empty. Every added aircraft was
    either somewhere else in the baseline (REDEPLOYED) or nowhere (ORDER_TYPE_MATCH). Every
    removed aircraft is either somewhere else in the optimized plan (HIGHER_VALUE or
    REDEPLOYED) or nowhere (NO_DIVERT_PROTECTED or DUTY_OR_DAYLIGHT_LIMIT). No case falls
    through.

    I looked at deleting the branch, since this repository treats a dead enum value as a
    defect and one was removed for that reason earlier. It stays because it is a FALLBACK,
    not a feature: the ladder above it will grow and change, and the failure it guards
    against is a future rung that stops matching, where returning nothing at all would be
    worse than admitting ignorance. This test exercises the branch directly so it cannot rot
    unnoticed, and asserts nothing about whether the corpus reaches it -- the test above
    already asserts the corpus does not.
    """
    from tankerline.compare import _infer_reason
    from tankerline.config.parameters import OpsParameters
    from tankerline.config.rules import RuleSet
    from tankerline.solver.context import build_context

    scenario = generate_scenario(13)
    ctx = build_context(scenario, OpsParameters.load(), RuleSet.load())
    result = run_allocation(scenario)

    reason, text = _infer_reason(
        ctx,
        scenario.incidents[0].incident_id,
        result.baseline_plan,
        result.optimized_plan,
        removed=(),
        added=(),
    )
    assert reason is DeviationReason.UNEXPLAINED
    assert "no single cause" in text
