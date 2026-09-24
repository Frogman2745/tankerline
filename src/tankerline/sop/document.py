"""Reading SOP documents, and getting the page numbers right.

The page number matters more here than anywhere else in the project. Every citation
Tankerline emits points at a page, and a citation that points at the wrong page is worse
than no citation: it looks checkable, so nobody checks it.

PDF page indices are not printed page numbers. In the 2026 CISRM the front matter shifts
everything by two, so the supervision chart sits on PDF page 91 and prints "89". The
subject-matter expert's citations are to *printed* pages, and so are Tankerline's, which
means the offset has to be recovered from the document rather than assumed.

It is recovered by reading the number the page prints in its own running header, not by
computing a constant offset from one sample. Documents insert unnumbered pages, restart
numbering at appendices, and generally refuse to be arithmetic.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

DATA_ROOT = Path(__file__).resolve().parents[3] / "data" / "sop"

#: Known documents, keyed by the source_id in data/sources/catalog.yaml.
DOCUMENTS: dict[str, str] = {
    "CA_CISRM_2026": "CA_CISRM_2026.pdf",
    "NWCG_PMS_505_2025": "NWCG_PMS_505_2025.pdf",
}

#: Running-header formats, tried in order. Each document states its page number its own
#: way, so this is a list of observed formats rather than one clever pattern.
HEADER_PATTERNS = (
    # PMS 505: "NWCG Standards for Aerial Supervision 36 of 130"
    re.compile(r"\b(\d{1,3})\s+of\s+\d{1,3}\s*$"),
    # CISRM: "2026 CALIFORNIA INTERAGENCY STANDARDS FOR RESOURCE MOBILIZA TION  89"
    re.compile(r"(?:STANDARDS|MOBILIZA\s*TION)[^\n]*?(\d{1,3})\s*$", re.IGNORECASE),
)

#: Fallback: a line that is nothing but a number.
BARE_PAGE = re.compile(r"^\s*(\d{1,3})\s*$")


class MissingDocumentError(FileNotFoundError):
    """The SOP PDF has not been fetched."""


@dataclass(frozen=True, slots=True)
class Page:
    """One page of a source document."""

    source_id: str
    pdf_page: int
    #: The number the page prints on itself. ``None`` when it prints none, which is
    #: normal for covers and section dividers.
    printed_page: int | None
    text: str

    @property
    def citation_page(self) -> str:
        """What a citation should say.

        Falls back to the PDF index, clearly labelled, rather than inventing a printed
        number that the reader would not find on the page.
        """
        return str(self.printed_page) if self.printed_page is not None else f"pdf:{self.pdf_page}"

    @property
    def has_printed_number(self) -> bool:
        return self.printed_page is not None


def document_path(source_id: str, root: Path | None = None) -> Path:
    if source_id not in DOCUMENTS:
        raise KeyError(f"unknown SOP document {source_id!r}; known: {sorted(DOCUMENTS)}")
    return (root or DATA_ROOT) / DOCUMENTS[source_id]


def _printed_number(text: str) -> int | None:
    """The page number this page prints on itself, if any."""
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    if not lines:
        return None

    # Running headers sit at the top; footers at the bottom. Check both ends only, so a
    # number in the body cannot be mistaken for the page number.
    for line in lines[:3]:
        for pattern in HEADER_PATTERNS:
            match = pattern.search(line)
            if match:
                return int(match.group(1))

    for line in (*lines[:2], *lines[-2:]):
        match = BARE_PAGE.match(line)
        if match:
            return int(match.group(1))

    return None


def read_pages(source_id: str, root: Path | None = None) -> tuple[Page, ...]:
    """Every page of a document, with its printed number recovered where present."""
    path = document_path(source_id, root)
    if not path.exists():
        raise MissingDocumentError(
            f"{path} is not present. Fetch the public source first:\n"
            "    python scripts/fetch_sop_documents.py\n"
            "The PDFs are public but not committed; the fetch script is the reproducible "
            "bridge."
        )

    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages: list[Page] = []
    for index, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        pages.append(
            Page(
                source_id=source_id,
                pdf_page=index,
                printed_page=_printed_number(text),
                text=text,
            )
        )
    return tuple(pages)


def printed_to_pdf(pages: tuple[Page, ...]) -> dict[int, int]:
    """Map printed page number to PDF index.

    First occurrence wins: some documents repeat a printed number across an insert, and
    the first is the one a reader would find.
    """
    mapping: dict[int, int] = {}
    for page in pages:
        if page.printed_page is not None and page.printed_page not in mapping:
            mapping[page.printed_page] = page.pdf_page
    return mapping


def find_page(pages: tuple[Page, ...], printed_page: int) -> Page | None:
    for page in pages:
        if page.printed_page == printed_page:
            return page
    return None


def coverage(pages: tuple[Page, ...]) -> float:
    """Fraction of pages whose printed number was recovered.

    Reported rather than asserted: covers and dividers legitimately print nothing, so
    perfect coverage would itself be suspicious.
    """
    if not pages:
        return 0.0
    return sum(1 for page in pages if page.has_printed_number) / len(pages)
