"""Where an aircraft lands after its last drop.

Before this existed, nothing in the model knew an aircraft has to go home, so every
time-of-day limit was enforced against the last drop rather than the landing. A plan whose
final drop fell one minute inside the official cutoff was scored legal while the aircraft
was still airborne.

The rule is the SME's, and it differs by type:

    general -- "usually homebase or nearest compatible if issues or not near main fire"
    SEATs   -- "SEAT recovers to nearest compatible base"
"""

from __future__ import annotations

import pytest

from tankerline.domain.enums import AircraftCategory, SiteOperationalStatus, SiteType
from tankerline.generator.synthetic import generate_scenario
from tankerline.routing import recovery_site
from tankerline.solver.context import build_context

SWEEP = range(20)


def _first(scenario, category: AircraftCategory):
    return next((a for a in scenario.aircraft if a.aircraft_category is category), None)


def _home_preferring(scenario, params):
    """Any aircraft whose category prefers its home base, whichever the corpus provides.

    NOT hardcoded to MAFFS. Adding a cruise-speed draw to the generator shifted the whole
    RNG stream and seed 13 stopped containing one, failing four tests for a reason that
    had nothing to do with recovery. A test that names a category is pinned to a corpus
    that is free to change.
    """
    return next(
        (a for a in scenario.aircraft if params.home_base_recovery_preferred(a.aircraft_category)),
        None,
    )


# ------------------------------------------------------------------ the SME rule


def test_a_seat_takes_the_nearest_compatible_base(params) -> None:
    """SME: "SEAT recovers to nearest compatible base"."""
    scenario = generate_scenario(13)
    seat = _first(scenario, AircraftCategory.SINGLE_ENGINE_AIRTANKER)
    assert seat is not None

    recovery = recovery_site(seat, scenario.incidents[0], scenario.sites, params)
    assert recovery.is_resolvable

    # EXACT match, not a substring. The detour message also contains the words "nearest
    # compatible base" -- "home base X is 232 nm further than the nearest compatible
    # base" -- so a substring check passes even when a SEAT has gone through the
    # home-base branch it should never enter. A mutation that made SEATs prefer home was
    # caught by nothing until this was tightened.
    assert recovery.reason == "nearest compatible base", (
        f"a SEAT recovered via {recovery.reason!r}. The SME said SEATs take the nearest "
        "compatible base outright, so it should never reach the home-base branch."
    )


def test_other_types_prefer_the_home_base(params) -> None:
    """SME: "usually homebase or nearest compatible if issues or not near main fire"."""
    scenario = generate_scenario(13)
    maffs = _home_preferring(scenario, params)
    assert maffs is not None, "no home-preferring aircraft in this scenario"

    # Give it a home base that is genuinely the nearest, so the detour rule cannot fire
    # and the home-base preference is the only thing under test. Picking an aircraft whose
    # home happened to be close made this a test of the corpus rather than of the rule.
    fire = scenario.incidents[0]
    nearest = min(
        (s for s in scenario.sites if s.site_type is SiteType.AIRTANKER_BASE),
        key=lambda s: (s.latitude - fire.latitude) ** 2 + (s.longitude - fire.longitude) ** 2,
    )
    at_home = maffs.model_copy(update={"home_base_id": nearest.site_id})

    recovery = recovery_site(at_home, fire, scenario.sites, params)
    assert recovery.is_resolvable
    assert recovery.site.site_id == nearest.site_id
    assert recovery.reason == f"home base {nearest.site_id}", (
        f"a home-preferring aircraft recovered via {recovery.reason!r} to a base that "
        "is both its home and the nearest option"
    )


def test_the_home_base_is_abandoned_when_it_is_too_far(params) -> None:
    """The "not near main fire" half of the SME's answer."""
    scenario = generate_scenario(13)
    maffs = _home_preferring(scenario, params)
    assert maffs is not None
    far_from_home = maffs.model_copy(update={"home_base_id": "SYN-ATB-99"})

    recovery = recovery_site(far_from_home, scenario.incidents[0], scenario.sites, params)
    assert recovery.is_resolvable
    assert "nearest compatible" in recovery.reason or "unavailable" in recovery.reason


def test_a_closed_home_base_is_not_used(params) -> None:
    """The "if issues" half."""
    scenario = generate_scenario(13)
    maffs = _home_preferring(scenario, params)
    assert maffs is not None
    closed = tuple(
        s.model_copy(update={"operational_status": SiteOperationalStatus.CLOSED})
        if s.site_id == maffs.home_base_id
        else s
        for s in scenario.sites
    )

    recovery = recovery_site(maffs, scenario.incidents[0], closed, params)
    if recovery.is_resolvable:
        assert recovery.site.site_id != maffs.home_base_id, "recovered to a CLOSED base"


def test_nowhere_to_land_is_reported_rather_than_assumed(params) -> None:
    """An aircraft with no landing site must not be treated as landing instantly.

    Pretending the return leg is zero is exactly how the original defect worked.
    """
    scenario = generate_scenario(13)
    maffs = _home_preferring(scenario, params)
    assert maffs is not None

    recovery = recovery_site(maffs, scenario.incidents[0], (), params)
    assert not recovery.is_resolvable
    assert recovery.distance_nm == 0.0
    assert "no open compatible base" in recovery.reason


# ------------------------------------------------------------------ the consequence


def test_the_return_leg_is_subtracted_from_the_working_window(params, ruleset) -> None:
    """The point of all of it: wheels down, not last drop, is what the cutoff bounds."""
    from datetime import timedelta

    from tankerline.timeline import resolve_all_light_windows

    offenders: list[str] = []
    for seed in SWEEP:
        scenario = generate_scenario(seed)
        try:
            windows = resolve_all_light_windows(scenario, params)
        except Exception:  # noqa: BLE001 - a scenario without light times is not the point
            continue
        ctx = build_context(scenario, params, ruleset)

        for (aircraft_id, incident_id), capacity in ctx.capacities.items():
            if not capacity.is_productive or not capacity.drop_times:
                continue
            incident = scenario.incident(incident_id)
            if incident.night_ops_authorized:
                continue
            aircraft = scenario.aircraft_by_id(aircraft_id)
            recovery = recovery_site(aircraft, incident, scenario.sites, params)
            if not recovery.is_resolvable:
                continue
            knots = aircraft.cruise_speed_knots or params.default_cruise_knots(
                aircraft.aircraft_category
            )
            home = timedelta(minutes=(recovery.distance_nm / knots) * 60.0)
            wheels_down = capacity.drop_times[-1] + home
            if wheels_down > windows[incident_id].cutoff + timedelta(minutes=1):
                offenders.append(
                    f"seed {seed}: {aircraft_id} lands {wheels_down:%H:%M} after the "
                    f"{windows[incident_id].cutoff:%H:%M} cutoff"
                )

    assert not offenders, "aircraft land after the cutoff:\n" + "\n".join(offenders[:8])


def test_seats_and_other_types_can_recover_differently(params) -> None:
    """Guards the per-category table against collapsing back to one boolean."""
    assert params.home_base_recovery_preferred(AircraftCategory.MAFFS) is True
    assert params.home_base_recovery_preferred(AircraftCategory.SINGLE_ENGINE_AIRTANKER) is False


def test_every_category_has_a_recovery_preference() -> None:
    """A category missing from the table raises rather than defaulting."""
    from tankerline.config.parameters import MissingParameterError, OpsParameters

    params = OpsParameters.load()
    for category in AircraftCategory:
        try:
            params.home_base_recovery_preferred(category)
        except MissingParameterError:
            pytest.fail(f"{category.value} has no recovery preference configured")
