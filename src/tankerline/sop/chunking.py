"""Splitting SOP documents into retrievable, citable passages.

One rule governs everything here: **a chunk never spans a page boundary.**

That costs some retrieval quality. A requirement split across a page break becomes two
chunks, each holding half the sentence, and neither will match a query as well as the
whole would. It is still the right trade, because a chunk spanning pages 89 and 90 cannot
honestly cite either one. Answering with "CISRM p.89" when half the supporting text is on
p.90 is precisely the kind of citation that looks checkable and isn't.

Within a page, chunks are overlapping windows. The overlap is there so a requirement
sitting on a window boundary still appears intact in one of them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from tankerline.sop.document import Page

#: Target chunk size in words, and how much consecutive chunks share.
CHUNK_WORDS = 120
OVERLAP_WORDS = 40

#: Running headers repeat on every page and match everything, so they are stripped before
#: indexing. Left in, they would make every page look equally relevant to any query
#: mentioning the document's own title.
HEADER_NOISE = (
    re.compile(r"^\s*AIRCRAFT\s+CHAPTER\s+\d+\s*$", re.IGNORECASE),
    re.compile(r"^\s*\d{4}\s+CALIFORNIA INTERAGENCY STANDARDS.*$", re.IGNORECASE),
    re.compile(r"^\s*NWCG Standards for Aerial Supervision\s+\d+\s+of\s+\d+\s*$", re.IGNORECASE),
)


@dataclass(frozen=True, slots=True)
class Chunk:
    """One retrievable passage, and the citation that points at it."""

    chunk_id: str
    source_id: str
    #: The page a citation should name. Printed number where the page has one.
    citation_page: str
    printed_page: int | None
    pdf_page: int
    text: str

    def citation(self) -> str:
        return f"{self.source_id} p.{self.citation_page}"

    @property
    def word_count(self) -> int:
        return len(self.text.split())


def clean_page_text(text: str) -> str:
    """Drop running headers and normalise whitespace, keeping the words intact."""
    kept: list[str] = []
    for line in text.splitlines():
        if any(pattern.match(line) for pattern in HEADER_NOISE):
            continue
        kept.append(line)

    joined = "\n".join(kept)
    # De-hyphenate across line breaks: "require-\nments" is one word.
    joined = re.sub(r"-\s*\n\s*", "", joined)
    return re.sub(r"[ \t]*\n[ \t]*", " ", joined).strip()


def chunk_page(
    page: Page,
    *,
    chunk_words: int = CHUNK_WORDS,
    overlap_words: int = OVERLAP_WORDS,
) -> tuple[Chunk, ...]:
    """Overlapping windows within one page."""
    text = clean_page_text(page.text)
    words = text.split()
    if not words:
        return ()

    step = max(1, chunk_words - overlap_words)
    chunks: list[Chunk] = []

    for start in range(0, len(words), step):
        window = words[start : start + chunk_words]
        # A trailing sliver that the previous window already covered adds nothing.
        if len(window) < overlap_words and chunks:
            break
        chunks.append(
            Chunk(
                chunk_id=f"{page.source_id}:{page.pdf_page}:{start}",
                source_id=page.source_id,
                citation_page=page.citation_page,
                printed_page=page.printed_page,
                pdf_page=page.pdf_page,
                text=" ".join(window),
            )
        )
        if start + chunk_words >= len(words):
            break

    return tuple(chunks)


def chunk_document(
    pages: tuple[Page, ...],
    *,
    chunk_words: int = CHUNK_WORDS,
    overlap_words: int = OVERLAP_WORDS,
) -> tuple[Chunk, ...]:
    chunks: list[Chunk] = []
    for page in pages:
        chunks.extend(chunk_page(page, chunk_words=chunk_words, overlap_words=overlap_words))
    return tuple(chunks)


def chunks_on_page(chunks: tuple[Chunk, ...], source_id: str, printed_page: int):
    return tuple(
        chunk
        for chunk in chunks
        if chunk.source_id == source_id and chunk.printed_page == printed_page
    )
