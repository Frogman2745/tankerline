"""SOP retrieval and citation accuracy.

Two things are under test, and only one of them is about retrieval quality.

The first is that **the labels themselves are correct**: every question's support anchor
must actually appear on the page the subject-matter expert said answers it. Labels checked
against the primary source are worth something; labels checked against nothing are a
measurement of the measurer.

The second is that retrieval clears a floor, and that the *default* retriever is the one
the eval says is best. Phase 2 was specified as a hybrid, the hybrid measured worse than
BM25 alone, and the default follows the measurement rather than the specification.
"""

from __future__ import annotations

import pytest

from tankerline.sop.chunking import chunk_document, chunk_page, clean_page_text
from tankerline.sop.document import MissingDocumentError, find_page, read_pages
from tankerline.sop.evaluate import load_questions, run_citation_eval
from tankerline.sop.index import HybridIndex, reciprocal_rank_fusion, tokenize
from tankerline.sop.provenance import phrase_on_page
from tankerline.sop.retrieve import RetrievalMode, SopRetriever

SOURCES = ("CA_CISRM_2026", "NWCG_PMS_505_2025")

#: Floors, not targets. Set below measured values so ordinary drift does not fail the
#: suite, but a real regression does.
MIN_PAGE_ACCURACY_AT_5 = 0.80
MIN_MRR = 0.65
MIN_SUPPORT_AT_5 = 0.85


@pytest.fixture(scope="module")
def pages():
    try:
        return tuple(page for source in SOURCES for page in read_pages(source))
    except MissingDocumentError as error:
        pytest.skip(str(error))


@pytest.fixture(scope="module")
def chunks(pages):
    return chunk_document(pages)


@pytest.fixture(scope="module")
def questions():
    return load_questions()


@pytest.fixture(scope="module")
def retriever(chunks):
    return SopRetriever(chunks=chunks)


# ------------------------------------------------------------------ chunking


def test_a_chunk_never_spans_a_page(pages) -> None:
    """The rule that makes a citation honest.

    A chunk covering pages 89 and 90 cannot truthfully cite either one.
    """
    for page in pages[:40]:
        for chunk in chunk_page(page):
            assert chunk.pdf_page == page.pdf_page
            assert chunk.printed_page == page.printed_page


def test_running_headers_are_stripped(pages) -> None:
    """Left in, the document title would match every query mentioning the document."""
    chart = find_page(pages, 89)
    cleaned = clean_page_text(chart.text)
    assert "CALIFORNIA INTERAGENCY STANDARDS" not in cleaned
    assert "Airtanker not IA rated" in cleaned


def test_hyphenation_across_line_breaks_is_repaired(pages) -> None:
    chart = find_page(pages, 89)
    cleaned = clean_page_text(chart.text)
    assert "require- ments" not in cleaned and "require-\nments" not in cleaned


def test_chunks_carry_a_usable_citation(chunks) -> None:
    assert chunks
    for chunk in chunks[:200]:
        citation = chunk.citation()
        assert citation.startswith(("CA_CISRM_2026 p.", "NWCG_PMS_505_2025 p."))
        assert chunk.word_count > 0


def test_the_corpus_is_substantial(chunks) -> None:
    assert len(chunks) > 800, f"only {len(chunks)} chunks; retrieval would be trivial"


# ------------------------------------------------------------------ the labels


def test_every_question_anchor_is_really_on_its_expected_page(questions, pages) -> None:
    """The labels are checked against the primary source, not merely asserted.

    The expected pages come from the SME's page map, recorded before any retrieval code
    existed. This confirms the phrase each question asks about genuinely appears there.
    """
    problems: list[str] = []
    for question in questions:
        found = any(
            phrase_on_page(question.support_anchor, page)
            for page in pages
            if page.source_id == question.source_id and page.printed_page in question.pages
        )
        if not found:
            problems.append(
                f"{question.id}: {question.support_anchor!r} is not on "
                f"{question.source_id} p.{question.pages}"
            )
    assert not problems, "labels disagree with the source:\n  " + "\n  ".join(problems)


def test_the_question_set_is_substantial(questions) -> None:
    assert len(questions) >= 20


def test_questions_cover_both_documents(questions) -> None:
    assert {q.source_id for q in questions} == set(SOURCES)


