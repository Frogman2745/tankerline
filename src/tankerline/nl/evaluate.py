"""Measuring how well prose becomes constraints.

Four numbers matter here, and they are not equally important.

**Exact match** is the headline: did the parser produce precisely the constraint set the
label says, no more and no less? Partial credit is available through per-kind precision and
recall, but a plan built from three-quarters of a dispatcher's instruction is not
three-quarters right.

**Hallucinated references** must be zero. This is the one that would matter operationally:
a parser that invents an aircraft identifier produces a constraint nobody asked for. The
grounding layer is supposed to make this structurally impossible, and this metric is how
that claim gets checked rather than assumed.

**Over-extraction on empty inputs** is tracked separately, because it is the failure mode
with the worst consequences. Inventing a constraint from "what's the weather at Ridge?"
silently narrows the solver on the strength of a question.

**Assignment leakage** must be zero and is structurally guaranteed: ``ConstraintKind`` has
no value expressing an assignment. The metric exists so the guarantee is verified rather
than trusted.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from tankerline.domain.constraint import DispatcherConstraint
from tankerline.domain.scenario import Scenario
from tankerline.nl.parser import ConstraintParser, ParseResult
from tankerline.nl.provider import Usage
from tankerline.paths import evals_dir

DEFAULT_LABELS = evals_dir() / "data" / "nl_constraints.jsonl"


@dataclass(frozen=True, slots=True)
class LabeledExample:
    """One dispatcher utterance and the constraints it should produce."""

    id: str
    utterance: str
    category: str
    expected: tuple[dict, ...]
    expect_no_constraints: bool = False
    note: str = ""

    @property
    def is_negative(self) -> bool:
        """Whether the correct answer is 'no constraints at all'."""
        return self.expect_no_constraints or not self.expected


def load_labels(path: Path | None = None) -> tuple[LabeledExample, ...]:
    """Read the labeled set, skipping the authorship comment line."""
    target = path or DEFAULT_LABELS
    examples: list[LabeledExample] = []

    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        entry = json.loads(line)
        if "_comment" in entry:
            continue
        examples.append(
            LabeledExample(
                id=entry["id"],
                utterance=entry["utterance"],
                category=entry.get("category", "uncategorised"),
                expected=tuple(entry.get("expected", ())),
                expect_no_constraints=bool(entry.get("expect_no_constraints", False)),
                note=entry.get("note", ""),
            )
        )
    return tuple(examples)


def _signature(constraint: DispatcherConstraint) -> tuple:
    """A constraint reduced to what the labels assert about it."""
    return (
        constraint.kind.value,
        constraint.strength.value,
        constraint.aircraft_id,
        constraint.incident_id,
        constraint.count,
    )


def _expected_signature(entry: dict) -> tuple:
    return (
        entry["kind"],
        entry.get("strength", "HARD"),
        entry.get("aircraft_id"),
        entry.get("incident_id"),
        entry.get("count"),
    )


@dataclass(frozen=True, slots=True)
class ExampleOutcome:
    """What one example produced."""

    example: LabeledExample
    result: ParseResult
    expected: frozenset
    produced: frozenset

    @property
    def exact_match(self) -> bool:
        return self.expected == self.produced

    @property
    def missed(self) -> frozenset:
        return self.expected - self.produced

    @property
    def spurious(self) -> frozenset:
        return self.produced - self.expected


@dataclass
class EvalReport:
    """Aggregate results."""

    outcomes: list[ExampleOutcome] = field(default_factory=list)
    hallucinated: int = 0
    assignment_leaks: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    provider: str = ""
    model: str = ""

    @property
    def total(self) -> int:
        return len(self.outcomes)

    @property
    def exact_matches(self) -> int:
        return sum(1 for outcome in self.outcomes if outcome.exact_match)

    @property
    def exact_match_rate(self) -> float:
        return self.exact_matches / self.total if self.total else 0.0

    def _counts(self) -> tuple[int, int, int]:
        true_positives = sum(len(o.expected & o.produced) for o in self.outcomes)
        false_positives = sum(len(o.spurious) for o in self.outcomes)
        false_negatives = sum(len(o.missed) for o in self.outcomes)
        return true_positives, false_positives, false_negatives

    @property
    def precision(self) -> float:
        tp, fp, _ = self._counts()
        return tp / (tp + fp) if (tp + fp) else 1.0

    @property
    def recall(self) -> float:
        tp, _, fn = self._counts()
        return tp / (tp + fn) if (tp + fn) else 1.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if (p + r) else 0.0

    @property
    def negative_examples(self) -> list[ExampleOutcome]:
        return [o for o in self.outcomes if o.example.is_negative]

    @property
    def over_extractions(self) -> int:
        """Constraints invented from utterances that should produce none."""
        return sum(len(o.produced) for o in self.negative_examples)

    @property
    def negative_accuracy(self) -> float:
        negatives = self.negative_examples
        if not negatives:
            return 1.0
        return sum(1 for o in negatives if not o.produced) / len(negatives)

    def by_category(self) -> dict[str, tuple[int, int]]:
        matched: Counter = Counter()
        total: Counter = Counter()
        for outcome in self.outcomes:
            total[outcome.example.category] += 1
            if outcome.exact_match:
                matched[outcome.example.category] += 1
        return {category: (matched[category], total[category]) for category in sorted(total)}

    def failures(self) -> list[ExampleOutcome]:
        return [o for o in self.outcomes if not o.exact_match]


def run_eval(
    parser: ConstraintParser,
    scenario: Scenario,
    examples: tuple[LabeledExample, ...],
) -> EvalReport:
    """Run every labeled example through the parser."""
    from tankerline.domain.constraint import ConstraintKind

    known_aircraft = {a.aircraft_id for a in scenario.aircraft}
    known_incidents = {i.incident_id for i in scenario.incidents}
    allowed_kinds = set(ConstraintKind)

    report = EvalReport(provider=parser.provider.name, model=parser.provider.model)

    for example in examples:
        try:
            result = parser.parse(example.utterance, scenario)
        except Exception as error:  # pragma: no cover - provider failure path
            report.errors.append((example.id, str(error)))
            continue

        for constraint in result.constraints:
            if constraint.aircraft_id and constraint.aircraft_id not in known_aircraft:
                report.hallucinated += 1
            if constraint.incident_id and constraint.incident_id not in known_incidents:
                report.hallucinated += 1
            if constraint.kind not in allowed_kinds:  # pragma: no cover - unreachable
                report.assignment_leaks += 1

        report.outcomes.append(
            ExampleOutcome(
                example=example,
                result=result,
                expected=frozenset(_expected_signature(e) for e in example.expected),
                produced=frozenset(_signature(c) for c in result.constraints),
            )
        )
        report.usage = report.usage + result.usage

    return report


def format_report(report: EvalReport, *, show_failures: int = 10) -> str:
    """A human-readable summary."""
    lines = [
        "NL -> constraint parsing eval",
        f"  provider           : {report.provider} ({report.model})",
        f"  examples           : {report.total}",
        "",
        f"  exact match        : {report.exact_matches}/{report.total} "
        f"({report.exact_match_rate:.1%})",
        f"  precision          : {report.precision:.1%}",
        f"  recall             : {report.recall:.1%}",
        f"  F1                 : {report.f1:.1%}",
        "",
        f"  hallucinated refs  : {report.hallucinated}   (must be 0)",
        f"  assignment leaks   : {report.assignment_leaks}   (must be 0)",
        f"  over-extractions   : {report.over_extractions}   (constraints invented from "
        "utterances that should yield none)",
        f"  negative accuracy  : {report.negative_accuracy:.1%}",
    ]

    if report.usage.input_tokens or report.usage.output_tokens:
        lines += [
            "",
            f"  tokens in/out      : {report.usage.input_tokens}/{report.usage.output_tokens}",
        ]

    lines += ["", "  by category:"]
    for category, (matched, total) in report.by_category().items():
        lines.append(f"    {category:<18} {matched:>3}/{total:<3} ({matched / total:.0%})")

    failures = report.failures()
    if failures:
        lines += ["", f"  failures ({len(failures)}):"]
        for outcome in failures[:show_failures]:
            lines.append(f"    {outcome.example.id}: {outcome.example.utterance!r}")
            for signature in sorted(outcome.missed):
                lines.append(f"       missed   {signature}")
            for signature in sorted(outcome.spurious):
                lines.append(f"       spurious {signature}")
        if len(failures) > show_failures:
            lines.append(f"    ... and {len(failures) - show_failures} more")

    if report.errors:
        lines += ["", f"  provider errors ({len(report.errors)}):"]
        for example_id, message in report.errors[:5]:
            lines.append(f"    {example_id}: {message}")

    return "\n".join(lines)
