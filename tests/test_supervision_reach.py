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

import re
from pathlib import Path

import pytest

from tankerline.capacity import MissingCruiseSpeedError
from tankerline.config.parameters import MissingParameterError, OpsParameters
from tankerline.domain.enums import AircraftCategory, SupervisionRole, WingType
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


def test_every_role_resolves_a_gross_endurance_and_carries_its_status() -> None:
    """The SME supplied two verified figures and one conservative default, no more.

    A Lead Plane is not an OV-10. The inheritance exists so the model refuses rather than
    crashes, and the `verification_status` is what stops the borrowed figure from reading as
    a fact about Lead aircraft.
    """
    params = OpsParameters.load()
    for role in SupervisionRole:
        platform = params.supervision_platform_for_role(role)
        gross = params.supervision_gross_endurance_minutes(platform)
        status = params.supervision_endurance_verification_status(role)
        assert gross > 0, f"{role.value} resolves no gross endurance"
        assert status != "UNKNOWN", f"{role.value} inherits a figure with no status"
        assert "UNVERIFIED" in status, (
            f"{role.value} inherits {platform} with status {status!r}, which reads as "
            "verified for a role the SME scope statement does not cover"
        )

    assert params.supervision_gross_endurance_minutes("CAL_FIRE_OV10A") == 330
    assert params.supervision_gross_endurance_minutes("CAL_FIRE_OV10D") == 240
    assert params.supervision_gross_endurance_minutes("CAL_FIRE_OV10_UNKNOWN_SUBTYPE") == 240, (
        "the unknown-subtype default must be the LOWER published figure; a default that "
        "over-states reach launches a mission the aircraft cannot finish"
    )


def test_the_fuel_budget_actually_binds(params, ruleset) -> None:
    """A constraint the corpus never reaches is indistinguishable from one never violated."""
    refused = 0
    for seed in SWEEP:
        for value in _reach(generate_scenario(seed), params, ruleset).values():
            if not value.reachable and "fuel budget" in value.reason:
                refused += 1
    assert refused >= 5, f"the fuel budget refused only {refused} pairs; barely exercised"


def test_the_verified_ov10_figures_are_both_exercised() -> None:
    """Two verified numbers read by nothing would be the cruise-speed defect again.

    Before the generator named platforms, every reach decision ran on the conservative
    default and both published figures were dead config. A real scenario supplying its own
    platform would have behaved identically to one that did not, so the per-record path was
    untested.
    """
    seen = {
        resource.platform
        for seed in SWEEP
        for resource in generate_scenario(seed).supervision_resources
    }
    assert "CAL_FIRE_OV10A" in seen, "the OV-10A figure is never used by any scenario"
    assert "CAL_FIRE_OV10D" in seen, "the OV-10D figure is never used by any scenario"
    assert None in seen, (
        "every supervisor names a platform, so the temporary category default -- the path a "
        "real Lead Plane takes -- is never exercised"
    )


def test_an_ov10_asm_gets_the_ov10_figure_not_the_category_default(params, ruleset) -> None:
    """The specification's own example: "An OV-10 operating as an ASM retains its OV-10
    platform endurance."

    An OV-10A ASM must be measured at 330 minutes, not at the 240-minute conservative
    default its role would otherwise inherit. The two differ by 90 minutes of on-scene
    time, so a case exists where one reaches and the other does not.
    """
    from tankerline.solver.context import _gross_endurance_minutes

    scenario = generate_scenario(13)
    asm = next(
        r for r in scenario.supervision_resources if r.supervision_role is SupervisionRole.ASM
    )

    unspecified = asm.model_copy(update={"platform": None})
    ov10a = asm.model_copy(update={"platform": "CAL_FIRE_OV10A"})
    ov10d = asm.model_copy(update={"platform": "CAL_FIRE_OV10D"})

    assert _gross_endurance_minutes(unspecified, params) == 240
    assert _gross_endurance_minutes(ov10a, params) == 330
    assert _gross_endurance_minutes(ov10d, params) == 240
    assert params.supervision_endurance_verification_status(SupervisionRole.ASM) == (
        "UNVERIFIED_UNLESS_PLATFORM_IS_OV10"
    )


