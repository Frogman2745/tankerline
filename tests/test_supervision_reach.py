"""Supervision reach is an endurance budget, not a radius.

The parameter this replaced -- `max_response_radius_nm` for AIR_TACTICAL, LEAD_PLANE and
ASM -- had no source. A full-text search of NWCG PMS 505 (135 pages) and CISRM 2026 (202
pages) found no dispatch range limit for supervision aircraft. Every distance in PMS 505
is Fire Traffic Area geometry around an incident: the 12 nm communication ring and 7 nm
NoCom ring, the 7 nm suggested TFR radius. None limits how far a supervisor may be sent.

It was nonetheless ranking in the sensitivity sweep's top ten -- influential precisely
because an invented hard cutoff moves plans. Reach is now fly out, hold long enough to be
useful, land with the reserve intact, and every term is per resource and TODO(SME).
"""

from __future__ import annotations

import pytest

from tankerline.config.parameters import MissingParameterError, OpsParameters
from tankerline.domain.enums import AircraftCategory, SupervisionRole
from tankerline.generator.synthetic import generate_scenario
from tankerline.solver.context import ROLE_SPEED_CATEGORY, build_context

SWEEP = range(20)


def _reach(scenario, params, ruleset):
    return build_context(scenario, params, ruleset).supervision_reach


# ------------------------------------------------------------------ the radius is gone


def test_the_unsourced_supervision_radii_are_deleted() -> None:
    """Asking for one must fail loudly rather than fall back to a default.

    `MissingParameterError` is the configured behaviour for an absent operational limit,
    and it is what should happen if code reaches for these again.
    """
    params = OpsParameters.load()
    for category in (
        AircraftCategory.AIR_TACTICAL,
        AircraftCategory.LEAD_PLANE,
        AircraftCategory.ASM,
    ):
        with pytest.raises(MissingParameterError):
            params.max_response_radius_nm(category)


def test_delivery_radii_are_untouched() -> None:
    """The removal was scoped to supervision. Delivery aircraft still have theirs."""
    params = OpsParameters.load()
    for category in (
        AircraftCategory.HELICOPTER,
        AircraftCategory.MULTI_ENGINE_AIRTANKER,
        AircraftCategory.SINGLE_ENGINE_AIRTANKER,
        AircraftCategory.VLAT,
        AircraftCategory.MAFFS,
    ):
        assert params.max_response_radius_nm(category) > 0


# ------------------------------------------------------------------ the budget


def test_every_role_has_the_three_endurance_terms() -> None:
    params = OpsParameters.load()
    for role in SupervisionRole:
        endurance = params.supervision_endurance_minutes(role)
        reserve = params.supervision_fuel_reserve_minutes(role)
        on_station = params.supervision_time_on_station_minutes(role)
        assert endurance > 0, f"{role.value} has no endurance"
        assert reserve >= 0
        assert on_station >= 0
        assert endurance - reserve > on_station, (
            f"{role.value} cannot reach any incident at all: {endurance} min endurance "
            f"less a {reserve} min reserve leaves {endurance - reserve}, and it needs "
            f"{on_station} on station before flying anywhere"
        )


def test_the_budget_actually_binds(params, ruleset) -> None:
    """A constraint the corpus never reaches is indistinguishable from one never violated."""
    refused = 0
    for seed in SWEEP:
        for value in _reach(generate_scenario(seed), params, ruleset).values():
            if not value.reachable and "usable endurance" in value.reason:
                refused += 1
    assert refused >= 5, f"the endurance budget refused only {refused} pairs; barely exercised"


def test_a_resource_with_its_own_endurance_overrides_the_role_default(params, ruleset) -> None:
    """Per-aircraft is the point: an ASM and a Lead Plane do not share an endurance."""
    scenario = generate_scenario(13)
    assert scenario.supervision_resources

    starved = scenario.model_copy(
        update={
            "supervision_resources": tuple(
                r.model_copy(update={"endurance_minutes": 50, "fuel_reserve_minutes": 45})
                for r in scenario.supervision_resources
            )
        }
    )
    values = _reach(starved, params, ruleset).values()
    assert values
    assert all(not v.reachable for v in values), (
        "a supervisor with five usable minutes reached an incident"
    )


