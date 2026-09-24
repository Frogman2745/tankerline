"""Run the natural-language constraint parsing eval.

    python scripts/eval_nl_parser.py                     # offline pattern provider
    python scripts/eval_nl_parser.py --provider anthropic
    python scripts/eval_nl_parser.py --provider anthropic --model claude-opus-5-5

The offline provider needs no key and costs nothing, but its score measures the harness,
not the system -- see the docstring in ``nl/providers/pattern_provider.py``. The number
worth quoting comes from a real model.
"""

from __future__ import annotations

import argparse
import sys

from tankerline.nl.evaluate import format_report, load_labels, run_eval
from tankerline.nl.fixtures import eval_scenario
from tankerline.nl.parser import ConstraintParser
from tankerline.nl.providers.pattern_provider import PatternProvider


def build_provider(name: str, model: str | None):
    if name == "pattern":
        return PatternProvider()
    if name == "anthropic":
        from tankerline.nl.providers.anthropic_provider import (
            DEFAULT_MODEL,
            AnthropicProvider,
        )

        return AnthropicProvider(model=model or DEFAULT_MODEL)
    raise SystemExit(f"unknown provider {name!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", default="pattern", choices=["pattern", "anthropic"])
    parser.add_argument("--model", default=None)
    parser.add_argument("--show-failures", type=int, default=10)
    parser.add_argument(
        "--fail-under",
        type=float,
        default=None,
        help="Exit non-zero if exact-match rate falls below this (0-1).",
    )
    args = parser.parse_args(argv)

    provider = build_provider(args.provider, args.model)
    if not provider.is_available():
        print(
            f"provider {provider.name!r} is not configured "
            "(ANTHROPIC_API_KEY is unset). Nothing was run.",
            file=sys.stderr,
        )
        return 2

    report = run_eval(ConstraintParser(provider), eval_scenario(), load_labels())
    print(format_report(report, show_failures=args.show_failures))

    if report.hallucinated or report.assignment_leaks:
        print("\nFAILED: a reference was invented, or an assignment leaked.", file=sys.stderr)
        return 1

    if args.fail_under is not None and report.exact_match_rate < args.fail_under:
        print(
            f"\nFAILED: exact match {report.exact_match_rate:.1%} is below {args.fail_under:.1%}.",
            file=sys.stderr,
        )
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