def test_the_record_overrides_both_the_platform_and_the_default(params) -> None:
    """A scenario stating its own gross endurance is believed over any table."""
    from tankerline.solver.context import _gross_endurance_minutes

    scenario = generate_scenario(13)
    resource = scenario.supervision_resources[0]
    own = resource.model_copy(
        update={"platform": "CAL_FIRE_OV10D", "gross_endurance_minutes_before_reserve": 400}
    )
    assert _gross_endurance_minutes(own, params) == 400


def test_the_refusal_names_every_term_of_the_budget(params, ruleset) -> None:
    """A reason a dispatcher cannot act on is a reason not worth printing."""
    scenario = generate_scenario(13)
    starved = scenario.model_copy(
        update={
            "supervision_resources": tuple(
                r.model_copy(update={"gross_endurance_minutes_before_reserve": 95})
                for r in scenario.supervision_resources
            )
        }
    )
    reasons = [v.reason for v in _reach(starved, params, ruleset).values() if not v.reachable]
    reason = next(r for r in reasons if "fuel budget" in r)
    for fragment in ("available on scene", "gross endurance", "reserve", "out", "refuel"):
        assert fragment in reason, f"the refusal does not mention {fragment!r}: {reason}"


def test_a_starved_supervisor_reaches_nothing(params, ruleset) -> None:
    """The budget must bite on construction, not only where the corpus happens to hurt."""
    scenario = generate_scenario(13)
    starved = scenario.model_copy(
        update={
            "supervision_resources": tuple(
                r.model_copy(update={"gross_endurance_minutes_before_reserve": 95})
                for r in scenario.supervision_resources
            )
        }
    )
    values = list(_reach(starved, params, ruleset).values())
    assert values
    assert all(not v.reachable for v in values), (
        "a supervisor with 95 minutes gross, less a 30 minute reserve, reached an incident "
        "while needing 60 minutes on scene plus two legs"
    )


# --------------------------------------------------- one reach model, and only one


def test_the_fuel_budget_is_the_only_reach_model() -> None:
    """The specification forbids a second one, verbatim.

        "This is the only distance/endurance feasibility calculation. Do not implement a
         separate maximum-radius rule or a second `endurance - reserve >= outbound +
         on_scene + return` constraint; that equation is already represented by the
         calculation above."

    Two models drifting apart is how a plan comes to satisfy one rule and breach the other
    with nothing to say which was meant. This asserts the property rather than trusting that
    nobody reintroduces the old form -- the old form was in this repository for three days
    and read as perfectly reasonable.
    """
    source = Path(__file__).resolve().parents[1] / "src" / "tankerline"
    files = sorted(source.rglob("*.py"))
    assert len(files) > 20, "source tree not found; this test would pass vacuously"

    # The old formulation's own vocabulary. Its return had nowhere to be but the origin.
    for banned in ("required_time_on_station", "time_on_station", "usable endurance"):
        offenders = [
            path.relative_to(source).as_posix()
            for path in files
            if banned in path.read_text(encoding="utf-8")
        ]
        assert not offenders, (
            f"{offenders} still refer to {banned!r}, which belongs to the "
            f"endurance >= out + on_station + back model the SME specification replaced"
        )

    # Exactly one place may compute the budget.
    computing = [
        path.relative_to(source).as_posix()
        for path in files
        if "available_on_scene" in path.read_text(encoding="utf-8")
    ]
    assert computing == ["solver/context.py"], (
        f"the fuel budget is computed in {computing}; it must live in exactly one place, or "
        "two copies will drift and each will look correct on its own"
    )


