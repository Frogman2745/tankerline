"""Print a scenario in plain text so an expert can judge it.

    python -m tankerline.replay.describe 13

This deliberately prints the *situation only* -- incidents, aircraft, sites, the clock --
and never the plan. Showing someone the system's answer before asking what they expect
anchors them to it, and an anchored judgment is worth nothing as an evaluation. Run the
plan afterwards if you want to compare; write the case first.

WHAT THIS PRINTS IS WHAT THE MODEL ACTUALLY HOLDS. The first version gave every aircraft a
status and no position, which made the governing standard for initial attack -- distance
-- impossible to apply. It is a situation report, so anything it leaves out is something
the judge is being asked to decide without, and that is worth being exact about.

One omission is deliberate and cannot be fixed here: THERE IS NO FIRE SIZE. ``Incident``
carries no acreage, and domain/incident.py refuses to derive a demand cap from one. The
nearest thing the model holds is how much the incident can absorb, stated explicitly per
scenario, and that is what the size line shows.
"""

from __future__ import annotations

import argparse

from tankerline.config.parameters import OpsParameters
from tankerline.domain.scenario import Scenario
from tankerline.generator.synthetic import generate_scenario
from tankerline.geo import distance_nm
from tankerline.resolve import resolve_position
from tankerline.solver.context import endurance_basis, supervision_position


def _place(scenario: Scenario, location_id: str | None) -> str:
    """A location id with its human name, so a bare id is not the whole answer."""
    if location_id is None:
        return "position not resolvable"
    for site in scenario.sites:
        if site.site_id == location_id:
            return f"{site.site_id} {site.site_name}"
    for incident in scenario.incidents:
        if incident.incident_id == location_id:
            return f"over {incident.incident_id}"
    return location_id


def _distance_table(
    scenario: Scenario,
    params: OpsParameters,
    rows: list[tuple[str, str, tuple[float, float] | None]],
) -> list[str]:
    """One row per resource, one column per incident.

    Direct line, NO route factor. The route factor is a modelling assumption about how
    much longer a flown track is than the straight line; the straight line is the
    situation. Scaling every candidate by the same multiplier would change the numbers
    without changing which fire is nearer, and would hand a judge an assumption dressed
    as geometry.
    """
    width = 46
    lines = [" " * width + "".join(f"{i.incident_id[-6:]:>9}" for i in scenario.incidents)]
    for identifier, where, position in rows:
        label = f"  {identifier:<14} {where:<30}"[:width].ljust(width)
        if position is None:
            lines.append(label + "   position not resolvable")
            continue
        lines.append(
            label
            + "".join(
                f"{distance_nm(position, (i.latitude, i.longitude), params):>9.0f}"
                for i in scenario.incidents
            )
        )
    return lines


def _incident_lines(scenario: Scenario) -> list[str]:
    lines: list[str] = ["INCIDENTS"]
    for incident in scenario.incidents:
        lines.append(f"  {incident.incident_id}  {incident.incident_name}")
        lines.append(
            f"    priority {incident.incident_priority}  "
            f"phase {incident.attack_phase.value}  "
            f"visibility {incident.visibility_condition.value}"
        )
        if incident.requested_missions:
            lines.append(
                "    missions requested: " + ", ".join(m.value for m in incident.requested_missions)
            )
        cap = incident.resolve_demand_cap(is_synthetic=scenario.is_synthetic)
        assumed = ", a stated assumption" if cap.is_assumption else ""
        lines.append(
            f"    can absorb: {cap.value:,.0f} {cap.unit.value.lower()} "
            f"({cap.source.value}{assumed})"
        )
        if incident.requested_aircraft_by_category:
            wanted = ", ".join(
                f"{count}x {category.value}"
                for category, count in sorted(incident.requested_aircraft_by_category.items())
            )
            lines.append(f"    requested {wanted}")
        if incident.supervision_requested_by:
            lines.append(
                "    supervision requested: "
                + ", ".join(r.value for r in incident.supervision_requested_by)
            )
        wind = (
            f"{incident.sustained_wind_knots:.0f} kt sustained"
            if incident.sustained_wind_knots is not None
            else "NOT REPORTED -- not the same as calm, and means no wind limit applies"
        )
        lines.append(f"    wind: {wind}")
        flags = [
            name
            for name, on in (
                ("congested/WUI", incident.congested_or_wui),
                ("weather complexity", incident.turbulence_or_weather_complexity),
                ("night ops authorized", incident.night_ops_authorized),
            )
            if on
        ]
        if flags:
            lines.append(f"    {', '.join(flags)}")
        if incident.no_divert_aircraft_ids:
            lines.append(f"    IC No Divert: {', '.join(incident.no_divert_aircraft_ids)}")
        if incident.supervision_group_id:
            lines.append(f"    supervision group {incident.supervision_group_id}")
        lines.append(f"    at {incident.latitude:.3f}, {incident.longitude:.3f}")
    return lines


