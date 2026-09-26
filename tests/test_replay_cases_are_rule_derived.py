"""A replay case must follow from the rules, never from a plan the model produced.

THE FAILURE THIS PREVENTS. The previous engineer set asserted things like "CA_MAFFS fires on
SYN-INC-03" and "the VLAT ends up on SYN-INC-00" -- claims about which incident the optimizer
happened to choose. When the decision window, the fuel budget and the held state landed, the
plans moved and 5 of 6 cases disagreed. Nothing was wrong with the model; the cases had been
transcribed from its output, so they measured whether the output had changed rather than
whether the rules were being followed.

A transcribed case and a derived case are indistinguishable while the model sits still. They
come apart the moment it makes a different but equally legal choice, which is what the
perturbation below manufactures on purpose.
"""

from __future__ import annotations

import pytest
import yaml

from tankerline.config.parameters import DEFAULT_PARAMETERS_PATH, OpsParameters
from tankerline.config.rules import RuleSet
from tankerline.replay.case import Authorship, JudgmentKind, load_cases
from tankerline.replay.score import Outcome, run_replay

#: Weights that change which fire the optimizer favours without changing any rule, limit or
#: aircraft property. A rule-derived case cannot notice; a transcribed one falls over.
PERTURBATIONS: dict[str, dict[str, int]] = {
    # MEASURED TO MOVE A PLAN, which is not the same as chosen to sound plausible. Four
    # weightings that moved no plan on any case seed were tried and dropped -- including
    # requested_type_match at four million -- because a perturbation that changes nothing
    # makes the test below pass for the wrong reason. See
    # test_the_perturbations_actually_move_the_plans.
    "priority dominates": {"value_at_risk.weights.priority_multiplier": 200},
    "everything is equally valuable": {"value_at_risk.weights.base": 400},
    "initial attack dominates": {"value_at_risk.weights.initial_attack_bonus": 400},
    "diverting is nearly free": {"objective.weights.divert_penalty": 1},
    "capacity outweighs the rest": {"objective.weights.delivered_capacity": 4},
}


def _params_with(overrides: dict[str, int]) -> OpsParameters:
    raw = yaml.safe_load(DEFAULT_PARAMETERS_PATH.read_text(encoding="utf-8"))
    for dotted, value in overrides.items():
        node = raw["parameters"]
        for part in dotted.split("."):
            node = node[part]
        node["value"] = value
    return OpsParameters(raw)


@pytest.mark.parametrize("label", sorted(PERTURBATIONS))
def test_every_case_still_agrees_under_a_different_but_legal_plan(label) -> None:
    """The test Instruction 1 asked for: fails if an expected value came from a plan.

    Only the objective is perturbed. No rule, no limit, no aircraft property and no scenario
    input changes, so every case's premise is untouched and every case must still hold. What
    does change is which legal plan the solver prefers -- so a case that was really recording
    one particular plan now scores against a different one and breaks.
    """
    params = _params_with(PERTURBATIONS[label])
    report = run_replay(load_cases(), params=params, ruleset=RuleSet.load())

    # ENGINEER CASES ONLY, and the exemption is the point rather than a convenience.
    #
    # This test catches a case transcribed from output instead of derived from a rule, and
    # only engineer cases are supposed to be rule-derived. An SME case that disagrees is
    # doing its job: it says the model is wrong about something no rule settles. Requiring
    # SME cases to agree under perturbation would require them to agree at all, which would
    # make the whole eval unable to report the one thing it exists to find.
    broken = [
        (scored.case_id, scored.judgment.kind.value, scored.observed)
        for bucket in report.buckets.values()
        for scored in bucket.scored
        if scored.outcome is not Outcome.AGREED and scored.judgment.author is Authorship.ENGINEER
    ]
    assert not broken, (
        f"under '{label}' these cases stopped agreeing: {broken}. Nothing about the rules or "
        "the scenario changed -- only which legal plan the solver prefers -- so each of these "
        "was recording an output rather than deriving a rule. Re-derive it from the rule and "
        "the scenario inputs; do NOT update it to match the new plan."
    )


def test_the_perturbations_actually_move_the_plans() -> None:
    """Otherwise the test above passes because nothing happened.

    A perturbation that changes no plan proves the cases are robust to nothing at all, which
    is exactly the vacuity the whole file exists to avoid.
    """
    from tankerline.generator.synthetic import generate_scenario
    from tankerline.run import run_allocation

    ruleset = RuleSet.load()
    seeds = sorted({case.scenario.seed for case in load_cases()})
    assert seeds, "no cases loaded"

    baseline = {
        seed: frozenset(
            (a.aircraft_id, a.incident_id)
            for a in run_allocation(
                generate_scenario(seed), OpsParameters.load(), ruleset
            ).optimized_plan.assignments
        )
        for seed in seeds
    }

    moved = set()
    for label, overrides in PERTURBATIONS.items():
        params = _params_with(overrides)
        for seed in seeds:
            plan = run_allocation(
                generate_scenario(seed, params=params), params, ruleset
            ).optimized_plan
            if (
                frozenset((a.aircraft_id, a.incident_id) for a in plan.assignments)
                != baseline[seed]
            ):
                moved.add(label)

    assert moved, (
        "no perturbation changed any plan on any case seed, so "
        "test_every_case_still_agrees_under_a_different_but_legal_plan cannot detect a "
        "transcribed case"
    )


def test_no_engineer_case_asserts_a_positive_assignment() -> None:
    """ "This aircraft is assigned there" never follows from a rule.

    The chart says what supervision an assignment REQUIRES. Nothing in it says an aircraft
    must go to a particular fire -- that is the optimizer's trade-off between value at risk,
    capacity, distance and the demand cap. An engineer case asserting a positive assignment is
    transcribing an output by construction, whatever its rationale claims.

    SME cases are exempt: an expert saying "that one needs the VLAT" is a judgment about
    operations, which is the whole point of having them.
    """
    offenders = [
        (case.id, judgment.aircraft_id, judgment.incident_id)
        for case in load_cases()
        for judgment in case.judgments
        if judgment.author is Authorship.ENGINEER
        and judgment.kind in {JudgmentKind.AIRCRAFT_ASSIGNED_TO, JudgmentKind.CATEGORY_ASSIGNED_TO}
    ]
    assert not offenders, (
        f"{offenders} are engineer cases asserting a positive assignment. No rule implies one; "
        "these can only have come from reading a plan."
    )


def test_every_engineer_case_names_the_rule_or_input_it_derives_from() -> None:
    """A rationale that does not say what it follows from cannot be checked by a reader."""
    thin = [
        (case.id, judgment.kind.value)
        for case in load_cases()
        for judgment in case.judgments
        if judgment.author is Authorship.ENGINEER
        and "RULE:" not in judgment.rationale
        and "DERIVED FROM INPUTS" not in judgment.rationale
    ]
    assert not thin, (
        f"{thin} do not state the rule or the input property they derive from, so a reader "
        "cannot tell a derivation from a transcription"
    )
