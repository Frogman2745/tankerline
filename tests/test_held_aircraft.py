"""The third state: committed to an incident, not flying it.

`Divertibility.NO_DIVERT` used to mean two things at once -- this aircraft may not be taken
away, AND this aircraft is delivering. The solver pinned its assignment variable to 1, so
when the supervision its presence required could not be provided the requirement was
unsatisfiable, the pin was immovable, and the whole scenario returned INFEASIBLE. Measured
before the fix: 22 of 120 corpus scenarios, 60 fire-coverages lost, worst case five fires
covered and all five lost because one protected aircraft had no supervisor.

The SME's judgment, verbatim: "If required aerial supervision is unavailable, hold the tanker
rather than dropping unsupervised." Note the condition. Holding is the fallback, and the test
for that condition is the most important one in this file -- see
test_a_protected_aircraft_flies_when_it_can_be_supervised.
"""

from __future__ import annotations

import pytest

from tankerline.domain.enums import SolverStatus
from tankerline.generator.synthetic import generate_scenario
from tankerline.run import run_allocation

#: Seed 118 carries a foreign-government multi-engine airtanker under IC No Divert on a
#: priority 1 congested/WUI fire. CA_FOREIGN_GOVERNMENT is OVERHEAD_REQUIRED, so its
#: presence raises a HARD supervision requirement on the incident it is pinned to.
SEED = 118
PROTECTED = "SYN-AC-004"
INCIDENT = "SYN-INC-02"


@pytest.fixture(scope="module")
def board():
    """Seed 118 reduced to the protected aircraft and its own incident.

    Reduced so nothing else can be the binding constraint. A failure here is about the held
    state and not about some other fire running out of supervisors.
    """
    scenario = generate_scenario(SEED)
    craft = next(a for a in scenario.aircraft if a.aircraft_id == PROTECTED)
    assert craft.foreign_government, "seed 118 changed; this aircraft no longer triggers a rule"
    assert craft.divertibility.value == "NO_DIVERT"
    return scenario.model_copy(
        update={
            "incidents": tuple(i for i in scenario.incidents if i.incident_id == INCIDENT),
            "aircraft": (craft,),
        }
    )


def _plan(board, params, ruleset, *, supervision):
    case = board.model_copy(
        update={"supervision_resources": board.supervision_resources if supervision else ()}
    )
    return run_allocation(case, params, ruleset)


# ------------------------------------------------------------------ the fallback condition


def test_a_protected_aircraft_flies_when_it_can_be_supervised(board, params, ruleset) -> None:
    """THE CONDITION ON THE SME'S RULE, and the guard on the defect I introduced fixing it.

    `x + held == 1` makes the states mutually exclusive but says nothing about preferring
    one. With no penalty they cost the same, and the solver held this 4,000-gallon protected
    tanker on the full seed 118 board so its supervisor could clear two other aircraft onto
    the same fire. The entire suite passed with that in place. It was found by reading a
    plan, which is why this test exists rather than a note.

    Holding is a fallback for when supervision is unavailable. It is never a gain.
    """
    plan = _plan(board, params, ruleset, supervision=True).optimized_plan
    assert plan.solver_status is not SolverStatus.INFEASIBLE
    assert [a.aircraft_id for a in plan.assignments] == [PROTECTED], (
        "the protected aircraft is not flying although supervision is available"
    )
    assert not plan.held_aircraft, (
        f"held {[h.aircraft_id for h in plan.held_aircraft]} while supervision was available; "
        "holding is a fallback, not an option the optimizer may take for gain"
    )


def test_the_full_board_still_flies_the_protected_aircraft(params, ruleset) -> None:
    """The same property on the real scenario, where other fires compete for supervisors."""
    plan = run_allocation(generate_scenario(SEED), params, ruleset).optimized_plan
    assert PROTECTED in {a.aircraft_id for a in plan.assignments}
    assert not plan.held_aircraft


# ------------------------------------------------------------------ the held state itself


def test_without_supervision_the_aircraft_is_held_and_the_board_survives(
    board, params, ruleset
) -> None:
    """Was INFEASIBLE with zero assignments. Now a plan exists and says what is wrong."""
    plan = _plan(board, params, ruleset, supervision=False).optimized_plan

    assert plan.solver_status is not SolverStatus.INFEASIBLE, (
        "a protected aircraft that cannot be supervised still kills the whole scenario"
    )
    held = {h.aircraft_id: h for h in plan.held_aircraft}
    assert PROTECTED in held, "the aircraft is neither flying nor recorded as held"
    assert held[PROTECTED].incident_id == INCIDENT, (
        "a held aircraft must stay visibly committed to its own incident"
    )
    assert "No Divert" in held[PROTECTED].reason
    assert held[PROTECTED].unmet_rule_ids, "held with no rule named as the blocker"


def test_a_held_aircraft_delivers_nothing(board, params, ruleset) -> None:
    """Held is not a quiet assignment. It must contribute no gallons at all."""
    plan = _plan(board, params, ruleset, supervision=False).optimized_plan
    assert PROTECTED not in {a.aircraft_id for a in plan.assignments}, (
        "a held aircraft appears in the assignments, so it is being counted as delivering"
    )


