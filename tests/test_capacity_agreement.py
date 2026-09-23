"""The solver's capacity derivation and the validator's must agree.

Two independent implementations of the same physics are only useful if they actually
produce the same answers on the same inputs. When they diverge, one of them is wrong, and
this test is how that gets noticed -- rather than by a plan quietly claiming capacity it
does not have.

This is the test that justifies the duplication that ``test_independence`` enforces.
"""

from __future__ import annotations

import pytest

from tankerline.capacity import compute_capacity
from tankerline.generator.synthetic import generate_scenario
from tankerline.resolve import allocatable_states
from tankerline.timeline import resolve_all_light_windows
from tankerline.validation.recompute import recompute_capacity

SEEDS = range(40)
GALLON_TOLERANCE = 1.0


def _pairs(scenario, params):
    states = allocatable_states(scenario)
    light_windows = resolve_all_light_windows(scenario, params)
    for state in states:
        for incident in scenario.incidents:
            reference = compute_capacity(
                state,
                incident,
                scenario.sites,
                light_windows[incident.incident_id],
                scenario.window_end,
                params,
            )
            independent = recompute_capacity(
                state.aircraft,
                (state.origin_latitude, state.origin_longitude),
                state.available_at,
                state.remaining_duty_minutes,
                incident,
                scenario.sites,
                light_windows[incident.incident_id],
                scenario.window_end,
                params,
            )
            yield state, incident, reference, independent


@pytest.mark.parametrize("seed", SEEDS)
def test_sortie_counts_agree(seed, params) -> None:
    scenario = generate_scenario(seed)
    for state, incident, reference, independent in _pairs(scenario, params):
        assert reference.sorties == independent.sorties, (
            f"seed {seed}: {state.aircraft_id} -> {incident.incident_id}: solver says "
            f"{reference.sorties} sorties, validator says {independent.sorties}"
        )


@pytest.mark.parametrize("seed", SEEDS)
def test_deliverable_gallons_agree(seed, params) -> None:
    scenario = generate_scenario(seed)
    for state, incident, reference, independent in _pairs(scenario, params):
        assert abs(reference.deliverable_gallons - independent.gallons) <= GALLON_TOLERANCE, (
            f"seed {seed}: {state.aircraft_id} -> {incident.incident_id}: solver says "
            f"{reference.deliverable_gallons} gal, validator says {independent.gallons}"
        )


@pytest.mark.parametrize("seed", SEEDS)
def test_refill_site_selection_agrees(seed, params) -> None:
    scenario = generate_scenario(seed)
    for state, incident, reference, independent in _pairs(scenario, params):
        if reference.sorties == 0 and independent.sorties == 0:
            continue
        assert reference.refill_site_id == independent.refill_site_id, (
            f"seed {seed}: {state.aircraft_id} -> {incident.incident_id}: solver routes to "
            f"{reference.refill_site_id}, validator routes to {independent.refill_site_id}"
        )


def test_the_comparison_is_not_vacuous(params) -> None:
    """Guard against the whole suite passing because nothing is ever productive."""
    productive = 0
    for seed in SEEDS:
        scenario = generate_scenario(seed)
        for _, _, reference, _ in _pairs(scenario, params):
            if reference.sorties > 0:
                productive += 1
    assert productive > 100, (
        f"only {productive} productive pairs across {len(SEEDS)} scenarios; the agreement "
        "tests would be comparing zeroes"
    )
