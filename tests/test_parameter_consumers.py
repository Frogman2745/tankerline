"""Every placeholder parameter must have something that reads it.

THE DEFECT THIS EXISTS TO PREVENT. The sensitivity sweep ranked
`cycle.default_cruise_speed_knots` at 0% for every delivery category. That looked like a
measurement -- "varying this changes no plan" -- and it was not one. Cruise speed had
moved onto the aircraft record, so `capacity.py` read the record; the generator built
those records by loading parameters from disk, which the sweep's in-memory override never
touched. Nothing anywhere read the parameter for a delivery aircraft. The sweep was
faithfully reporting the influence of a value with no consumer.

A parameter with no consumer and a parameter with no influence produce IDENTICAL output
from a sweep, and only one of them is a finding about the model. The other is a finding
about the code, and it is the one an SME must never be handed as though it were the first.

So this file does not measure influence. It asks a narrower question with a definite
answer: when the whole system runs, is this value ever read at all? Anything that is not
gets named here with a reason, or it is a bug.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

from tankerline.config.parameters import (
    DEFAULT_PARAMETERS_PATH,
    OpsParameters,
    record_parameter_reads,
)
from tankerline.config.rules import RuleSet
from tankerline.domain.enums import AircraftCategory
from tankerline.generator.synthetic import generate_scenario
from tankerline.nl.fixtures import eval_scenario
from tankerline.nl.parser import ConstraintParser
from tankerline.nl.providers.pattern_provider import PatternProvider
from tankerline.run import run_allocation

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from sensitivity_sweep import placeholder_paths  # noqa: E402

SEEDS = range(25)

#: Parameters nothing reads on the paths exercised here, each with the reason.
#:
#: NOT a place to park a dead parameter. Every entry is a claim that the value is
#: unreachable for a stated structural reason, and every one of them is a thing that
#: should be fixed or deliberately accepted -- never merely tolerated because a test went
#: red. An entry whose value starts being read has to come OFF, or the list hides the
#: recovery as effectively as it hides the defect.
UNREACHABLE: dict[str, str] = {
    # DATA_SPEC section 2 lists WATER_SCOOPER as "enum only in Phase 0; not modeled", and
    # the generator never produces one. A declared gap, not a dead parameter.
    "cycle.max_response_radius_nm.by_category.WATER_SCOOPER": "no scooper is modelled",
    "cycle.turnaround_time_minutes.by_category.WATER_SCOOPER": "no scooper is modelled",
    "planning.mobilization_time_minutes.by_category.WATER_SCOOPER": "no scooper is modelled",
    "synthetic_aircraft.cruise_speed_knots.by_category.WATER_SCOOPER": "no scooper is modelled",
    "wind.max_sustained_wind_knots.by_category.WATER_SCOOPER": "no scooper is modelled",
    # The generator produces ATGS, LEAD and ASM only. ATCO and HLCO are real roles that
    # the California chart names -- "Lead/ATCO/ASM" is a requirement group in the ruleset
    # -- so this is a CORPUS GAP and not a declared one. Generating them would re-roll
    # every seeded scenario, so it is queued rather than done in passing.
    "supervision.endurance.default_endurance_minutes.by_role.ATCO": "corpus generates no ATCO",
    "supervision.endurance.default_fuel_reserve_minutes.by_role.ATCO": "corpus generates no ATCO",
    "supervision.endurance.default_required_time_on_station_minutes.by_role.ATCO": (
        "corpus generates no ATCO"
    ),
    "supervision.endurance.default_endurance_minutes.by_role.HLCO": "corpus generates no HLCO",
    "supervision.endurance.default_fuel_reserve_minutes.by_role.HLCO": "corpus generates no HLCO",
    "supervision.endurance.default_required_time_on_station_minutes.by_role.HLCO": (
        "corpus generates no HLCO"
    ),
    # The third layer of reload-time resolution: site override, then category, then
    # delivery system. `by_category` is exhaustive over AircraftCategory -- which
    # test_the_reload_fallback_is_unreachable_because_by_category_is_exhaustive proves
    # rather than assumes -- so the third layer can never fire. It is kept as a genuine
    # safety net for a category added and not listed, and it is dead until that happens.
    "cycle.service_time_minutes.by_delivery_system.AIRTANKER_FIXED_TANK": (
        "unreachable while by_category is exhaustive"
    ),
    "cycle.service_time_minutes.by_delivery_system.BUCKET": (
        "unreachable while by_category is exhaustive"
    ),
    "cycle.service_time_minutes.by_delivery_system.FIXED_TANK_GROUND_FILL": (
        "unreachable while by_category is exhaustive"
    ),
    "cycle.service_time_minutes.by_delivery_system.FIXED_TANK_SNORKEL": (
        "unreachable while by_category is exhaustive"
    ),
    # Every generated scenario states its own evaluation window, so the default is never
    # consulted. It would be reached by a scenario that omitted one.
    "planning.default_evaluation_window_minutes": "every scenario supplies its own window",
    # LIVE CODE, unreachable corpus. timeline.py:116 reads this before refusing to invent
    # astronomical light times, and every synthetic scenario supplies official ones, so the
    # branch never runs. Reachable by a scenario that omits them.
    "light.allow_computed_fallback": "every scenario supplies official light times",
    # Zero-valued entries for categories that carry no payload or are not modelled. Reading
    # them would mean asking a Lead Plane how long it takes to reload.
    "cycle.service_time_minutes.by_category.AIR_TACTICAL": "carries no payload to load",
    "cycle.service_time_minutes.by_category.LEAD_PLANE": "carries no payload to load",
    "cycle.service_time_minutes.by_category.ASM": "carries no payload to load",
    "cycle.service_time_minutes.by_category.WATER_SCOOPER": "no scooper is modelled",
    "cycle.service_time_minutes.by_delivery_system.SCOOPER": "no scooper is modelled",
    "cycle.service_time_minutes.by_delivery_system.NONE": (
        "a delivery system of NONE never reloads"
    ),
    # Recovery is only resolved for an aircraft that delivered something, so a supervision
    # category never reaches the table. Kept for the same reason the service times are.
    "recovery.home_base_preferred.by_category.AIR_TACTICAL": "supervision does not reload",
    "recovery.home_base_preferred.by_category.LEAD_PLANE": "supervision does not reload",
    "recovery.home_base_preferred.by_category.ASM": "supervision does not reload",
    "recovery.home_base_preferred.by_category.WATER_SCOOPER": "no scooper is modelled",
}


@pytest.fixture(scope="module")
def paths_read() -> set[str]:
    """Every parameter path read while the whole system runs.

    Both entry points, because a parameter can be live on one and invisible on the other:
    `objective.weights.soft_dispatcher_preference` is read only by the natural-language
    parser, and scored 0% in a sweep that exercises allocation alone. That is a limit of
    the sweep, not a dead parameter, and the distinction is the entire point of this file.
    """
    raw = yaml.safe_load(DEFAULT_PARAMETERS_PATH.read_text(encoding="utf-8"))
    params = OpsParameters(raw)
    ruleset = RuleSet.load()

    with record_parameter_reads() as seen:
        for seed in SEEDS:
            run_allocation(generate_scenario(seed, params=params), params, ruleset)

        scenario = eval_scenario()
        parser = ConstraintParser(PatternProvider(), params=params)
        for utterance in (
            "Cap Cedar at 2 aircraft",
            "Do not send TANKER 910 to Cedar",
            "Prefer TANKER 910 for Cedar",
        ):
            parser.parse(utterance, scenario)

    return set(seen)


def test_every_parameter_has_a_consumer(paths_read) -> None:
    """The test that would have caught the cruise speed defect.

    EVERY parameter, not only the placeholders. Restricting it to placeholders would have
    missed the more serious case: `airtanker.vlat_requires_approved_reload_base` was
    SOURCED to CISRM p.91 with a citation page, had an accessor, and had no caller. A cited
    rule that nothing consults is worse than an unverified number, because the citation is
    what persuades a reader not to check.
    """
    params = OpsParameters.load()
    candidates = [parameter.path for parameter in params.iter_leaves()]
    assert len(candidates) > 100, "the inventory is too small; this test proves nothing"

    orphans = sorted(p for p in candidates if p not in paths_read and p not in UNREACHABLE)
    assert not orphans, (
        f"{len(orphans)} parameter(s) are never read while the whole system runs, so any "
        f"sweep score for them is meaningless rather than low, and any rule they appear to "
        f"govern is governed by something else: {orphans}"
    )


def test_every_placeholder_parameter_has_a_consumer(paths_read) -> None:
    """The narrower claim, stated separately because it is the one the sweep depends on."""
    raw = yaml.safe_load(DEFAULT_PARAMETERS_PATH.read_text(encoding="utf-8"))
    candidates = [path for path, _ in placeholder_paths(raw)]
    assert candidates, "the placeholder inventory is empty, so this test proves nothing"

    orphans = sorted(p for p in candidates if p not in paths_read and p not in UNREACHABLE)
    assert not orphans, f"{len(orphans)} placeholder parameter(s) have no consumer: {orphans}"


def test_the_unreachable_list_does_not_hide_a_recovery(paths_read) -> None:
    """An excused parameter that starts being read must come off the list.

    Without this the list is write-only: a parameter goes on when it breaks the test and
    stays there after the reason evaporates, which is how an exception list stops meaning
    anything.
    """
    now_live = sorted(path for path in UNREACHABLE if path in paths_read)
    assert not now_live, (
        f"{now_live} are read now and must come off UNREACHABLE, which otherwise hides "
        "restored coverage exactly as well as it hides a defect"
    )


def test_every_unreachable_entry_states_a_structural_reason() -> None:
    known = {parameter.path for parameter in OpsParameters.load().iter_leaves()}

    stale = sorted(path for path in UNREACHABLE if path not in known)
    assert not stale, f"{stale} are no longer placeholders at all; drop them from the list"

    thin = sorted(path for path, reason in UNREACHABLE.items() if len(reason) < 20)
    assert not thin, f"{thin} are excused with no reason worth reading"


def test_the_reload_fallback_is_unreachable_because_by_category_is_exhaustive() -> None:
    """Proves the claim four UNREACHABLE entries rest on, rather than repeating it.

    `params.reload_minutes` resolves site override, then category, then delivery system.
    If every category is listed the third layer cannot fire -- so the delivery-system
    values are dead config, and they are dead for a reason that a future category would
    undo. Asserting it here means the exception list is standing on a checked property
    and not on my say-so.
    """
    params = OpsParameters.load()
    missing = [
        category.value
        for category in AircraftCategory
        if category.value not in params.node("cycle.service_time_minutes.by_category")  # type: ignore[operator]
    ]
    assert not missing, (
        f"{missing} are absent from cycle.service_time_minutes.by_category, so the "
        "delivery-system fallback IS reachable and those entries must leave UNREACHABLE"
    )


def test_the_recorder_records(paths_read) -> None:
    """A recorder that silently recorded nothing would make every test above vacuous."""
    assert len(paths_read) > 40, f"only {len(paths_read)} parameters read; recorder broken"
    assert "geometry.route_factor.by_wing.FIXED_WING" in paths_read

    with record_parameter_reads() as seen:
        OpsParameters.load().value("geometry.earth_radius_nm")
    assert seen == {"geometry.earth_radius_nm"}, seen


def test_the_sweeps_band_arithmetic_keeps_a_negative_value_negative() -> None:
    """A guard written for positive minutes invented a 100% result.

    `synthetic_light_times.cutoff_minutes_from_sunset` is -20, twenty minutes BEFORE
    sunset. The sweep clamped integer bands to at least 1, which turned both ends of its
    band into +1 -- a cutoff AFTER sunset -- and every scenario rejected it. The sweep
    counted each rejection as a changed plan and ranked the parameter first, at 100%,
    above every real result in the table.

    The lesson is the same one this file exists for: a number a sweep prints is only a
    measurement if the thing being varied is the thing you meant to vary.
    """
    from sensitivity_sweep import scaled_band

    low, high = scaled_band(-20, 0.25, 2.0)
    assert low < high < 0, f"a cutoff before sunset became {low}..{high}"
    assert (low, high) == (-40, -5)

    # Positive limits must never collapse to zero: a 0-minute mobilization is a different
    # model, not the low end of a plausible range.
    assert scaled_band(1, 0.25, 2.0) == (1, 2)
    assert scaled_band(15, 0.5, 2.0) == (8, 30)
    assert scaled_band(0, 0.5, 2.0) == (0, 0)
