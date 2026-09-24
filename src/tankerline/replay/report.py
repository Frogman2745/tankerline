"""Render a replay report as text a human will read and quote.

The formatting decision that matters: when no expert has judged anything, this prints the
words "not yet measured" where a percentage would go. It does not print 0%, it does not
print n/a in a table of otherwise-real numbers, and it does not quietly show the engineer's
bucket under a heading that says expert. Someone skimming the README should not be able to
come away thinking the system has been validated against operational judgment when it has
not been.
"""

from __future__ import annotations

from tankerline.replay.score import Authorship, Bucket, Outcome, ReplayReport

NOT_MEASURED = "not yet measured"

#: What each bucket actually tells you. Printed next to the number, every time, so the
#: number is never quotable without its caveat.
MEANING = {
    Authorship.SME: "agreement with operational judgment",
    Authorship.ENGINEER: "harness only -- written by the codebase author, who is not an SME",
}


def _rate(bucket: Bucket) -> str:
    rate = bucket.agreement_rate
    if rate is None:
        return NOT_MEASURED
    return f"{rate:.1%}  ({bucket.agreed}/{bucket.decided})"


def format_report(report: ReplayReport, show_disagreements: int = 20) -> str:
    lines: list[str] = []
    lines.append("Expert replay eval")
    lines.append("=" * 66)
    lines.append(f"cases replayed: {report.case_count}")
    lines.append("")

    for author in (Authorship.SME, Authorship.ENGINEER):
        bucket = report.buckets.get(author)
        judged = len(bucket.scored) if bucket else 0
        lines.append(f"{author.value:<9} {judged:>3} judgments    {MEANING[author]}")
        if bucket is None or not bucket.scored:
            lines.append(f"{'':<9} {NOT_MEASURED}")
        else:
            lines.append(f"{'':<9} agreement {_rate(bucket)}")
            if bucket.unscoreable:
                lines.append(
                    f"{'':<9} {bucket.unscoreable} unscoreable "
                    "(the case names something the scenario does not contain)"
                )
        lines.append("")

    lines.append("-" * 66)
    rate = report.expert_agreement_rate
    if rate is None:
        lines.append("HEADLINE: expert agreement is NOT YET MEASURED.")
        lines.append("No subject matter expert has authored a judgment in this set. The")
        lines.append("engineer-authored cases above exercise the harness; they are not")
        lines.append("evidence that the system agrees with a qualified dispatcher.")
    else:
        sme = report.buckets[Authorship.SME]
        lines.append(f"HEADLINE: expert agreement {rate:.1%} over {sme.decided} judgments.")

    disagreements = [
        s
        for bucket in report.buckets.values()
        for s in bucket.scored
        if s.outcome is not Outcome.AGREED
    ]
    if disagreements:
        lines.append("")
        lines.append(f"Disagreements and broken cases ({len(disagreements)}):")
        for scored in disagreements[:show_disagreements]:
            judgment = scored.judgment
            lines.append("")
            lines.append(
                f"  [{scored.outcome.value}] {scored.case_id} / {judgment.kind.value} "
                f"({judgment.author.value})"
            )
            lines.append(f"    expected: {judgment.rationale}")
            lines.append(f"    observed: {scored.observed}")
        if len(disagreements) > show_disagreements:
            lines.append("")
            lines.append(f"  ... and {len(disagreements) - show_disagreements} more")

    return "\n".join(lines)
