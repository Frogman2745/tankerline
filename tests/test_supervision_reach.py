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

from pathlib import Path

import pytest

from tankerline.capacity import MissingCruiseSpeedError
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


# ------------------------------------------------------- speed is per airframe, not role


def test_a_supervisor_without_a_cruise_speed_is_refused(params, ruleset) -> None:
    """The refusal that replaced the role average.

    Delivery aircraft got this first; supervision resources kept reading a category
    figure, and the sensitivity sweep then ranked that figure second, third and fifth of
    every placeholder in the model. It ranked that high for a structural reason:
    supervision is a HARD constraint, so a speed wrong for this airframe does not make a
    plan worse, it makes a different plan illegal.
    """
    scenario = generate_scenario(13)
    assert scenario.supervision_resources

    blanked = scenario.model_copy(
        update={
            "supervision_resources": tuple(
                r.model_copy(update={"cruise_speed_knots": None})
                for r in scenario.supervision_resources
            )
        }
    )
    with pytest.raises(MissingCruiseSpeedError) as caught:
        _reach(blanked, params, ruleset)
    assert "role average" in str(caught.value)


def test_reach_reads_this_supervisors_speed_and_not_its_roles(params, ruleset) -> None:
    """The mutation this catches: putting `synthetic_cruise_knots(category)` back.

    Two supervisors of the SAME role, in the same place, at different speeds, and an
    incident moved close enough that BOTH reach it. The closeness is the point. The first
    version of this test allowed for one of them being refused, and under the mutation
    both were refused for unrelated reasons, so the branch that compares arrival times
    never ran and the test passed. That is the same conditional escape hatch that let a
    deleted night-ops rule through earlier in this project: a test that only checks the
    interesting thing when conditions happen to allow it is not checking it.
    """
    scenario = generate_scenario(13)
    original = scenario.supervision_resources[0]
    base = next(
        site
        for site in scenario.sites
        if site.site_id == original.current_location_id and site.has_coordinates
    )

    def clone(suffix: str, knots: float):
        return original.model_copy(
            update={
                "supervision_resource_id": f"{original.supervision_resource_id}-{suffix}",
                "cruise_speed_knots": knots,
            }
        )

    # Roughly 12 nm north of the supervisor's base, no wind reported, day operations:
    # nothing but speed can decide the arrival time.
    near = scenario.incidents[0].model_copy(
        update={
            "latitude": base.latitude + 0.2,
            "longitude": base.longitude,
            "sustained_wind_knots": None,
            "night_ops_authorized": False,
        }
    )
    # The other incidents stay: an aircraft committed to one of them has no resolvable
    # position once it is removed, and the scenario refuses to load at all.
    paired = scenario.model_copy(
        update={
            "incidents": (near,) + scenario.incidents[1:],
            "supervision_resources": (clone("SLOW", 90.0), clone("FAST", 260.0)),
        }
    )
    reach = _reach(paired, params, ruleset)
    slow = reach[(f"{original.supervision_resource_id}-SLOW", near.incident_id)]
    fast = reach[(f"{original.supervision_resource_id}-FAST", near.incident_id)]

    assert slow.reachable and fast.reachable, (
        f"both should reach an incident 12 nm from their own base: "
        f"slow={slow.reason!r} fast={fast.reason!r}"
    )
    assert slow.distance_nm == fast.distance_nm, "the two differ only in speed"
    assert slow.arrival_at is not None and fast.arrival_at is not None
    assert slow.arrival_at > fast.arrival_at, (
        "both supervisors arrived at the same time from the same place at 90 and 260 "
        "knots, so reach is not reading the record"
    )


def test_the_corpus_gives_supervisors_of_one_role_different_speeds() -> None:
    """A per-record field that every record fills identically proves nothing.

    The corpus would pass the test above and still be unable to tell a record read from a
    role lookup, because the two would agree everywhere.
    """
    by_role: dict[SupervisionRole, set[float]] = {}
    for seed in SWEEP:
        for resource in generate_scenario(seed).supervision_resources:
            assert resource.cruise_speed_knots, (
                f"{resource.supervision_resource_id} has no cruise speed, so this seed "
                "cannot be solved at all"
            )
            by_role.setdefault(resource.supervision_role, set()).add(resource.cruise_speed_knots)

    spread = {role: values for role, values in by_role.items() if len(values) > 1}
    assert spread, f"every supervisor of a role shares one speed: {by_role}"


def test_no_production_code_reads_the_synthetic_cruise_table() -> None:
    """The table is corpus fabrication. The moment the solver reads it, it is a fallback.

    A name is not a guarantee -- `default_cruise_knots` was named like a fallback and was
    the live speed of every supervision aircraft in the model. This asserts the property
    the name only claims.
    """
    source = Path(__file__).resolve().parents[1] / "src" / "tankerline"
    allowed = {source / "config" / "parameters.py", source / "generator" / "synthetic.py"}
    offenders = [
        path.relative_to(source).as_posix()
        for path in source.rglob("*.py")
        if path not in allowed and "synthetic_cruise_knots" in path.read_text(encoding="utf-8")
    ]
    assert not offenders, (
        f"{offenders} read the synthetic cruise table. It fabricates corpus data; a "
        "solver that reads it has a category fallback again, under a new name."
    )
