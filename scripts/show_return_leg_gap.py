"""Evidence for the timing conflict in docs/GAP_ANALYSIS.md item 3.

    python scripts/show_return_leg_gap.py

Diagnostic only. It changes nothing and proposes nothing: it exists so the finding can be
checked rather than believed. The migration that would fix it is step 1 of the gap
analysis and is not implemented.

WHAT IT SHOWS: every time-of-day limit in this model is enforced against the *last drop*
over the fire, because the model has no concept of an aircraft flying home. An aircraft
that drops one minute before the official daylight cutoff satisfies the check and is then
airborne for however long the leg back to a base takes. This prints how much slack each
late-day assignment has, beside the return leg it has not accounted for.
"""

from __future__ import annotations

import argparse
from datetime import timedelta

from tankerline.config.parameters import OpsParameters
from tankerline.generator.synthetic import generate_scenario
from tankerline.geo import distance_nm
from tankerline.run import run_allocation
from tankerline.timeline import resolve_all_light_windows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=60)
    parser.add_argument("--hours", type=int, nargs="+", default=[16, 17, 18])
    parser.add_argument("--show", type=int, default=8)
    args = parser.parse_args(argv)

    params = OpsParameters.load()
    rows: list[tuple[float, float, int, int, str, str]] = []

    for seed in range(args.seeds):
        for hour in args.hours:
            scenario = generate_scenario(seed, decision_hour=hour)
            try:
                windows = resolve_all_light_windows(scenario, params)
            except Exception:  # noqa: BLE001 - a scenario without light times is not the point
                continue

            result = run_allocation(scenario, params)
            for assignment in result.optimized_plan.assignments:
                window = windows[assignment.incident_id]
                last_drop = assignment.estimated_arrival_at + timedelta(
                    minutes=(assignment.cycle_time_minutes or 0)
                    * max(assignment.sorties_in_window - 1, 0)
                )
                slack = (window.cutoff - last_drop).total_seconds() / 60

                site = next(
                    (s for s in scenario.sites if s.site_id == assignment.refill_site_id), None
                )
                if site is None or not site.has_coordinates:
                    continue
                incident = scenario.incident(assignment.incident_id)
                leg_nm = distance_nm(
                    (incident.latitude, incident.longitude),
                    (site.latitude, site.longitude),
                    params,
                )
                rows.append(
                    (slack, leg_nm, seed, hour, assignment.aircraft_id, assignment.incident_id)
                )

    if not rows:
        print("no assignments with resolvable light times; nothing to show")
        return 0

    rows.sort()
    print("Slack between the last drop and the official daylight cutoff,")
    print("beside the return leg the model does not account for.\n")
    print(f"{'slack (min)':>12}  {'return (nm)':>11}   assignment")
    for slack, leg_nm, seed, hour, aircraft_id, incident_id in rows[: args.show]:
        print(
            f"{slack:>12.1f}  {leg_nm:>11.1f}   seed {seed} h{hour} {aircraft_id} -> {incident_id}"
        )

    within_hour = sum(1 for row in rows if row[0] < 60)
    print()
    print(f"{within_hour} of {len(rows)} assignments finish within 60 minutes of the cutoff.")
    print(
        "An optimiser packing against its boundary is correct behaviour. It is also why\n"
        "the boundary has to be the right quantity: see docs/GAP_ANALYSIS.md item 3."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
