"""Render a replay report as text a human will read and quote.

The formatting decision that matters: when no expert has judged anything, this prints the
words "not yet measured" where a percentage would go. It does not print 0%, it does not
print n/a in a table of otherwise-real numbers, and it does not quietly show the engineer's
bucket under a heading that says expert. Someone skimming the README should not be able to
come away thinking the system has been validated against operational judgment when it has
not been.
"""

from __future__ import annotations

from tankerline.replay.case import PENDING_SME_ADOPTION_JUDGMENTS
from tankerline.replay.score import Authorship, Bucket, Outcome, ReplayReport

NOT_MEASURED = "not yet measured"

#: What each bucket actually tells you. Printed next to the number, every time, so the
#: number is never quotable without its caveat.
MEANING = {
    Authorship.SME: "agreement with operational judgment",
    Authorship.ENGINEER: "harness only -- written by the codebase author, who is not an SME",
    Authorship.SME_VIA_ASSISTANT: (
        "SME_REVIEWED_ASSISTED_JUDGMENTS -- expert APPROVED an assistant's wording rather "
        "than writing it; weaker evidence than SME and deliberately not counted in the "
        "headline"
    ),
}


#: Below this many distinct scenarios, results print as counts and no percentage is
#: shown at all. A rate over four judgments on one scenario carries a precision the
#: sample cannot support, and "75%" invites comparison with the retrieval and parsing
#: figures, which come from twenty-odd independent items. Counts do not invite that.
MIN_SCENARIOS_FOR_A_PERCENTAGE = 10


def _tally(bucket: Bucket, scenarios: int) -> str:
    """Counts always. A percentage only once the sample can carry one."""
    if not bucket.decided:
        return NOT_MEASURED

    tally = (
        f"agrees on {bucket.agreed} of {bucket.decided} judgments, "
        f"{scenarios} scenario{'s' if scenarios != 1 else ''}"
    )
    if scenarios < MIN_SCENARIOS_FOR_A_PERCENTAGE:
        return tally
    rate = bucket.agreement_rate
    assert rate is not None  # decided > 0
    return f"{tally}  ({rate:.1%})"


def _scenarios_for(bucket: Bucket) -> int:
    """Distinct cases this bucket drew judgments from.

    The sample size that matters is scenarios, not judgments. Ten judgments about one
    fire is one observation with ten opinions attached.
    """
    return len({scored.case_id for scored in bucket.scored})


def format_report(report: ReplayReport, show_disagreements: int = 20) -> str:
    lines: list[str] = []
    lines.append("Expert replay eval")
    lines.append("=" * 66)
    lines.append(f"cases replayed: {report.case_count}")
    lines.append("")

    # EVERY authorship value, not a hardcoded pair.
    #
    # This was `(Authorship.SME, Authorship.ENGINEER)`, and when SME_VIA_ASSISTANT was added
    # the first assisted case loaded correctly, scored correctly, and then did not appear in
    # the report at all. A bucket the report cannot print is a measurement nobody sees, and
    # the omission looked exactly like "no such judgments exist".
    for author in Authorship:
        bucket = report.buckets.get(author)
        judged = len(bucket.scored) if bucket else 0
        lines.append(f"{author.value:<9} {judged:>3} judgments    {MEANING[author]}")
        if bucket is None or not bucket.scored:
            lines.append(f"{'':<9} {NOT_MEASURED}")
        else:
            lines.append(f"{'':<9} {_tally(bucket, _scenarios_for(bucket))}")
            if bucket.unscoreable:
                lines.append(
                    f"{'':<9} {bucket.unscoreable} unscoreable "
                    "(the case names something the scenario does not contain)"
                )
            if bucket.scope_ambiguous:
                lines.append(
                    f"{'':<9} {bucket.scope_ambiguous} excluded as SCOPE AMBIGUOUS "
                    "(two readings, awaiting the expert -- listed below)"
                )
        lines.append("")

    lines.append("-" * 66)
    assisted = report.buckets.get(Authorship.SME_VIA_ASSISTANT)
    if assisted and assisted.scored:
        categories = sorted({s.judgment.metric_category for s in assisted.scored})
        lines.append(f"{' + '.join(categories)}: {_tally(assisted, _scenarios_for(assisted))}.")
        lines.append("Wording an assistant drafted. Reported here and deliberately excluded")
        lines.append("from the headline below: approving a fluent sentence is weaker evidence")
        lines.append("than writing one unprompted, and a draft nobody has adopted yet is")
        lines.append("weaker still.")
        pending = [
            s
            for s in assisted.scored
            if s.judgment.metric_category == PENDING_SME_ADOPTION_JUDGMENTS
        ]
        if pending:
            lines.append(
                f"  {len(pending)} of these are PENDING SME ADOPTION -- drafted in the "
                "expert's voice"
            )
            lines.append("  and not yet confirmed by them. Read them as proposals.")
        lines.append("")

    rate = report.expert_agreement_rate
    if rate is None:
        lines.append("HEADLINE: expert agreement is NOT YET MEASURED.")
        lines.append("No subject matter expert has authored a judgment in this set. The")
        lines.append("engineer-authored cases above exercise the harness; they are not")
        lines.append("evidence that the system agrees with a qualified dispatcher.")
    else:
        sme = report.buckets[Authorship.SME]
        scenarios = _scenarios_for(sme)
        lines.append(f"HEADLINE: expert {_tally(sme, scenarios)}.")
        if scenarios < MIN_SCENARIOS_FOR_A_PERCENTAGE:
            lines.append(
                f"No percentage is shown: {scenarios} scenario"
                f"{'s' if scenarios != 1 else ''} is a start, not a result. "
                f"Counts until there are {MIN_SCENARIOS_FOR_A_PERCENTAGE}."
            )

    # SCOPE_AMBIGUOUS is NOT a disagreement and gets its own section. It used to fall into
    # this list, because the filter was "anything that is not AGREED" -- which printed an
    # open question under a heading that calls it a disagreement, the one reading of it that
    # is definitely wrong.
    disagreements = [
        s
        for bucket in report.buckets.values()
        for s in bucket.scored
        if s.outcome not in (Outcome.AGREED, Outcome.SCOPE_AMBIGUOUS)
    ]
    ambiguous = [
        s
        for bucket in report.buckets.values()
        for s in bucket.scored
        if s.outcome is Outcome.SCOPE_AMBIGUOUS
    ]
    if ambiguous:
        lines.append("")
        lines.append(f"Unresolved, awaiting the expert ({len(ambiguous)}):")
        lines.append("Counted as neither agreement nor disagreement. Each of these has two")
        lines.append("defensible readings, and choosing one would invent the intent.")
        for scored in ambiguous:
            judgment = scored.judgment
            lines.append("")
            lines.append(
                f"  [{scored.outcome.value}] {scored.case_id} / {judgment.kind.value} "
                f"({judgment.author.value})"
            )
            lines.append(f"    judgment: {judgment.rationale}")
            lines.append(f"    both ways: {scored.observed}")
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