def test_no_supervision_category_has_a_maximum_radius() -> None:
    """The radius remnant must stay deleted, and asking for one must fail loudly.

    THE SCOPE OF THE BAN, stated because it is narrower than it sounds. The SME
    specification forbids a second *supervision* distance and endurance model. Delivery
    aircraft keep `cycle.max_response_radius_nm`: it governs a different population under a
    different rule, and deleting it would remove a live constraint the specification never
    mentioned. See test_the_delivery_radius_is_a_different_rule below for why that is not a
    loophole.
    """
    params = OpsParameters.load()
    for category in (
        AircraftCategory.AIR_TACTICAL,
        AircraftCategory.LEAD_PLANE,
        AircraftCategory.ASM,
    ):
        with pytest.raises(MissingParameterError):
            params.max_response_radius_nm(category)


def test_a_helicopter_coordinator_cannot_inherit_the_helicopter_radius() -> None:
    """THE HOLE THE PREVIOUS TEST LEFT, and it is a real one.

    The test above checks AIR_TACTICAL, LEAD_PLANE and ASM, whose radii were deleted, so
    asking for one raises. HLCO is different: `ROLE_SPEED_CATEGORY` maps a helicopter
    coordinator onto `HELICOPTER`, and HELICOPTER legitimately HAS a radius because delivery
    helicopters use it. So a supervision path that reached for
    `max_response_radius_nm(ROLE_SPEED_CATEGORY[role])` would get 150 nm for an HLCO, quietly,
    and every assertion in the file above would still pass.

    That is exactly the second reach model the specification forbids, arriving through the one
    role where the type system cannot object. So this asserts the property structurally: the
    supervision reach module does not mention the radius at all.
    """
    params = OpsParameters.load()
    assert params.max_response_radius_nm(AircraftCategory.HELICOPTER) > 0, (
        "delivery helicopters still have a radius; if that changed, this test is testing "
        "nothing and the hole it guards has moved"
    )
    assert ROLE_SPEED_CATEGORY[SupervisionRole.HLCO] is AircraftCategory.HELICOPTER, (
        "HLCO no longer maps onto HELICOPTER, so re-derive which supervision role could "
        "inherit a delivery radius before trusting this test"
    )

    reach_module = (
        Path(__file__).resolve().parents[1] / "src" / "tankerline" / "solver" / "context.py"
    )
    source = reach_module.read_text(encoding="utf-8")
    for banned in ("max_response_radius", "OUT_OF_RANGE"):
        assert banned not in source, (
            f"solver/context.py mentions {banned!r}. Supervision reach is the fuel budget and "
            "nothing else; a radius reaching it through HLCO -> HELICOPTER is the one way a "
            "second model can arrive without any parameter lookup failing."
        )


def test_the_delivery_radius_is_a_different_rule_on_a_different_population() -> None:
    """Why the delivery radius is legitimate, asserted rather than asserted in prose.

    It is read in exactly two places -- `capacity.py` and `validation/recompute.py` -- and both
    key it on a DELIVERY aircraft's own `aircraft_category`, never on a supervision role's
    mapped category. Those two are the solver-side and validator-side derivations of the same
    rule, which is the independence the validator exists for, not a duplicate model.

    Pinning the call sites means a third reader has to justify itself. `max_response_radius_nm`
    is still an unsourced invented limit, and the config comment claiming it "bites rarely"
    is contradicted by the sweep -- see docs/SME_QUEUE.md.
    """
    source = Path(__file__).resolve().parents[1] / "src" / "tankerline"
    readers = sorted(
        path.relative_to(source).as_posix()
        for path in source.rglob("*.py")
        if "max_response_radius_nm(" in path.read_text(encoding="utf-8")
        and path.name != "parameters.py"
    )
    assert readers == ["capacity.py", "validation/recompute.py"], (
        f"the delivery radius is read by {readers}. Two readers are the solver and its "
        "independent validator; a third is a new rule that needs its own justification."
    )


# --------------------------------------------------- the night reserve tripwire


