"""Print a scenario in plain text so an expert can judge it.

    python -m tankerline.replay.describe 13

This deliberately prints the *situation only* -- incidents, aircraft, sites, the clock --
and never the plan. Showing someone the system's answer before asking what they expect
anchors them to it, and an anchored judgment is worth nothing as an evaluation. Run the
plan afterwards if you want to compare; write the case first.
"""

from __future__ import annotations

import argparse

from tankerline.generator.synthetic import generate_scenario


def describe(seed: int, **kwargs: object) -> str:
    scenario = generate_scenario(seed, **kwargs)  # type: ignore[arg-type]
    lines: list[str] = []

    lines.append(f"scenario {scenario.scenario_id}  (seed {seed})")
    lines.append(f"decision time: {scenario.decision_time:%Y-%m-%d %H:%M}")
    lines.append("")

    lines.append("INCIDENTS")
    for incident in scenario.incidents:
        lines.append(f"  {incident.incident_id}  {incident.incident_name}")
        lines.append(
            f"    priority {incident.incident_priority}  "
            f"phase {incident.attack_phase.value}  "
            f"visibility {incident.visibility_condition.value}"
        )
        if incident.requested_delivery_gallons is not None:
            lines.append(f"    requested {incident.requested_delivery_gallons:,.0f} gal")
        if incident.requested_aircraft_by_category:
            wanted = ", ".join(
                f"{count}x {category.value}"
                for category, count in sorted(incident.requested_aircraft_by_category.items())
            )
            lines.append(f"    requested {wanted}")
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
        lines.append(f"    at {incident.latitude:.3f}, {incident.longitude:.3f}")
    lines.append("")

    lines.append("AIRCRAFT")
    for aircraft in scenario.aircraft:
        detail = [aircraft.current_status.value]
        if aircraft.ia_rated is False:
            detail.append("not IA rated")
        if aircraft.foreign_government:
            detail.append("foreign government")
        lines.append(
            f"  {aircraft.aircraft_id:<12} {aircraft.callsign:<12} "
            f"{aircraft.aircraft_category.value:<24} {', '.join(detail)}"
        )
    lines.append("")

    lines.append("SITES")
    for site in scenario.sites:
        lines.append(f"  {site.site_id:<14} {site.site_name:<28} {site.site_type.value}")
    lines.append("")

    if scenario.supervision_resources:
        lines.append("SUPERVISION AVAILABLE")
        for resource in scenario.supervision_resources:
            lines.append(
                f"  {resource.supervision_resource_id:<14} "
                f"{resource.supervision_role.value:<10} {resource.resource_status.value}"
            )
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
