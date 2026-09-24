"""Run the expert replay eval.

    python scripts/eval_replay.py
    python scripts/eval_replay.py --require-sme      # exit non-zero until an SME has judged

The headline number this prints is expert agreement, and it stays "not yet measured" until
``evals/data/expert_replays.jsonl`` contains judgments written by a subject matter expert.
The engineer-authored cases in that file exercise the harness. They are not validation, and
this script will not let them be reported as if they were.

``--require-sme`` is for a CI job that should fail while the expert set is still empty. It
is off by default so the harness stays runnable in the meantime.
"""

from __future__ import annotations

import argparse
import sys

from tankerline.replay.case import Authorship, load_cases
from tankerline.replay.report import format_report
from tankerline.replay.score import run_replay


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--show-disagreements", type=int, default=20)
    parser.add_argument(
        "--require-sme",
        action="store_true",
        help="Exit non-zero if no SME has authored a judgment.",
    )
    parser.add_argument(
        "--fail-under",
        type=float,
        default=None,
        help="Exit non-zero if EXPERT agreement falls below this (0-1). Ignores the "
        "engineer bucket, which is not evidence of anything.",
    )
    args = parser.parse_args(argv)

    cases = load_cases()
    if not cases:
        print("no replay cases found.", file=sys.stderr)
        return 2

    report = run_replay(cases)
    print(format_report(report, show_disagreements=args.show_disagreements))

    if report.unscoreable:
        print(
            f"\nFAILED: {report.unscoreable} judgment(s) name something the scenario does "
            "not contain. Fix the case data.",
            file=sys.stderr,
        )
        return 1

    rate = report.expert_agreement_rate

    if args.require_sme and rate is None:
        print(
            "\nFAILED: --require-sme was given and no SME has authored a judgment.",
            file=sys.stderr,
        )
        return 1

    if args.fail_under is not None:
        if rate is None:
            print(
                "\nFAILED: --fail-under needs an expert agreement rate, and there is none "
                "to compute. The engineer bucket is not a substitute.",
                file=sys.stderr,
            )
            return 1
        if rate < args.fail_under:
            sme = report.buckets[Authorship.SME]
            print(
                f"\nFAILED: expert agreement {rate:.1%} over {sme.decided} judgments is "
                f"below {args.fail_under:.1%}.",
                file=sys.stderr,
            )
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