def test_no_night_scenario_can_be_planned_under_an_airplane_day_reserve(params) -> None:
    """The tripwire the SME asked for, and it fired on this very change.

    The reserve was 45 minutes for every airplane role, which met the 14 CFR 91.151(a)(2)
    night floor BY COINCIDENCE rather than by rule. The SME specification then set the
    reserve to its correct day figure of 30 -- and the corpus contains night-authorised
    incidents, so that correction put every night scenario below the night floor.

    So this test is not a guard against a hypothetical future edit. It failed the moment the
    specification landed, which is exactly what it is for, and the fix was to make the floor
    explicit in `supervision_fuel_reserve_minutes` rather than to leave 45 sitting in a day
    field doing a night job by accident.

    ROTORCRAFT ARE DELIBERATELY EXCLUDED: 91.151(b) is 20 minutes with no night increase, so
    "night means 45" would be wrong for a helicopter coordinator.
    """
    night_exists = any(
        incident.night_ops_authorized
        for seed in SWEEP
        for incident in generate_scenario(seed).incidents
    )
    assert night_exists, (
        "no night-authorised incident in the corpus, so this guard proves nothing; if night "
        "operations were removed from the generator, remove this test with them"
    )

    floor = params.value("supervision.fuel_budget.night_reserve_floor_minutes")
    assert floor == 45, "the night floor is 14 CFR 91.151(a)(2)"

    night_reserve = params.supervision_fuel_reserve_minutes(night=True, wing=WingType.FIXED_WING)
    assert night_reserve >= floor, (
        f"a night scenario exists and the airplane reserve is {night_reserve} min, below the "
        f"{floor} min night floor. The day figure is correct at 30; the night branch must "
        "raise it rather than the day field being left wrong on purpose."
    )

    day_reserve = params.supervision_fuel_reserve_minutes(night=False, wing=WingType.FIXED_WING)
    assert day_reserve == 30, "the day figure is 14 CFR 91.151(a)(1) and must not be inflated"
    assert params.supervision_fuel_reserve_minutes(night=True, wing=WingType.ROTOR_WING) == 30, (
        "a rotorcraft has no night increase under 91.151(b); applying the airplane night "
        "floor to it would be inventing a rule"
    )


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


def test_the_refusal_arithmetic_adds_up(params, ruleset) -> None:
    """Every term is printed, so the printed terms must reconcile with the printed total.

    THE TWO MUTATIONS THIS EXISTS FOR. Subtracting the reserve twice, and charging the
    outbound leg twice instead of the recovery leg -- which is precisely the old
    return-to-origin assumption creeping back. Both make the budget more restrictive, so
    every other test in this file still passed under them: the binding test still saw
    refusals, and the starved supervisor still reached nothing. They were caught only
    incidentally, by a test about the night-operations rule.

    Reconciling the reason string catches them directly, because a doubled term makes the
    components stop summing to the total the model acted on.
    """
    scenario = generate_scenario(13)
    starved = scenario.model_copy(
        update={
            "supervision_resources": tuple(
                r.model_copy(update={"gross_endurance_minutes_before_reserve": 120})
                for r in scenario.supervision_resources
            )
        }
    )
    reasons = [
        v.reason
        for v in _reach(starved, params, ruleset).values()
        if not v.reachable and "fuel budget" in v.reason
    ]
    assert reasons, "no fuel-budget refusal to reconcile"

    pattern = re.compile(
        r"fuel budget: (-?\d+) min available on scene is below the (\d+) min minimum "
        r"\((\d+) min gross endurance, less a (\d+) min reserve, less (\d+) min out, "
        r"less (\d+) min to \S+ to refuel\)"
    )
    checked = 0
    for reason in reasons:
        match = pattern.match(reason)
        assert match, f"the refusal no longer states its terms: {reason}"
        available, minimum, gross, reserve, out, recovery = (int(g) for g in match.groups())

        # The identity the SME specification defines. A doubled term breaks it.
        assert available == gross - reserve - out - recovery, (
            f"terms do not reconcile: {gross} - {reserve} - {out} - {recovery} = "
            f"{gross - reserve - out - recovery}, but the model acted on {available}. "
            f"A term is being counted twice, or one is missing."
        )
        assert available < minimum, "refused a pair that met the minimum"
        assert gross == 120, "the record's own gross endurance was not the figure used"
        assert reserve in (30, 45), (
            f"reserve {reserve} is neither the 91.151(a)(1) day figure nor the (a)(2) night "
            "floor, so it came from somewhere this model does not document"
        )
        checked += 1
    assert checked >= 3, f"only {checked} refusals reconciled; barely exercised"


