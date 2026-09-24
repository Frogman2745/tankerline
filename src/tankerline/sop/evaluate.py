"""Measuring citation accuracy.

Retrieval evals usually measure whether the right passage was found. That is necessary and
not sufficient here, because Tankerline's output is a *citation*: an answer that tells a
dispatcher which page of the CISRM says so. Two things can go wrong, and they are
different failures.

**Landing on the wrong page** produces a citation that sends the reader somewhere the
claim is not. Measured as page accuracy and MRR.

**Landing on the right page with a passage that does not support the claim** is subtler
and worse. The citation checks out at a glance -- the page number is right -- but the
retrieved text does not actually say the thing. Measured separately as *support*: a
labelled phrase that must appear in a retrieved passage.

A system can score well on the first and badly on the second, which is exactly the failure
mode that makes retrieval-with-citations feel trustworthy when it isn't. So they are never
combined into one number.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from tankerline.sop.index import Hit
from tankerline.sop.provenance import phrase_on_page

DEFAULT_QUESTIONS = Path(__file__).resolve().parents[3] / "evals" / "data" / "sop_questions.jsonl"


@dataclass(frozen=True, slots=True)
class LabeledQuestion:
    """One question and the page the SME says answers it."""

    id: str
    question: str
    source_id: str
    pages: tuple[int, ...]
    support_anchor: str
    category: str = "uncategorised"


def load_questions(path: Path | None = None) -> tuple[LabeledQuestion, ...]:
    target = path or DEFAULT_QUESTIONS
    questions: list[LabeledQuestion] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        entry = json.loads(line)
        if "_comment" in entry:
            continue
        questions.append(
            LabeledQuestion(
                id=entry["id"],
                question=entry["question"],
                source_id=entry["source_id"],
                pages=tuple(entry["pages"]),
                support_anchor=entry["support_anchor"],
                category=entry.get("category", "uncategorised"),
            )
        )
    return tuple(questions)


class _TextHolder:
    """Adapts a chunk's text to the page interface ``phrase_on_page`` expects."""

    __slots__ = ("text",)

    def __init__(self, text: str) -> None:
        self.text = text


@dataclass(frozen=True, slots=True)
class QuestionOutcome:
    """What retrieval produced for one question."""

    question: LabeledQuestion
    hits: tuple[Hit, ...]

    def _page_of(self, hit: Hit) -> int | None:
        return hit.chunk.printed_page if hit.chunk.source_id == self.question.source_id else None

    @property
    def top_page_correct(self) -> bool:
        return bool(self.hits) and self._page_of(self.hits[0]) in self.question.pages

    def page_hit_at(self, k: int) -> bool:
        return any(self._page_of(hit) in self.question.pages for hit in self.hits[:k])

    def supported_at(self, k: int) -> bool:
        """Whether a top-k passage actually contains the phrase it would be cited for."""
        return any(
            phrase_on_page(self.question.support_anchor, _TextHolder(hit.chunk.text))
            for hit in self.hits[:k]
        )

    @property
    def reciprocal_rank(self) -> float:
        for position, hit in enumerate(self.hits, start=1):
            if self._page_of(hit) in self.question.pages:
                return 1.0 / position
        return 0.0

    @property
    def wrong_document(self) -> bool:
        """Top result came from a different document entirely."""
        return bool(self.hits) and self.hits[0].chunk.source_id != self.question.source_id

    @property
    def cited(self) -> str:
        return self.hits[0].citation() if self.hits else "(nothing retrieved)"


@dataclass
class CitationReport:
    outcomes: list[QuestionOutcome] = field(default_factory=list)
    retriever: str = ""

    @property
    def total(self) -> int:
        return len(self.outcomes)

    def _rate(self, predicate) -> float:
        return (sum(1 for o in self.outcomes if predicate(o)) / self.total) if self.total else 0.0

    @property
    def page_accuracy_at_1(self) -> float:
        return self._rate(lambda o: o.top_page_correct)

    def page_accuracy_at(self, k: int) -> float:
        return self._rate(lambda o: o.page_hit_at(k))

    def support_at(self, k: int) -> float:
        return self._rate(lambda o: o.supported_at(k))

    @property
    def mrr(self) -> float:
        if not self.total:
            return 0.0
        return sum(o.reciprocal_rank for o in self.outcomes) / self.total

    @property
    def wrong_document_rate(self) -> float:
        return self._rate(lambda o: o.wrong_document)

    @property
    def nothing_retrieved(self) -> int:
        return sum(1 for o in self.outcomes if not o.hits)

    def by_category(self) -> dict[str, tuple[int, int]]:
        hit: Counter = Counter()
        total: Counter = Counter()
        for outcome in self.outcomes:
            total[outcome.question.category] += 1
            if outcome.page_hit_at(5):
                hit[outcome.question.category] += 1
        return {c: (hit[c], total[c]) for c in sorted(total)}

    def failures(self, k: int = 5) -> list[QuestionOutcome]:
        return [o for o in self.outcomes if not o.page_hit_at(k)]


def run_citation_eval(index, questions: tuple[LabeledQuestion, ...], limit: int = 10):
    report = CitationReport(retriever=getattr(index, "name", type(index).__name__))
    for question in questions:
        hits = tuple(index.search(question.question, limit=limit))
        report.outcomes.append(QuestionOutcome(question=question, hits=hits))
    return report


def format_citation_report(report: CitationReport, *, show_failures: int = 8) -> str:
    lines = [
        "SOP retrieval / citation eval",
        f"  questions          : {report.total}",
        "",
        f"  page accuracy @1   : {report.page_accuracy_at_1:.1%}",
        f"  page accuracy @3   : {report.page_accuracy_at(3):.1%}",
        f"  page accuracy @5   : {report.page_accuracy_at(5):.1%}",
        f"  MRR                : {report.mrr:.3f}",
        "",
        f"  support @1         : {report.support_at(1):.1%}"
        "   (retrieved text actually contains the cited claim)",
        f"  support @5         : {report.support_at(5):.1%}",
        "",
        f"  wrong document     : {report.wrong_document_rate:.1%}",
        f"  nothing retrieved  : {report.nothing_retrieved}",
        "",
        "  by category:",
    ]
    for category, (hit, total) in report.by_category().items():
        lines.append(f"    {category:<14} {hit:>2}/{total:<2} ({hit / total:.0%}) @5")

    failures = report.failures()
    if failures:
        lines += ["", f"  missed at 5 ({len(failures)}):"]
        for outcome in failures[:show_failures]:
            expected = ", ".join(str(p) for p in outcome.question.pages)
            lines.append(f"    {outcome.question.id}: {outcome.question.question}")
            lines.append(f"       expected {outcome.question.source_id} p.{expected}")
            lines.append(f"       top hit  {outcome.cited}")

    return "\n".join(lines)
