"""A deviation is attributed to whoever made the call: the dispatcher, or the optimizer.

Seed 100 with "Hold SYN-AC-000." used to explain the SYN-INC-01 deviation as
DUTY_OR_DAYLIGHT_LIMIT -- "contributes less scored capacity than the objective requires" --
when the aircraft was unassigned only because the dispatcher held it. The explanation
ladder never read the applied constraints, so it fell through to the nearest
plausible-sounding cause.

THE FIRST FIX WAS WRONG IN THE OTHER DIRECTION, and these tests are shaped by that. It
returned on the first hold it found and labelled the whole deviation DISPATCHER_CONSTRAINT.
But SYN-INC-01 loses three aircraft under that instruction, and only one of them is the
dispatcher's doing: SYN-AC-005 and SYN-AC-006 are moved by the optimizer. Crediting those
to the human is the same mis-attribution as the original bug, pointed the other way. So
attribution is per aircraft, and these tests check both directions.

Every case asserts its own precondition -- which aircraft left and arrived -- so that if
the solver's choices drift and a scenario stops exercising its branch, the test fails
saying so rather than passing over nothing.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tankerline.api.app import create_app

SEED = 100


@pytest.fixture(scope="module")
def client():
    with TestClient(create_app()) as test_client:
        yield test_client


def _plan(client, message: str | None = None) -> dict:
    body = {"seed": SEED}
    if message:
        body["dispatcher_message"] = message
    response = client.post("/api/plan", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _deviation(body: dict, incident_id: str) -> dict:
    matches = [d for d in body["result"]["deviations"] if d["incident_id"] == incident_id]
    assert matches, f"no deviation on {incident_id}; the scenario no longer exercises this"
    return matches[0]


def _moves(deviation: dict) -> tuple[set[str], set[str]]:
    baseline = set(deviation["baseline_aircraft_ids"])
    optimized = set(deviation["optimized_aircraft_ids"])
    return baseline - optimized, optimized - baseline


def _where(body: dict) -> dict[str, str]:
    return {
        a["aircraft_id"]: a["incident_id"] for a in body["result"]["optimized_plan"]["assignments"]
    }


def test_without_an_instruction_nothing_is_attributed_to_the_dispatcher(client) -> None:
    """Control: proves the instruction, not the seed, changes the explanation."""
    body = _plan(client)
    for deviation in body["result"]["deviations"]:
        assert deviation["reason"] != "DISPATCHER_CONSTRAINT", deviation
        assert "dispatcher" not in deviation["explanation"], deviation


def test_a_held_aircraft_is_explained_by_the_hold(client) -> None:
    held = "SYN-AC-000"
    body = _plan(client, f"Hold {held}.")
    assert any(
        c["kind"] == "HOLD_AIRCRAFT" and c["aircraft_id"] == held
        for c in body["parse"]["constraints"]
    )
    assert held not in _where(body)

    deviation = _deviation(body, "SYN-INC-01")
    removed, _ = _moves(deviation)
    assert held in removed

    text = deviation["explanation"]
    assert f"{held} is held by dispatcher instruction" in text
    assert f'"Hold {held}"' in text, "the dispatcher's own words should be quoted"
    assert "objective requires" not in text, "the original mis-attribution is back"


def test_the_optimizers_moves_in_the_same_deviation_stay_the_optimizers(client) -> None:
    """The regression the first fix introduced: one hold, three departures.

    Only SYN-AC-000 is held. The other aircraft that left SYN-INC-01 were sent elsewhere
    by the optimizer, and the deviation must still say so -- and must not be labelled as
    if the dispatcher had decided it.
    """
    held = "SYN-AC-000"
    body = _plan(client, f"Hold {held}.")
    deviation = _deviation(body, "SYN-INC-01")
    removed, _ = _moves(deviation)

    sent_elsewhere = {a: _where(body)[a] for a in removed if a != held and a in _where(body)}
    assert sent_elsewhere, "nothing else left SYN-INC-01; the mixed case is not exercised"

    assert deviation["reason"] != "DISPATCHER_CONSTRAINT", (
        "the optimizer's moves were credited to the dispatcher"
    )
    for aircraft_id, destination in sent_elsewhere.items():
        assert f"{aircraft_id} to {destination}" in deviation["explanation"], (
            f"{aircraft_id} moved to {destination} by the optimizer and is not explained"
        )
    # And the held aircraft is not ALSO described as having gone somewhere.
    assert f"{held} to " not in deviation["explanation"]


@pytest.mark.parametrize(
    ("message", "aircraft_id", "incident_id", "phrase"),
    [
        ("Hold SYN-AC-007.", "SYN-AC-007", "SYN-INC-02", "is held by dispatcher instruction"),
        (
            "Keep SYN-AC-007 off SYN-INC-02.",
            "SYN-AC-007",
            "SYN-INC-02",
            "is excluded from this incident by dispatcher instruction",
        ),
    ],
)
def test_a_deviation_wholly_caused_by_an_instruction_is_labelled_so(
    client, message, aircraft_id, incident_id, phrase
) -> None:
    body = _plan(client, message)
    deviation = _deviation(body, incident_id)
    removed, added = _moves(deviation)
    assert (removed, added) == ({aircraft_id}, set()), (
        f"precondition: only {aircraft_id} should leave {incident_id}; got {removed}, {added}"
    )
    assert deviation["reason"] == "DISPATCHER_CONSTRAINT", deviation
    assert f"{aircraft_id} {phrase}" in deviation["explanation"]
    assert "Separately" not in deviation["explanation"], "nothing was left to the optimizer"


def test_a_pin_is_named_where_the_aircraft_arrives_and_where_it_left(client) -> None:
    pinned, target, origin = "SYN-AC-000", "SYN-INC-00", "SYN-INC-01"
    body = _plan(client, f"Send {pinned} to {target}.")
    assert _where(body).get(pinned) == target

    arrived = _deviation(body, target)
    assert pinned in _moves(arrived)[1]
    assert (
        f"{pinned} is pinned to this incident by dispatcher instruction" in arrived["explanation"]
    )

    left = _deviation(body, origin)
    assert pinned in _moves(left)[0]
    assert f"{pinned} is pinned to {target} by dispatcher instruction" in left["explanation"]


def test_a_count_limit_is_context_and_never_claimed_as_the_cause(client) -> None:
    """Whether a limit changed anything is not knowable from the two plans alone.

    This is the case that proves it: the optimizer already puts exactly two aircraft on
    SYN-INC-01 with no instruction at all, so "no more than 2" changes nothing, and
    crediting it with the departures would be a causal claim with nothing behind it.
    """
    incident = "SYN-INC-01"
    unprompted = set(_deviation(_plan(client), incident)["optimized_aircraft_ids"])
    body = _plan(client, f"No more than 2 aircraft on {incident}.")
    deviation = _deviation(body, incident)

    assert set(deviation["optimized_aircraft_ids"]) == unprompted, (
        "precondition: the cap should change nothing here; the case no longer proves it"
    )
    assert len(unprompted) == 2
    assert deviation["reason"] != "DISPATCHER_CONSTRAINT"
    assert "capped this incident at 2 aircraft" in deviation["explanation"]
    assert "sits exactly at that limit" in deviation["explanation"]


def test_a_minimum_is_context_too(client) -> None:
    incident = "SYN-INC-02"
    body = _plan(client, f"At least 3 aircraft on {incident}.")
    deviation = _deviation(body, incident)
    assert len(deviation["optimized_aircraft_ids"]) == 3, "precondition: the minimum binds"
    assert deviation["reason"] != "DISPATCHER_CONSTRAINT"
    assert "required at least 3 aircraft here" in deviation["explanation"]


def test_a_soft_preference_is_never_claimed_as_a_cause(client) -> None:
    """A SOFT preference leans the objective; it does not decide anything.

    The preference has to be one the optimizer FOLLOWS, or this asserts nothing: the
    first draft used one it ignored, so no aircraft moved, no explanation had any reason
    to mention it, and the test would have passed with preferences credited as causes.
    Unprompted, SYN-AC-010 works SYN-INC-03; with the preference it arrives at SYN-INC-01.
    """
    aircraft_id, preferred = "SYN-AC-010", "SYN-INC-01"
    assert _where(_plan(client)).get(aircraft_id) != preferred, "precondition: unprompted"

    body = _plan(client, f"Prefer {aircraft_id} on {preferred}.")
    assert any(c["strength"] == "SOFT" for c in body["parse"]["constraints"])
    assert _where(body).get(aircraft_id) == preferred, (
        "precondition: the optimizer no longer follows this preference; pick another"
    )
    for deviation in body["result"]["deviations"]:
        assert "dispatcher instruction" not in deviation["explanation"], deviation
