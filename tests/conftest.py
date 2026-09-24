"""Shared fixtures.

Everything here is session-scoped because it is read-only and expensive. Configuration is
cheap but loaded constantly; the SOP corpus is the opposite — parsing 337 PDF pages and
fitting an SVD takes seconds, and doing it per test module tripled the suite's runtime for
no benefit.

The SOP fixtures skip rather than fail when the PDFs are absent, so the unit suite does
not require a 5.5 MB download. `scripts/fetch_sop_documents.py` gets them.
"""

from __future__ import annotations

import pytest

from tankerline.config.parameters import OpsParameters
from tankerline.config.rules import RuleSet
from tankerline.domain.provenance import SourceCatalog

SOP_SOURCES = ("CA_CISRM_2026", "NWCG_PMS_505_2025")


@pytest.fixture(scope="session")
def params() -> OpsParameters:
    return OpsParameters.load()


@pytest.fixture(scope="session")
def ruleset() -> RuleSet:
    return RuleSet.load()


@pytest.fixture(scope="session")
def catalog() -> SourceCatalog:
    return SourceCatalog.load()


# ------------------------------------------------------------------ SOP corpus


@pytest.fixture(scope="session")
def sop_pages():
    """Every page of both SOP documents, parsed once for the whole suite."""
    from tankerline.sop.document import MissingDocumentError, read_pages

    try:
        return tuple(page for source in SOP_SOURCES for page in read_pages(source))
    except MissingDocumentError as error:
        pytest.skip(str(error))


@pytest.fixture(scope="session")
def cisrm_pages(sop_pages):
    return tuple(page for page in sop_pages if page.source_id == "CA_CISRM_2026")


@pytest.fixture(scope="session")
def pms505_pages(sop_pages):
    return tuple(page for page in sop_pages if page.source_id == "NWCG_PMS_505_2025")


@pytest.fixture(scope="session")
def sop_chunks(sop_pages):
    from tankerline.sop.chunking import chunk_document

    return chunk_document(sop_pages)


@pytest.fixture(scope="session")
def sop_indexes(sop_chunks):
    """One retriever per mode, each built once.

    Comparing modes is a first-class part of the Phase 2 evidence, and each construction
    fits its own SVD — so they are built here rather than per test.
    """
    from tankerline.sop.retrieve import RetrievalMode, SopRetriever

    shared = SopRetriever(chunks=sop_chunks)
    # with_mode shares the built index, so the SVD is fitted exactly once.
    return {mode: shared.with_mode(mode) for mode in RetrievalMode}


@pytest.fixture(scope="session")
def sop_questions():
    from tankerline.sop.evaluate import load_questions

    return load_questions()
