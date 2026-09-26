"""Unreported wind means unknown, and the plan has to say so.

`Incident.sustained_wind_knots` is `None` when nobody reported a figure, and a limit cannot be
evaluated against a figure nobody gave -- so the gate is skipped. That was the whole of it,
which made a plan for a fire with no observation indistinguishable from a plan for a fire
measured at 5 kt. Measured over 120 scenarios before the fix: fires with unreported wind
received aircraft 68% of the time against 57% for fires with a figure. Absence of data was
the most permissive input in the model.

REFUSAL WAS IMPLEMENTED FIRST AND REVERTED. It removed the bias outright, 68% to 0%, and was
the choice consistent with how this codebase treats other missing data -- a blank
approved-aircraft cell yields REFILL_COMPATIBILITY_UNKNOWN and refuses. It also grounded the
protected tanker on seed 118 that the SME's judgment 1 keeps committed to its fire, because
that fire reports no wind. A model that will not plan for a fire until someone files a weather
report is wrong in a way that gets the tool ignored, and an SME judgment outranks an internal
consistency argument.

So the permissiveness stays and the silence goes.
"""

from __future__ import annotations

import pytest

from tankerline.generator.synthetic import generate_scenario
from tankerline.run import run_allocation
from tankerline.solver.context import WIND_NOT_REPORTED_RULE_ID

SWEEP = range(40)


def _flagged(plan) -> set[str]:
    return {
        item.incident_id for item in plan.action_items if item.rule_id == WIND_NOT_REPORTED_RULE_ID
    }


@pytest.mark.parametrize("engine", ["optimized_plan", "baseline_plan"])
def test_no_worked_fire_with_unreported_wind_is_silent_about_it(engine, params, ruleset) -> None:
    """THE measurement for this fix. Silent assignments must be zero, in BOTH engines.

    The bias metric deliberately does not go to zero -- those fires still get worked, which is
    the point of flagging rather than refusing. What must be zero is a plan that works such a
    fire and says nothing, because that plan reads as wind-checked.
    """
    silent: list[tuple[int, str]] = []
    checked = 0
    for seed in SWEEP:
        scenario = generate_scenario(seed)
        plan = getattr(run_allocation(scenario, params, ruleset), engine)
        worked = {a.incident_id for a in plan.assignments}
        flagged = _flagged(plan)
        for incident in scenario.incidents:
            if incident.sustained_wind_knots is not None or incident.incident_id not in worked:
                continue
            checked += 1
            if incident.incident_id not in flagged:
                silent.append((seed, incident.incident_id))

    assert checked >= 5, (
        f"only {checked} worked fires had unreported wind across {len(SWEEP)} seeds; this "
        "test is barely exercised and would pass on a corpus that never reports None"
    )
    assert not silent, (
        f"{silent} received aircraft with no sustained wind reported and nothing in the plan "
        "saying so, so the plan reads as wind-compliant when no limit was evaluated"
    )


def test_a_fire_with_reported_wind_is_not_flagged(params, ruleset) -> None:
    """The flag must mean something. Flagging everything would be the same as flagging nothing."""
    for seed in SWEEP:
        scenario = generate_scenario(seed)
        plan = run_allocation(scenario, params, ruleset).optimized_plan
        reported = {i.incident_id for i in scenario.incidents if i.sustained_wind_knots is not None}
        wrongly = _flagged(plan) & reported
        assert not wrongly, f"seed {seed}: {wrongly} have a reported wind figure and are flagged"


def test_an_unworked_fire_is_not_flagged(params, ruleset) -> None:
    """Nothing to confirm before launching if nothing is launching."""
    for seed in SWEEP:
        scenario = generate_scenario(seed)
        plan = run_allocation(scenario, params, ruleset).optimized_plan
        worked = {a.incident_id for a in plan.assignments}
        stray = _flagged(plan) - worked
        assert not stray, f"seed {seed}: {stray} are flagged but received no aircraft"


def test_the_flag_says_the_plan_is_not_evidence_of_compliance(params, ruleset) -> None:
    """A dispatcher has to be able to read what the flag means from the flag."""
    for seed in SWEEP:
        scenario = generate_scenario(seed)
        plan = run_allocation(scenario, params, ruleset).optimized_plan
        items = [i for i in plan.action_items if i.rule_id == WIND_NOT_REPORTED_RULE_ID]
        if not items:
            continue
        text = items[0].text
        assert "Confirm surface wind" in text
        assert "NOT evidence" in text, (
            "the flag does not say the plan is not evidence of compliance, which is the one "
            f"thing it exists to say: {text}"
        )
        return
    pytest.fail("no unreported-wind flag appeared in the whole sweep")
