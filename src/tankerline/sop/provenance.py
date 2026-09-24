"""Checking citations against the documents they cite.

A citation is a promise that a claim appears somewhere specific. Nothing in a codebase
normally keeps that promise honest: page numbers are transcribed once, the source is
revised, and the citation quietly becomes a lie that still looks authoritative.

This module makes the promise mechanical. Every supervision rule carries the phrases from
the primary source that justify it, and those phrases are checked against the real PDF at
the page the rule cites. A rule that drifts from its source fails a test rather than
shipping a confident, wrong citation.

Matching has to survive PDF text extraction, which is hostile: it inserts line breaks
mid-word, hyphenates across lines, turns quotation marks into replacement characters, and
splits words at random ("MOBILIZA TION"). Normalisation therefore strips everything except
letters, digits and single spaces before comparing — aggressive on formatting, but it never
alters a word.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from tankerline.sop.document import Page, read_pages


def normalise(text: str) -> str:
    """Collapse PDF extraction artefacts without changing any word.

    De-hyphenates across line breaks, folds all whitespace to single spaces, drops
    punctuation, and lowercases.
    """
    text = re.sub(r"-\s*\n\s*", "", text)
    text = re.sub(r"[^A-Za-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip().casefold()


def _despaced(text: str) -> str:
    """Normalised text with spaces removed.

    A last resort for words the extractor split mid-token, such as "MOBILIZA TION" or
    "require- ments". Comparing without spaces would be too permissive as a first pass,
    so it is only tried after the spaced comparison fails.
    """
    return normalise(text).replace(" ", "")


def parse_page_range(page: str) -> tuple[int, ...]:
    """Turn a citation's page field into the printed pages it covers.

    Accepts "89", "89-90" and "89, 91". Returns empty for anything else, including the
    ``pdf:N`` form, which is deliberately not treated as a printed-page citation.
    """
    pages: list[int] = []
    for part in re.split(r"[,;]", page):
        part = part.strip()
        if not part:
            continue
        span = re.fullmatch(r"(\d{1,3})\s*[-–]\s*(\d{1,3})", part)
        if span:
            start, end = int(span.group(1)), int(span.group(2))
            if start <= end:
                pages.extend(range(start, end + 1))
            continue
        single = re.fullmatch(r"\d{1,3}", part)
        if single:
            pages.append(int(part))
    return tuple(pages)


@dataclass(frozen=True, slots=True)
class AnchorCheck:
    """Whether one phrase was found where its citation says it is."""

    rule_id: str
    phrase: str
    source_id: str
    cited_pages: tuple[int, ...]
    found_on: int | None
    #: Pages the phrase appears on elsewhere in the document, when the cited page missed.
    found_elsewhere: tuple[int, ...] = ()

    @property
    def ok(self) -> bool:
        return self.found_on is not None

    def describe(self) -> str:
        if self.ok:
            return f"{self.rule_id}: {self.phrase!r} found on printed page {self.found_on}"
        cited = "-".join(str(p) for p in (self.cited_pages[:1] + self.cited_pages[-1:]))
        if self.found_elsewhere:
            return (
                f"{self.rule_id}: {self.phrase!r} is NOT on cited page(s) {cited}, but does "
                f"appear on {list(self.found_elsewhere)} — the citation looks stale"
            )
        return (
            f"{self.rule_id}: {self.phrase!r} does not appear on cited page(s) {cited}, "
            "nor anywhere else in the document"
        )


def phrase_on_page(phrase: str, page: Page) -> bool:
    """Whether ``phrase`` appears on ``page``, tolerating extraction damage."""
    target, haystack = normalise(phrase), normalise(page.text)
    if target and target in haystack:
        return True
    squeezed = _despaced(phrase)
    return bool(squeezed) and squeezed in _despaced(page.text)


def pages_containing(phrase: str, pages: tuple[Page, ...]) -> tuple[int, ...]:
    """Every printed page the phrase appears on."""
    return tuple(
        page.printed_page
        for page in pages
        if page.printed_page is not None and phrase_on_page(phrase, page)
    )


def check_rule_anchors(rules, documents: dict[str, tuple[Page, ...]]) -> tuple[AnchorCheck, ...]:
    """Verify every rule's anchor phrases against its cited pages."""
    checks: list[AnchorCheck] = []

    for rule in rules:
        if not rule.source_anchors:
            continue
        pages = documents.get(rule.citation.source_id)
        if pages is None:
            continue

        cited = parse_page_range(rule.citation.page)
        cited_pages = [p for p in pages if p.printed_page in cited]

        for phrase in rule.source_anchors:
            found_on = next(
                (page.printed_page for page in cited_pages if phrase_on_page(phrase, page)),
                None,
            )
            checks.append(
                AnchorCheck(
                    rule_id=rule.rule_id,
                    phrase=phrase,
                    source_id=rule.citation.source_id,
                    cited_pages=cited,
                    found_on=found_on,
                    found_elsewhere=() if found_on else pages_containing(phrase, pages),
                )
            )

    return tuple(checks)


def load_documents(source_ids: tuple[str, ...]) -> dict[str, tuple[Page, ...]]:
    return {source_id: read_pages(source_id) for source_id in source_ids}
