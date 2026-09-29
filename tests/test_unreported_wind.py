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

# WIDENED FROM 40 TO THE FULL CORPUS when unreported wind stopped being a pass for new
# capacity. Once only already-committed aircraft may work a fire nobody has reported wind
# for, the population this test measures shrank from dozens to a handful, and 40 seeds no
# longer cleared the vacuity guard below. The guard is the point of the test, so the sample
# grew rather than the bar dropping: 120 seeds yield 18 worked unreported-wind fires in the
# optimized engine and 17 in the baseline.
SWEEP = range(120)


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


# ------------------------------------------------------ committed vs launched
#
# Unreported wind refuses NEW capacity and passes an aircraft already committed to that
# incident. The distinction is the expert's, from seed 109 judgment 3, which is
# PENDING_SME_ADOPTION -- if they reject it, these tests are what come out with it.


@pytest.mark.parametrize("engine", ["optimized_plan", "baseline_plan"])
def test_no_new_capacity_is_launched_into_unreported_wind(engine, params, ruleset) -> None:
    """Every aircraft working a fire nobody reported wind for was ALREADY working it."""
    launched: list[tuple[int, str, str]] = []
    committed = 0
    for seed in SWEEP:
        scenario = generate_scenario(seed)
        plan = getattr(run_allocation(scenario, params, ruleset), engine)
        blind = {i.incident_id for i in scenario.incidents if i.sustained_wind_knots is None}
        for assignment in plan.assignments:
            if assignment.incident_id not in blind:
                continue
            aircraft = scenario.aircraft_by_id(assignment.aircraft_id)
            if aircraft.assigned_incident_id == assignment.incident_id:
                committed += 1
            else:
                launched.append((seed, assignment.aircraft_id, assignment.incident_id))

    assert committed >= 5, (
        f"only {committed} committed aircraft worked an unreported-wind fire across "
        f"{len(SWEEP)} seeds; this test would pass vacuously if the rule refused everything"
    )
    assert not launched, f"launched into unevaluated weather: {launched[:5]}"


def test_an_aircraft_already_committed_keeps_working_its_blind_fire(params, ruleset) -> None:
    """Seed 118, the case that made blanket refusal wrong.

    SYN-INC-02 is the priority 1 fire and reports no wind. SYN-AC-004 is already on it and
    is on the incident's no-divert list. An SME judgment keeps it there; blanket refusal
    grounded it for want of an observation its own crew is overhead to make.
    """
    scenario = generate_scenario(118)
    incident = scenario.incident("SYN-INC-02")
    aircraft = scenario.aircraft_by_id("SYN-AC-004")
    assert incident.sustained_wind_knots is None, "the fixture this test reads has changed"
    assert aircraft.assigned_incident_id == "SYN-INC-02"

    plan = run_allocation(scenario, params, ruleset).optimized_plan
    here = {a.aircraft_id for a in plan.assignments_for("SYN-INC-02")}
    assert "SYN-AC-004" in here, (
        "the committed tanker was grounded by a weather report nobody filed"
    )
    assert "SYN-INC-02" in _flagged(plan), "kept working, but the plan says nothing about the wind"


def test_the_refusal_is_reported_as_unreported_wind_not_as_something_else(params) -> None:
    """The reason a dispatcher reads has to be the real one.

    Both halves in one test on one scenario, so the committed aircraft proves the refusal
    is about commitment rather than about the incident being unreachable.
    """
    from tankerline.capacity import Ineligibility, compute_capacity
    from tankerline.resolve import allocatable_states
    from tankerline.timeline import resolve_all_light_windows

    scenario = generate_scenario(118)
    incident = scenario.incident("SYN-INC-02")
    assert incident.sustained_wind_knots is None

    states = allocatable_states(scenario)
    light = resolve_all_light_windows(scenario, params)[incident.incident_id]

    reasons: dict[bool, set] = {}
    for state in states:
        capacity = compute_capacity(
            state,
            incident,
            scenario.sites,
            light,
            scenario.window_end,
            params,
        )
        already = state.aircraft.assigned_incident_id == incident.incident_id
        reasons.setdefault(already, set()).add(capacity.ineligibility)

    assert Ineligibility.WIND_NOT_REPORTED in reasons[False], (
        "an aircraft being launched at a fire with no wind report was refused for some "
        f"other reason, or not refused at all: {reasons[False]}"
    )
    assert Ineligibility.WIND_NOT_REPORTED not in reasons[True], (
        "an aircraft already committed to the fire was refused for unreported wind"
    )


def test_being_committed_elsewhere_does_not_buy_passage_into_a_blind_fire(params) -> None:
    """A crew overhead one fire observes that fire and no other.

    This is the SME's own reasoning for the exception, and it is what makes the exception
    scoped to the aircraft's OWN incident rather than to committed aircraft generally. If
    it were "committed aircraft are exempt", an aircraft busy on a fire with a good weather
    report could be pulled into one nobody has looked at, which is exactly the blind
    commitment the rule exists to prevent.
    """
    from tankerline.capacity import Ineligibility, compute_capacity
    from tankerline.resolve import allocatable_states
    from tankerline.timeline import resolve_all_light_windows

    checked = 0
    by_wind = 0
    for seed in range(40):
        scenario = generate_scenario(seed)
        blind = [i for i in scenario.incidents if i.sustained_wind_knots is None]
        if not blind:
            continue
        light = resolve_all_light_windows(scenario, params)
        for state in allocatable_states(scenario):
            committed_to = state.aircraft.assigned_incident_id
            if not committed_to:
                continue
            for incident in blind:
                if incident.incident_id == committed_to:
                    continue
                capacity = compute_capacity(
                    state,
                    incident,
                    scenario.sites,
                    light[incident.incident_id],
                    scenario.window_end,
                    params,
                )
                checked += 1
                # NOT "refused for unreported wind" -- refused AT ALL. An aircraft can fail
                # an earlier gate (night capability, duty, range) and never reach the wind
                # check, and that is a refusal too. Asserting the specific reason made this
                # test fail on seed 0 for an aircraft that was not night capable, which is
                # not a hole in the rule.
                assert not capacity.eligible, (
                    f"seed {seed}: {state.aircraft_id} is committed to {committed_to} and "
                    f"was found ELIGIBLE at blind {incident.incident_id}"
                )
                if capacity.ineligibility is Ineligibility.WIND_NOT_REPORTED:
                    by_wind += 1

    assert checked >= 10, (
        f"only {checked} committed-elsewhere/blind-fire pairs across 40 seeds; this test "
        "would pass vacuously on a corpus without them"
    )
    assert by_wind >= 5, (
        f"{checked} pairs checked but only {by_wind} were refused for unreported wind; the "
        "rest failed earlier gates, so this test would pass with the wind rule deleted"
    )