def test_question_ids_are_unique(questions) -> None:
    ids = [q.id for q in questions]
    assert len(ids) == len(set(ids))


def test_the_authorship_and_label_provenance_is_recorded() -> None:
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "evals" / "data" / "sop_questions.jsonl"
    first = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert "_comment" in first
    assert "INDEPENDENT GROUND TRUTH" in first["_comment"]


# ------------------------------------------------------------------ retrieval quality


def test_default_retrieval_clears_its_floors(retriever, questions) -> None:
    report = run_citation_eval(retriever, questions)
    assert report.page_accuracy_at(5) >= MIN_PAGE_ACCURACY_AT_5
    assert report.mrr >= MIN_MRR
    assert report.nothing_retrieved == 0


def test_retrieved_passages_actually_support_the_citation(retriever, questions) -> None:
    """Landing on the right page with unsupporting text is the subtler failure.

    The citation looks checkable -- the page number is right -- while the passage does not
    say the thing.
    """
    report = run_citation_eval(retriever, questions)
    assert report.support_at(5) >= MIN_SUPPORT_AT_5


def test_the_default_retriever_is_the_one_that_measures_best(chunks, questions) -> None:
    """The default follows the eval, not the architecture diagram.

    Phase 2 was specified as a hybrid. The hybrid measured worse than BM25 alone, because
    RRF weights a weak dense ranking equally with a strong lexical one. Shipping the
    hybrid anyway would ship a measured regression.
    """
    scores = {
        mode: run_citation_eval(SopRetriever(chunks=chunks, mode=mode), questions).mrr
        for mode in RetrievalMode
    }
    best = max(scores, key=scores.__getitem__)
    assert SopRetriever(chunks=chunks).mode is best, (
        f"the default is not the best-measuring retriever: {scores}"
    )


def test_the_dense_index_is_weaker_than_bm25_here(chunks, questions) -> None:
    """Pins the finding that justifies the default.

    If a real embedder ever makes this fail, that is the signal to revisit the default --
    by re-running the eval rather than assuming.
    """
    bm25 = run_citation_eval(SopRetriever(chunks=chunks, mode=RetrievalMode.BM25), questions)
    dense = run_citation_eval(SopRetriever(chunks=chunks, mode=RetrievalMode.DENSE), questions)
    assert bm25.mrr > dense.mrr


# ------------------------------------------------------------------ mechanics


def test_retrieval_is_deterministic(retriever) -> None:
    """Ties broken by index, so the same query always cites the same page."""
    first = [hit.chunk.chunk_id for hit in retriever.search("VLAT reload base", limit=8)]
    second = [hit.chunk.chunk_id for hit in retriever.search("VLAT reload base", limit=8)]
    assert first == second


def test_citations_are_deduplicated(retriever) -> None:
    citations = retriever.citations("aerial supervision requirements", limit=3)
    assert len(citations) == len(set(citations))
    assert all(" p." in citation for citation in citations)


def test_an_unanswerable_query_returns_nothing_rather_than_noise(retriever) -> None:
    """BM25 scores of zero are dropped, so an off-topic query cites nothing.

    Citing an arbitrary page for a question the corpus cannot answer is worse than
    admitting there is no answer.
    """
    assert retriever.search("chartreuse bicycle quarterly dividend", limit=5) == []


def test_tokenizer_drops_stopwords() -> None:
    tokens = tokenize("What is the supervision required for a VLAT?")
    assert "vlat" in tokens
    assert "the" not in tokens and "is" not in tokens


def test_rrf_prefers_passages_both_retrievers_agree_on(chunks) -> None:
    index = HybridIndex(chunks)
    lexical = index.bm25.search("VLAT endorsed lead", 10)
    semantic = index.dense.search("VLAT endorsed lead", 10)
    fused = reciprocal_rank_fusion([lexical, semantic], limit=5)

    assert fused
    agreed = {h.chunk.chunk_id for h in lexical[:5]} & {h.chunk.chunk_id for h in semantic[:5]}
    if agreed:
        assert fused[0].chunk.chunk_id in agreed
        assert "+" in fused[0].retriever


def test_empty_query_retrieves_nothing(retriever) -> None:
    assert retriever.search("", limit=5) == []