def describe(seed: int, **kwargs: object) -> str:
    scenario = generate_scenario(seed, **kwargs)  # type: ignore[arg-type]
    params = OpsParameters.load()
    lines: list[str] = []

    lines.append(f"scenario {scenario.scenario_id}  (seed {seed})")
    lines.append(f"decision time: {scenario.decision_time:%Y-%m-%d %H:%M}")
    if scenario.official_light_times:
        light = scenario.official_light_times[0]
        lines.append(
            f"light:         sunrise {light.sunrise:%H:%M}   start-up {light.start_up:%H:%M}"
            f"   cutoff {light.cutoff:%H:%M}   sunset {light.sunset:%H:%M}"
        )
    lines.append("")

    lines.extend(_incident_lines(scenario))
    lines.append("")

    lines.append("AIRCRAFT")
    aircraft_rows: list[tuple[str, str, tuple[float, float] | None]] = []
    for aircraft in scenario.aircraft:
        detail = [aircraft.current_status.value]
        if aircraft.assigned_incident_id:
            detail.append(f"committed to {aircraft.assigned_incident_id}")
        if aircraft.divertibility.value != "DIVERTIBLE":
            detail.append(aircraft.divertibility.value)
        if aircraft.ia_rated is False:
            detail.append("not IA rated")
        if aircraft.foreign_government:
            detail.append("foreign government")
        if aircraft.seat_level is not None:
            detail.append(aircraft.seat_level.value)
        if aircraft.night_capable:
            detail.append("night qualified")
        try:
            latitude, longitude, where = resolve_position(aircraft, scenario)
            position: tuple[float, float] | None = (latitude, longitude)
        except Exception:  # noqa: BLE001 - an unplaceable aircraft is part of the situation
            position, where = None, None
        lines.append(
            f"  {aircraft.aircraft_id:<12} {aircraft.callsign:<8} "
            f"{aircraft.aircraft_category.value:<24} "
            f"{aircraft.nominal_payload_gallons:>6,.0f} gal  "
            f"{aircraft.cruise_speed_knots or 0:>3.0f} kt  "
            f"{aircraft.remaining_duty_minutes or 0:>3} min duty"
        )
        lines.append(f"      {', '.join(detail)}  --  at {_place(scenario, where)}")
        aircraft_rows.append((aircraft.aircraft_id, _place(scenario, where), position))
    lines.append("")

    lines.append("DISTANCE FROM EACH AIRCRAFT, direct line nm (no route factor, no terrain)")
    lines.extend(_distance_table(scenario, params, aircraft_rows))
    lines.append("")

    lines.append("SITES")
    for site in scenario.sites:
        materials = ", ".join(m.value for m in site.available_materials) or "none listed"
        lines.append(
            f"  {site.site_id:<14} {site.site_name:<30} {site.site_type.value:<24} "
            f"{site.operational_status.value}  [{materials}]"
        )
    lines.append("")

    if scenario.supervision_resources:
        lines.append("SUPERVISION AVAILABLE  (endurance figure and how well established)")
        supervision_rows: list[tuple[str, str, tuple[float, float] | None]] = []
        for resource in scenario.supervision_resources:
            extra: list[str] = []
            if resource.endorsements:
                extra.append(", ".join(resource.endorsements))
            if resource.coverage_mode.value != "SINGLE_INCIDENT":
                group = (
                    f", group {resource.supervision_group_id}"
                    if resource.supervision_group_id
                    else ""
                )
                extra.append(
                    f"{resource.coverage_mode.value} up to "
                    f"{resource.max_simultaneous_incidents}{group}"
                )
            lines.append(
                f"  {resource.supervision_resource_id:<14} "
                f"{resource.supervision_role.value:<10} {resource.resource_status.value:<20} "
                f"{resource.cruise_speed_knots or 0:>3.0f} kt  "
                f"{endurance_basis(resource, params)}"
            )
            where = _place(scenario, resource.current_location_id)
            lines.append(f"      at {where}" + (f"  --  {'; '.join(extra)}" if extra else ""))
            supervision_rows.append(
                (
                    resource.supervision_resource_id,
                    where,
                    supervision_position(resource, scenario),
                )
            )
        lines.append("")
        lines.append("DISTANCE FROM EACH SUPERVISION RESOURCE, direct line nm")
        lines.extend(_distance_table(scenario, params, supervision_rows))
        lines.append("")

    lines.append("Write what you think should happen, and why, before running the plan.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seed", type=int)
    parser.add_argument("--decision-hour", type=int, default=None)
    parser.add_argument("--real-bases", action="store_true")
    args = parser.parse_args(argv)

    print(
        describe(
            args.seed,
            decision_hour=args.decision_hour,
            use_real_bases=args.real_bases,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
