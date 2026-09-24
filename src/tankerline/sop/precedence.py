"""Jurisdiction precedence between public sources, loaded as data.

When a California supplement and a national standard both address a subject, the
supplement governs inside California. A lexical retriever knows nothing about that: it
ranks by wording, so the national standard sometimes outranks the document that actually
applies. Two of the citation eval's three failures were exactly this.

The correction is a stable demotion, never an exclusion. A yielding source keeps its
relative order and moves below the governing source, so a question the national standard
genuinely answers still returns it -- one rank lower rather than not at all. That
distinction is the whole safety argument for doing this at retrieval time: reordering can
cost a rank, whereas filtering can lose the answer.

The rule lives in ``config/source_precedence.yaml`` because an SME should be able to read
it, disagree with it, and add an exception without opening a Python file.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path

import yaml

DEFAULT_PRECEDENCE_PATH = Path("config") / "source_precedence.yaml"


@dataclass(frozen=True)
class PrecedenceRule:
    """One source governs; the listed others are ranked below it."""

    rule_id: str
    governs: str
    yields_to: frozenset[str]
    jurisdiction: str
    enabled: bool = True

    def applies_to(self, source_id: str) -> bool:
        return source_id in self.yields_to


@dataclass(frozen=True)
class SourcePrecedence:
    """The loaded precedence rules, and the one operation they support."""

    rules: tuple[PrecedenceRule, ...] = ()

    @property
    def active(self) -> tuple[PrecedenceRule, ...]:
        return tuple(rule for rule in self.rules if rule.enabled)

    @property
    def demoted_sources(self) -> frozenset[str]:
        """Every source that yields to some governing source."""
        return frozenset(source for rule in self.active for source in rule.yields_to)

    def reorder(self, items: list, source_of) -> list:
        """Stable partition: governing sources first, yielding sources after.

        ``source_of`` maps an item to its source id, so this works on retrieval hits
        without importing them. Nothing is dropped and relative order is preserved inside
        each group, which makes the operation a pure reordering -- the property the tests
        assert, and the reason this cannot lose a correct answer outright.
        """
        demoted = self.demoted_sources
        if not demoted:
            return list(items)
        governing = [item for item in items if source_of(item) not in demoted]
        yielding = [item for item in items if source_of(item) in demoted]
        return governing + yielding

    @classmethod
    def load(cls, path: Path | None = None) -> SourcePrecedence:
        from tankerline.paths import resource_root

        resolved = path or (resource_root() / DEFAULT_PRECEDENCE_PATH)
        raw = yaml.safe_load(resolved.read_text(encoding="utf-8")) or {}

        rules = tuple(
            PrecedenceRule(
                rule_id=entry["rule_id"],
                governs=entry["governs"],
                yields_to=frozenset(entry.get("yields_to", ())),
                jurisdiction=entry.get("jurisdiction", "unspecified"),
                enabled=bool(entry.get("enabled", True)),
            )
            for entry in raw.get("rules", ())
        )
        return cls(rules=rules)

    @classmethod
    def disabled(cls) -> SourcePrecedence:
        """No precedence at all. What the eval compares against."""
        return cls(rules=())


@cache
def default_precedence() -> SourcePrecedence:
    return SourcePrecedence.load()