def test_the_recovery_leg_is_not_the_outbound_leg(params, ruleset) -> None:
    """The distinction the whole change rests on.

    The old model charged the outbound leg twice because it assumed the aircraft returns
    where it started. The specification is explicit that the second leg goes to a compatible
    FUELING location, which may be neither the origin nor the home base. If the two were the
    same number the change would be cosmetic, so this asserts they differ somewhere.
    """
    scenario = generate_scenario(13)
    starved = scenario.model_copy(
        update={
            "supervision_resources": tuple(
                r.model_copy(update={"gross_endurance_minutes_before_reserve": 120})
                for r in scenario.supervision_resources
            )
        }
    )
    pattern = re.compile(r"less (\d+) min out, less (\d+) min to (\S+) to refuel")
    pairs = [
        pattern.search(v.reason).groups()  # type: ignore[union-attr]
        for v in _reach(starved, params, ruleset).values()
        if not v.reachable and "fuel budget" in v.reason and pattern.search(v.reason)
    ]
    assert pairs, "no refusal names both legs"
    assert any(out != recovery for out, recovery, _ in pairs), (
        "the outbound and recovery legs are identical in every case, so the model is still "
        "effectively assuming a return to the origin"
    )


def test_a_base_without_fuel_is_not_a_fueling_site(params, ruleset) -> None:
    """The FUEL requirement is inert in this corpus, so it is proved by construction.

    Every site type a supervision aircraft may recover to happens to stock FUEL in the
    synthetic corpus, so removing the `Material.FUEL` check changes nothing and no test
    noticed -- a mutation deleting it passed the whole file. It is still a real safeguard
    for real data: `available_materials` comes from the scenario, and CISRM p.107 lists
    which aircraft a base admits, never what it has in the tanks.

    So this strips FUEL from the nearest base and asserts the model routes past it. Without
    the check the recovery leg would be measured to a base that cannot refuel the aircraft,
    which understates the fuel required and is wrong in the dangerous direction.
    """
    from tankerline.solver.context import nearest_fueling_site

    scenario = generate_scenario(13)
    incident = scenario.incidents[0]
    resource = next(
        r for r in scenario.supervision_resources if r.supervision_role is SupervisionRole.ATGS
    )

    with_fuel = nearest_fueling_site(resource, incident, scenario.sites, params)
    assert with_fuel.is_resolvable

    dry = tuple(
        site.model_copy(update={"available_materials": ()})
        if site.site_id == with_fuel.site_id
        else site
        for site in scenario.sites
    )
    without = nearest_fueling_site(resource, incident, dry, params)
    assert without.site_id != with_fuel.site_id, (
        f"{with_fuel.site_id} has no FUEL and is still the chosen fueling site"
    )
    assert without.distance_nm > with_fuel.distance_nm, (
        "routing past the dry base did not lengthen the recovery leg, so the leg is not "
        "being measured to the site actually chosen"
    )


def test_a_supervisor_with_nowhere_to_refuel_is_refused_not_zeroed(params, ruleset) -> None:
    """Nowhere to land must not be modelled as landing instantly.

    That exact defect already happened once on the delivery side: with no concept of an
    aircraft going home, every time-of-day limit was enforced against the last drop, and a
    plan whose aircraft was still airborne past the cutoff scored as legal.
    """
    scenario = generate_scenario(13)
    dry = scenario.model_copy(
        update={
            "sites": tuple(
                site.model_copy(update={"available_materials": ()}) for site in scenario.sites
            )
        }
    )
    values = list(_reach(dry, params, ruleset).values())
    assert values
    refusals = [v for v in values if not v.reachable and "nowhere to refuel" in v.reason]
    assert refusals, (
        "no supervisor was refused when every site ran dry, so an unresolvable recovery is "
        "being treated as zero distance"
    )
    assert all(not v.reachable for v in values), (
        f"{sum(1 for v in values if v.reachable)} pairs still reachable with no fuel anywhere"
    )