def test_the_refusal_names_every_term(params, ruleset) -> None:
    """A reason a dispatcher cannot act on is a reason not worth printing."""
    scenario = generate_scenario(13)
    starved = scenario.model_copy(
        update={
            "supervision_resources": tuple(
                r.model_copy(update={"endurance_minutes": 60, "fuel_reserve_minutes": 45})
                for r in scenario.supervision_resources
            )
        }
    )
    reason = next(v.reason for v in _reach(starved, params, ruleset).values() if not v.reachable)
    for fragment in ("out", "on station", "back", "usable endurance", "reserve"):
        assert fragment in reason, f"the refusal does not mention {fragment!r}: {reason}"


# ------------------------------------------------------------------ night ops, sourced


def test_night_operations_bound_flight_time_from_the_host_base(params, ruleset) -> None:
    """SOURCED: CA_CISRM_2026 p.97.

        "Night operations will typically be conducted within one (1) hour of flight time
         from the aircraft's host base."

    One hour of FLIGHT TIME, so it converts through cruise speed and is not a radius.

    This test CONSTRUCTS a case where the rule must bite rather than hoping the corpus
    provides one. The first version asserted "if any refusal cites p.97, it mentions night
    operations", which passed vacuously when the rule never fired -- and a mutation that
    deleted the rule entirely sailed through it. That is the same defect as the nine wind
    parameters wired to nothing, in a test instead of in the model.
    """
    assert params.night_ops_max_flight_time_minutes == 60

    scenario = generate_scenario(13)
    assert scenario.supervision_resources

    # Move every incident far enough that the flight time exceeds an hour, while giving
    # each supervisor enough endurance that ONLY the night rule can refuse it.
    far = scenario.model_copy(
        update={
            "incidents": tuple(
                i.model_copy(
                    update={
                        "night_ops_authorized": True,
                        "sustained_wind_knots": None,
                        "latitude": i.latitude + 6.0,
                    }
                )
                for i in scenario.incidents
            ),
            "supervision_resources": tuple(
                r.model_copy(
                    update={
                        "endurance_minutes": 20_000,
                        "fuel_reserve_minutes": 0,
                        "required_time_on_station_minutes": 0,
                    }
                )
                for r in scenario.supervision_resources
            ),
        }
    )

    refusals = [v.reason for v in _reach(far, params, ruleset).values() if not v.reachable]
    night_refusals = [r for r in refusals if "night operations" in r]

    assert night_refusals, (
        "the night-operations rule refused nothing even with every incident an hour-plus "
        f"away and unlimited endurance. Refusals seen: {refusals[:3]}"
    )
    assert all("CISRM p.97" in r for r in night_refusals), (
        "a night refusal does not cite the page it comes from"
    )


def test_the_same_distance_is_allowed_by_day(params, ruleset) -> None:
    """The pair to the test above: identical geometry, night flag off, no refusal.

    Without this, the test above would pass if the model refused everything far away for
    some other reason and merely happened to word it as night operations.
    """
    scenario = generate_scenario(13)
    far_day = scenario.model_copy(
        update={
            "incidents": tuple(
                i.model_copy(
                    update={
                        "night_ops_authorized": False,
                        "sustained_wind_knots": None,
                        "latitude": i.latitude + 6.0,
                    }
                )
                for i in scenario.incidents
            ),
            "supervision_resources": tuple(
                r.model_copy(
                    update={
                        "endurance_minutes": 20_000,
                        "fuel_reserve_minutes": 0,
                        "required_time_on_station_minutes": 0,
                    }
                )
                for r in scenario.supervision_resources
            ),
        }
    )
    values = list(_reach(far_day, params, ruleset).values())
    assert any(v.reachable for v in values), (
        "the same geometry that night ops forbids is also unreachable by day, so the "
        "night test above proves nothing about the night rule"
    )


def test_the_night_rule_does_not_apply_in_daylight(params, ruleset) -> None:
    """It is a night-operations rule. Applying it by day would be inventing a radius
    again, in the same place the old one was removed from."""
    scenario = generate_scenario(13)
    day = scenario.model_copy(
        update={
            "incidents": tuple(
                i.model_copy(update={"night_ops_authorized": False}) for i in scenario.incidents
            )
        }
    )
    reasons = [v.reason for v in _reach(day, params, ruleset).values() if not v.reachable]
    assert not any("night operations" in r for r in reasons)


def test_role_speed_mapping_covers_every_role() -> None:
    """A role with no speed category would raise a KeyError at reach time."""
    for role in SupervisionRole:
        assert role in ROLE_SPEED_CATEGORY
