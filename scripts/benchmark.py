"""Measure what one run costs in time, and count what it costs in model calls.

    python scripts/benchmark.py
    python scripts/benchmark.py --runs 60 --json

Reports p50 and p95 rather than a mean. A mean over a solver hides the tail, and the tail
is the number that matters: a dispatcher waiting on a plan experiences p95, not the
average. Every figure here is wall-clock on the machine that ran it, so it is a
measurement of this laptop, not a service level.

Scenario size is reported alongside the timings because it dominates them. Quoting a
latency without the size it was measured at is quoting nothing.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from dataclasses import asdict, dataclass

from tankerline.config.parameters import OpsParameters
from tankerline.config.rules import RuleSet
from tankerline.domain.provenance import SourceCatalog
from tankerline.generator.synthetic import generate_scenario
from tankerline.nl.parser import ConstraintParser
from tankerline.nl.providers.pattern_provider import PatternProvider
from tankerline.run import run_allocation
from tankerline.solver.context import build_context
from tankerline.solver.model import solve
from tankerline.validation.validate import validate_plan


@dataclass
class Timing:
    label: str
    runs: int
    p50_ms: float
    p95_ms: float
    min_ms: float
    max_ms: float

    @classmethod
    def of(cls, label: str, samples: list[float]) -> Timing:
        ordered = sorted(samples)
        return cls(
            label=label,
            runs=len(ordered),
            p50_ms=statistics.median(ordered) * 1000,
            # Nearest-rank p95: with 30 samples the mean-based interpolation invents a
            # value between two observations, and an invented tail is worse than a
            # slightly pessimistic real one.
            p95_ms=ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))] * 1000,
            min_ms=ordered[0] * 1000,
            max_ms=ordered[-1] * 1000,
        )


def _time(fn, repeats: int) -> list[float]:
    samples: list[float] = []
    for _ in range(repeats):
        start = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - start)
    return samples


def benchmark(runs: int) -> dict[str, object]:
    params = OpsParameters.load()
    ruleset = RuleSet.load()
    catalog = SourceCatalog.load()

    seeds = list(range(runs))
    scenarios = [generate_scenario(seed) for seed in seeds]

    sizes = {
        "incidents": [len(s.incidents) for s in scenarios],
        "aircraft": [len(s.aircraft) for s in scenarios],
        "sites": [len(s.sites) for s in scenarios],
    }

    timings: list[Timing] = []

    # End to end: what /api/plan does, minus HTTP.
    samples = []
    for scenario in scenarios:
        start = time.perf_counter()
        run_allocation(scenario, params=params, ruleset=ruleset, catalog=catalog)
        samples.append(time.perf_counter() - start)
    timings.append(Timing.of("run_allocation (both plans, validated)", samples))

    # The solver alone.
    contexts = [build_context(s, params, ruleset) for s in scenarios]
    samples = []
    for ctx in contexts:
        start = time.perf_counter()
        solve(ctx)
        samples.append(time.perf_counter() - start)
    timings.append(Timing.of("solve (CP-SAT only)", samples))

    # The independent validator alone.
    plans = [solve(ctx) for ctx in contexts]
    samples = []
    for plan, scenario in zip(plans, scenarios, strict=True):
        start = time.perf_counter()
        validate_plan(plan, scenario, params, ruleset, catalog)
        samples.append(time.perf_counter() - start)
    timings.append(Timing.of("validate_plan (independent checker)", samples))

    # Constraint parsing, offline provider. Measures the harness, not a model.
    parser = ConstraintParser(PatternProvider(), params)
    scenario = scenarios[0]
    message = "Hold SYN-AC-000, and keep SYN-AC-003 off SYN-INC-01."
    samples = _time(lambda: parser.parse(message, scenario), runs)
    timings.append(Timing.of("parse constraints (offline pattern provider)", samples))

    # The whole round trip a browser sees, including serialisation. Slower than
    # run_allocation by the cost of building the response, which is worth seeing
    # separately: it is the only part a user waits on that is not the solver.
    from fastapi.testclient import TestClient

    from tankerline.api.app import create_app

    client = TestClient(create_app())
    client.post("/api/plan", json={"seed": 0})  # warm the lazily built services
    samples = []
    for seed in seeds:
        start = time.perf_counter()
        response = client.post("/api/plan", json={"seed": seed})
        samples.append(time.perf_counter() - start)
        response.raise_for_status()
    timings.append(Timing.of("POST /api/plan (whole round trip, in process)", samples))

    return {
        "timings": [asdict(t) for t in timings],
        "scenario_size": {
            key: {"min": min(values), "median": statistics.median(values), "max": max(values)}
            for key, values in sizes.items()
        },
        "model_calls_per_plan": {
            "without_dispatcher_message": 0,
            "with_dispatcher_message": 1,
            "during_solving": 0,
            "note": (
                "The solver never calls a model. The only call is the one that parses a "
                "dispatcher's message into constraints, and it happens once, before "
                "solving. Cost per plan is therefore bounded by one structured-extraction "
                "call regardless of how hard the allocation problem is."
            ),
        },
    }


def format_report(result: dict[str, object]) -> str:
    lines = ["Benchmark", "=" * 78, ""]

    size = result["scenario_size"]
    assert isinstance(size, dict)
    lines.append("Scenario size over the measured seeds (min / median / max):")
    for key, stats in size.items():
        lines.append(f"  {key:<11} {stats['min']} / {stats['median']} / {stats['max']}")
    lines.append("")

    lines.append(f"{'':<52}{'p50':>10}{'p95':>10}")
    timings = result["timings"]
    assert isinstance(timings, list)
    for timing in timings:
        lines.append(f"  {timing['label']:<50}{timing['p50_ms']:>8.1f}ms{timing['p95_ms']:>8.1f}ms")
    runs = timings[0]["runs"] if timings else 0
    lines.append("")
    lines.append(f"{runs} runs each. Wall clock on the machine that ran this.")
    lines.append("")

    calls = result["model_calls_per_plan"]
    assert isinstance(calls, dict)
    lines.append("Model calls per plan:")
    lines.append(f"  without a dispatcher message   {calls['without_dispatcher_message']}")
    lines.append(f"  with a dispatcher message      {calls['with_dispatcher_message']}")
    lines.append(f"  during solving                 {calls['during_solving']}")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    result = benchmark(args.runs)
    print(json.dumps(result, indent=2) if args.json else format_report(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
