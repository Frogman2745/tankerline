"""Which placeholder parameters actually change the plan?

    python scripts/sensitivity_sweep.py
    python scripts/sensitivity_sweep.py --seeds 50 --json

Sixty of seventy-five operational parameters are unverified placeholders. They are not
equally worth an SME's time: some change the answer on almost every scenario, and some
change nothing at all because nothing in the corpus reaches them. This ranks them by how
often varying one flips the plan, so verification effort goes where it moves the output.

HOW IT WORKS. Run the corpus once with the shipped values to get a baseline plan per seed.
Then, for each parameter, re-run the whole corpus with that parameter at the low end of a
plausible range and again at the high end, and count the seeds whose plan differs. One
parameter moves at a time; interactions are not measured and are not claimed.

THE RANGES ARE MINE, NOT AN SME'S. Every range below is a stated modelling assumption by
the author of this script, who is not a wildfire aviation expert. They are chosen to be
plausible rather than extreme -- a range wide enough to make anything look sensitive
proves nothing. The ranges are printed with the results so the ranking can be read as
"sensitive across THIS band" rather than as a property of the parameter itself.

WHAT "CHANGED" MEANS. The plan signature is the set of (aircraft, incident) pairs plus the
solver status. A parameter that shifts gallons or timing without moving a single aircraft
scores zero here, which is the intended reading: this measures allocation decisions, not
arithmetic.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import time
from dataclasses import asdict, dataclass, field

import yaml

from tankerline.config.parameters import DEFAULT_PARAMETERS_PATH, OpsParameters
from tankerline.config.rules import RuleSet
from tankerline.generator.synthetic import generate_scenario
from tankerline.run import run_allocation

#: (dotted-path prefix, low multiplier, high multiplier, why this band is plausible).
#: Applied to whatever the shipped value is, so a 10-minute mobilization is tested at 5
#: and 20 while a 30-minute one is tested at 15 and 60.
FAMILY_BANDS: list[tuple[str, float, float, str]] = [
    (
        "planning.mobilization_time_minutes",
        0.5,
        2.0,
        "wheels-up delay varies with crew readiness and time of day",
    ),
    (
        "cycle.service_time_minutes",
        0.5,
        2.0,
        "loading rate varies with base equipment and queueing",
    ),
    (
        "cycle.turnaround_time_minutes",
        0.5,
        2.0,
        "ground time varies with base congestion",
    ),
    (
        "synthetic_aircraft.cruise_speed_knots",
        0.8,
        1.2,
        "published cruise varies less than timing; +/-20% covers load and wind",
    ),
    (
        "cycle.max_response_radius_nm",
        0.6,
        1.4,
        "a policy limit rather than a physical one, so a wider band is plausible",
    ),
    (
        "wind.max_sustained_wind_knots",
        0.6,
        1.4,
        "category wind limits differ between agencies and airframes",
    ),
    (
        "value_at_risk.weights",
        0.25,
        4.0,
        "relative weights are pure modelling choice; a 16x spread is fair game",
    ),
    (
        "objective.weights",
        0.25,
        4.0,
        "relative weights are pure modelling choice; a 16x spread is fair game",
    ),
    # The four below are flagged by a TODO(SME) note rather than by `todo_sme: true`.
    # scripts/todo_sme.py counts them (60 of 75); a scan keyed only on the boolean field
    # misses them -- and they are exactly the ones likely to dominate, because they scale
    # the whole scoring window and every distance in the model.
    (
        "planning.default_evaluation_window_minutes",
        0.5,
        2.0,
        "how far ahead a plan is scored is a policy choice, not a measurement",
    ),
    (
        "duty.minimum_remaining_duty_minutes",
        0.5,
        3.0,
        "the floor for accepting a first sortie; agency duty rules differ",
    ),
    (
        "geometry.route_factor",
        1.0,
        1.3,
        "great-circle vs flown track; 1.0 is straight-line and cannot go lower",
    ),
    # THE THREE BELOW HAD NO BAND, so they were skipped rather than scored, and a skipped
    # parameter is as invisible to this ranking as an unread one. Fifteen of the nineteen
    # skips were supervision endurance terms -- which feed a HARD constraint, so they could
    # have been top-ranked and nobody would have known. "Not measured" printed next to a
    # top ten reads as "not important"; that is the same mistake as reporting a 0% for a
    # parameter with no consumer.
    # ENDURANCE AND RESERVE ARE SPLIT OUT, and both bands were narrowed on 2026-09-26,
    # because a flat +/-50% over the whole family was indefensible in two distinct ways.
    (
        "supervision.fuel_budget.aircraft_endurance",
        0.75,
        1.25,
        "+/-25%. At 0.5x a supervisor's whole budget after reserve is smaller than its own "
        "required time on station, so it reaches 23-26 nm while most bases sit 50-250 nm "
        "out: the low end grounded supervision everywhere instead of testing a shorter leg",
    ),
    # NO BAND FOR EITHER FUEL RESERVE, and that is a decision rather than an omission.
    # supervision.fuel_budget.fuel_reserve_minutes IS the 14 CFR 91.151(a)(1) day-VFR
    # minimum and night_reserve_floor_minutes IS the (a)(2) night one. Both are VERIFIED
    # against the regulation, so neither is an unestablished value and neither belongs in a
    # ranking of what still needs establishing. Sweeping downward would measure what happens
    # when the model breaks the regulation, which says nothing about the model; sweeping
    # upward would measure a question the SME has to answer in words rather than a band --
    # CAL FIRE flies public aircraft operations under agency policy, so the real question is
    # how far ABOVE the federal floor its own policy sits. That is in docs/SME_QUEUE.md.
    #
    # A band defined here for a parameter the inventory never yields would be dead config in
    # the one script whose whole purpose is finding values nothing reads.
    (
        "supervision.fuel_budget.minimum_useful_on_scene_minutes",
        0.5,
        1.5,
        "how long a supervisor must be usefully overhead for the trip to be worth making is "
        "a judgment, not a measurement, and 30 to 90 min are both arguable",
    ),
    (
        "supervision.fuel_budget.night_reserve_floor_minutes",
        1.0,
        1.0,
        "SOURCED to 14 CFR 91.151(a)(2) and swept at a single point on purpose: varying a "
        "regulatory floor measures nothing about the model, only about breaking the law",
    ),
    (
        "recovery.max_home_base_detour_nm",
        0.25,
        2.0,
        "a deliberately generous placeholder, so the plausible range around it is wide",
    ),
    (
        "synthetic_light_times.cutoff_minutes_from_sunset",
        0.25,
        2.0,
        "how far before sunset the official cutoff falls; -5 to -40 spans the plausible day",
    ),
    # DELIBERATELY UNBANDED: synthetic_decision_window.first_hour_local and
    # last_hour_local. A multiplier on a clock hour is not a plausible range -- 0.5x of
    # 08:00 is 04:00 -- and the window's effect is better measured by moving it as a whole
    # than by scaling one end. Reported as unmeasured rather than given a fake band.
]


@dataclass
class PlanSignature:
    assignments: frozenset
    status: str
    unmet_incidents: frozenset
    supervision: frozenset

    def differs_from(self, other: PlanSignature) -> list[str]:
        what: list[str] = []
        if self.status != other.status:
            what.append("feasibility")
        if self.assignments != other.assignments:
            what.append("assignments")
        if self.unmet_incidents != other.unmet_incidents:
            what.append("unmet demand")
        if self.supervision != other.supervision:
            what.append("supervision")
        return what


@dataclass
class Result:
    parameter: str
    placeholder: float
    low: float
    high: float
    rationale: str
    seeds_changed: int
    seeds_total: int
    changes: dict[str, int] = field(default_factory=dict)

    @property
    def percent_changed(self) -> float:
        return 100.0 * self.seeds_changed / self.seeds_total if self.seeds_total else 0.0

    @property
    def what_changed(self) -> str:
        if not self.changes:
            return "nothing"
        return ", ".join(
            f"{kind} ({count})" for kind, count in sorted(self.changes.items(), key=lambda x: -x[1])
        )


def signature_of(result) -> PlanSignature:
    plan = result.optimized_plan
    return PlanSignature(
        assignments=frozenset((a.aircraft_id, a.incident_id) for a in plan.assignments),
        status=plan.solver_status.value,
        unmet_incidents=frozenset(u.incident_id for u in plan.unmet_demand),
        supervision=frozenset(
            (s.supervision_resource_id, s.incident_id) for s in plan.supervision_assignments
        ),
    )


def placeholder_paths(raw: dict) -> list[tuple[str, int]]:
    """Every numeric parameter whose value is not yet established, by dotted path.

    THREE WAYS A VALUE COUNTS AS UNESTABLISHED, and the third was added 2026-09-26:

      1. `todo_sme: true` -- the explicit marker.
      2. A `TODO(SME)` note. Keying only on the boolean silently skipped four parameters,
         including the evaluation window and the route factor.
      3. A `verification_status` saying PENDING or UNVERIFIED.

    The third exists because the SME fuel-budget specification supplied real figures that
    nobody has checked yet: the OV-10A and OV-10D endurances are SME-supplied with a
    spot-check pending, so they carry no `todo_sme` -- there is nothing for the SME to
    supply -- and under the old rule they would have dropped straight out of this ranking
    the moment they arrived. A figure being supplied is not the same as a figure being
    right, and a sensitivity ranking is most useful for exactly the values in between.
    """
    found: list[tuple[str, int]] = []

    def walk(node, path: str) -> None:
        if not isinstance(node, dict):
            return
        if "value" in node and not isinstance(node["value"], dict):
            status = str(node.get("verification_status", ""))
            flagged = (
                node.get("todo_sme")
                or "TODO(SME)" in str(node.get("note", ""))
                or "PENDING" in status
                or "UNVERIFIED" in status
            )
            numeric = isinstance(node["value"], (int, float)) and not isinstance(
                node["value"], bool
            )
            if flagged and numeric:
                found.append((path, node["value"]))
            return
        for key, child in node.items():
            walk(child, f"{path}.{key}" if path else key)

    walk(raw.get("parameters", {}), "")
    return found


def band_for(path: str) -> tuple[float, float, str] | None:
    for prefix, low, high, why in FAMILY_BANDS:
        if path.startswith(prefix):
            return low, high, why
    return None


def scaled_band(shipped, low_mult: float, high_mult: float):
    """The low and high ends of a parameter's band.

    THE `max(1, ...)` THIS REPLACED WAS A BUG, and it produced a 100% score rather than a
    crash report. `synthetic_light_times.cutoff_minutes_from_sunset` is -20 -- twenty
    minutes BEFORE sunset -- and clamping an integer band to at least 1 turned both ends
    into +1, a cutoff AFTER sunset, which every scenario then rejected. The sweep counted
    each rejection as "the plan changed" and ranked the parameter first at 100%.

    So a guard written for positive minutes invented the single most influential parameter
    in the model. Sign is preserved now, and a negative value's band runs from nearest zero
    to furthest from it.
    """
    if isinstance(shipped, float):
        return round(shipped * low_mult, 3), round(shipped * high_mult, 3)
    if not shipped:
        return 0, 0
    low, high = round(shipped * low_mult), round(shipped * high_mult)
    if shipped > 0:
        # Never collapse a positive limit to zero: a 0-minute mobilization is not a
        # plausible end of a band, it is a different model.
        low, high = max(1, low), max(1, high)
    else:
        low, high = min(-1, low), min(-1, high)
    return (low, high) if low <= high else (high, low)


def set_at(raw: dict, dotted: str, value) -> None:
    node = raw["parameters"]
    parts = dotted.split(".")
    for part in parts:
        node = node[part]
    node["value"] = value


def baseline_signatures(seeds: range, params: OpsParameters, ruleset: RuleSet) -> dict:
    return {
        seed: signature_of(run_allocation(generate_scenario(seed, params=params), params, ruleset))
        for seed in seeds
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=50)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--top", type=int, default=100)
    args = parser.parse_args(argv)

    seeds = range(args.seeds)
    raw = yaml.safe_load(DEFAULT_PARAMETERS_PATH.read_text(encoding="utf-8"))
    ruleset = RuleSet.load()

    started = time.perf_counter()
    base = baseline_signatures(seeds, OpsParameters(copy.deepcopy(raw)), ruleset)
    if not args.json:
        print(
            f"baseline: {len(base)} seeds in {time.perf_counter() - started:.1f}s", file=sys.stderr
        )

    candidates = placeholder_paths(raw)
    results: list[Result] = []
    skipped: list[str] = []

    for index, (path, shipped) in enumerate(candidates, 1):
        band = band_for(path)
        if band is None:
            skipped.append(path)
            continue
        low_mult, high_mult, why = band
        low, high = scaled_band(shipped, low_mult, high_mult)

        changed_seeds: set[int] = set()
        changes: dict[str, int] = {}

        for value in (low, high):
            if value == shipped:
                continue
            variant = copy.deepcopy(raw)
            set_at(variant, path, value)
            params = OpsParameters(variant)
            for seed in seeds:
                try:
                    # PARAMS GO TO THE GENERATOR TOO, and that is not a tidy-up.
                    # Cruise speed now lives on the aircraft and supervision RECORDS, so
                    # a sweep that varied only the solver's copy of the config would have
                    # scored the most influential figure in the model at 0% -- and a
                    # parameter that drops out because it became invisible looks exactly
                    # like one that stopped mattering.
                    signature = signature_of(
                        run_allocation(generate_scenario(seed, params=params), params, ruleset)
                    )
                except Exception:  # noqa: BLE001 - a variant that cannot solve is a finding
                    changed_seeds.add(seed)
                    changes["error"] = changes.get("error", 0) + 1
                    continue
                what = signature.differs_from(base[seed])
                if what:
                    changed_seeds.add(seed)
                    for kind in what:
                        changes[kind] = changes.get(kind, 0) + 1

        results.append(
            Result(
                parameter=path,
                placeholder=shipped,
                low=low,
                high=high,
                rationale=why,
                seeds_changed=len(changed_seeds),
                seeds_total=len(seeds),
                changes=changes,
            )
        )
        if not args.json:
            print(f"  [{index}/{len(candidates)}] {path}", file=sys.stderr)

    results.sort(key=lambda r: (-r.seeds_changed, r.parameter))

    if args.json:
        print(json.dumps({"results": [asdict(r) for r in results], "skipped": skipped}, indent=2))
        return 0

    print()
    print("Sensitivity of placeholder parameters")
    print("=" * 108)
    print(f"{len(results)} parameters, {args.seeds} seeds each, one parameter varied at a time.")
    print("Ranges are the SCRIPT AUTHOR'S stated assumption, not an SME's. See --help.")
    print()
    print(f"{'parameter':<58}{'placeholder':>12}{'range':>16}{'% seeds':>9}  what changed")
    print("-" * 108)
    for result in results[: args.top]:
        span = f"{result.low:g}-{result.high:g}"
        print(
            f"{result.parameter:<58}{result.placeholder:>12g}{span:>16}"
            f"{result.percent_changed:>8.0f}%  {result.what_changed}"
        )

    movers = [r for r in results if r.seeds_changed]
    print()
    print(f"{len(movers)} of {len(results)} parameters changed at least one plan.")
    print(f"{len(results) - len(movers)} changed nothing across {args.seeds} seeds.")
    if skipped:
        print(f"{len(skipped)} placeholder(s) had no band defined and were skipped: {skipped}")
    print()
    print("A parameter that changed nothing is not proven irrelevant -- it may simply be")
    print("unreachable in this synthetic corpus, which is itself worth knowing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