def test_the_fire_shows_its_shortfall_through_unmet_demand(board, params, ruleset) -> None:
    """NO SECOND COVERAGE CONCEPT, which is the reconciliation this rests on.

    The model already expresses coverage as a quantity against the demand cap, and
    `UnmetDemand` already says an incident is short. A held aircraft delivers nothing, so the
    shortfall appears there by itself. A parallel covered/uncovered flag would have to be
    kept in agreement with this one forever, and the first time they disagreed neither would
    be trustworthy.
    """
    plan = _plan(board, params, ruleset, supervision=False).optimized_plan
    unmet = {u.incident_id: u for u in plan.unmet_demand}
    assert INCIDENT in unmet, "the fire with a held aircraft on it reports no shortfall"
    short = unmet[INCIDENT]
    assert short.filled_value == 0
    assert short.shortfall_value == short.demand_cap_value, (
        "a fire whose only aircraft is held should be short its entire cap"
    )


def test_an_action_item_names_what_to_order(board, params, ruleset) -> None:
    """`unmet_demand` says the fire is short. It cannot say the gap is an order away."""
    plan = _plan(board, params, ruleset, supervision=False).optimized_plan
    items = [i for i in plan.action_items if i.rule_id == "HELD_AWAITING_SUPERVISION"]
    assert items, "a held aircraft produced no action item, so nothing tells anyone to order"
    text = items[0].text
    assert PROTECTED in text and INCIDENT in text
    assert "supervision" in text.lower()
    assert items[0].citation.source_id, "an action item with no citation"


def test_a_held_aircraft_does_not_trigger_supervision_rules(board, params, ruleset) -> None:
    """An aircraft that is not flying does not need supervising.

    If a held aircraft still triggered its rules, the requirement would stay unsatisfiable
    and the scenario would go straight back to INFEASIBLE -- the fix would be inert.
    """
    plan = _plan(board, params, ruleset, supervision=False).optimized_plan
    fired = [e.rule_id for e in plan.rule_evaluations if e.status.value != "NOT_TRIGGERED"]
    assert "CA_FOREIGN_GOVERNMENT" not in fired, (
        "the held aircraft still triggers the rule it cannot satisfy, so holding achieves "
        f"nothing; rules fired: {fired}"
    )


def test_both_engines_agree_that_the_board_survives(board, params, ruleset) -> None:
    """The greedy baseline commits first and checks afterwards, so it had to change too.

    If only the solver held the aircraft, the two engines would disagree about whether the
    scenario is answerable at all -- the invariant that caught the original No Divert
    supervision bug.
    """
    result = _plan(board, params, ruleset, supervision=False)
    assert result.baseline_plan.solver_status is not SolverStatus.INFEASIBLE
    assert result.optimized_plan.solver_status is not SolverStatus.INFEASIBLE
    assert {h.aircraft_id for h in result.baseline_plan.held_aircraft} == {PROTECTED}


def test_the_protected_aircraft_is_never_offered_elsewhere(board, params, ruleset) -> None:
    """Held means held HERE. It must not become available to another fire."""
    scenario = generate_scenario(SEED)
    stripped = scenario.model_copy(update={"supervision_resources": ()})
    plan = run_allocation(stripped, params, ruleset).optimized_plan
    elsewhere = [
        a for a in plan.assignments if a.aircraft_id == PROTECTED and a.incident_id != INCIDENT
    ]
    assert not elsewhere, (
        f"{PROTECTED} is under an IC No Divert on {INCIDENT} and the plan moved it to "
        f"{[a.incident_id for a in elsewhere]}"
    )


# ------------------------------------------------------------------ the corpus-wide effect


def test_no_scenario_dies_for_want_of_one_supervisor(params, ruleset) -> None:
    """The measurement that justified the change, as a regression test.

    Before: 22 of 120 scenarios returned INFEASIBLE when the supervisors able to reach a
    protected aircraft's incident were removed, costing 60 fire-coverages. The point is not
    that the number improved -- it is that an entire class of "no lawful plan" answers was a
    modelling artifact rather than an operational fact.
    """
    from tankerline.solver.context import build_context

    died = []
    for seed in range(40):
        scenario = generate_scenario(seed)
        protected_incidents = {
            i.incident_id for i in scenario.incidents if i.no_divert_aircraft_ids
        }
        if not protected_incidents:
            continue
        reachable = {
            resource_id
            for (resource_id, incident_id), reach in build_context(
                scenario, params, ruleset
            ).supervision_reach.items()
            if incident_id in protected_incidents and reach.reachable
        }
        starved = scenario.model_copy(
            update={
                "supervision_resources": tuple(
                    s
                    for s in scenario.supervision_resources
                    if s.supervision_resource_id not in reachable
                )
            }
        )
        if run_allocation(starved, params, ruleset).optimized_plan.solver_status is (
            SolverStatus.INFEASIBLE
        ):
            died.append(seed)

    assert not died, (
        f"seeds {died} still return no lawful plan for the whole board when one protected "
        "aircraft loses its supervisor"
    )
