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

from tankerline.sop.chunking import chunk_page, clean_page_text
from tankerline.sop.document import find_page
from tankerline.sop.evaluate import run_citation_eval
from tankerline.sop.index import reciprocal_rank_fusion, tokenize
from tankerline.sop.provenance import phrase_on_page
from tankerline.sop.retrieve import RetrievalMode, SopRetriever

SOURCES = ("CA_CISRM_2026", "NWCG_PMS_505_2025")

#: Floors, not targets. Set below measured values so ordinary drift does not fail the
#: suite, but a real regression does.
MIN_PAGE_ACCURACY_AT_5 = 0.90
MIN_MRR = 0.80
MIN_SUPPORT_AT_5 = 0.90


# ------------------------------------------------------------------ chunking


def test_a_chunk_never_spans_a_page(sop_pages) -> None:
    """The rule that makes a citation honest.

    A chunk covering pages 89 and 90 cannot truthfully cite either one.
    """
    for page in sop_pages[:40]:
        for chunk in chunk_page(page):
            assert chunk.pdf_page == page.pdf_page
            assert chunk.printed_page == page.printed_page


def test_running_headers_are_stripped(sop_pages) -> None:
    """Left in, the document title would match every query mentioning the document."""
    chart = find_page(sop_pages, 89)
    cleaned = clean_page_text(chart.text)
    assert "CALIFORNIA INTERAGENCY STANDARDS" not in cleaned
    assert "Airtanker not IA rated" in cleaned


def test_hyphenation_across_line_breaks_is_repaired(sop_pages) -> None:
    chart = find_page(sop_pages, 89)
    cleaned = clean_page_text(chart.text)
    assert "require- ments" not in cleaned and "require-\nments" not in cleaned


def test_chunks_carry_a_usable_citation(sop_chunks) -> None:
    assert sop_chunks
    for chunk in sop_chunks[:200]:
        citation = chunk.citation()
        assert citation.startswith(("CA_CISRM_2026 p.", "NWCG_PMS_505_2025 p."))
        assert chunk.word_count > 0


def test_the_corpus_is_substantial(sop_chunks) -> None:
    assert len(sop_chunks) > 800, f"only {len(sop_chunks)} chunks; retrieval would be trivial"


# ------------------------------------------------------------------ the labels


def test_every_question_anchor_is_really_on_its_expected_page(sop_questions, sop_pages) -> None:
    """The labels are checked against the primary source, not merely asserted.

    The expected pages come from the SME's page map, recorded before any retrieval code
    existed. This confirms the phrase each question asks about genuinely appears there.
    """
    problems: list[str] = []
    for question in sop_questions:
        found = any(
            phrase_on_page(question.support_anchor, page)
            for page in sop_pages
            if page.source_id == question.source_id and page.printed_page in question.pages
        )
        if not found:
            problems.append(
                f"{question.id}: {question.support_anchor!r} is not on "
                f"{question.source_id} p.{question.pages}"
            )
    assert not problems, "labels disagree with the source:\n  " + "\n  ".join(problems)


def test_the_question_set_is_substantial(sop_questions) -> None:
    assert len(sop_questions) >= 20


def test_questions_cover_both_documents(sop_questions) -> None:
    assert {q.source_id for q in sop_questions} == set(SOURCES)


def test_question_ids_are_unique(sop_questions) -> None:
    ids = [q.id for q in sop_questions]
    assert len(ids) == len(set(ids))


def test_the_authorship_and_label_provenance_is_recorded() -> None:
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "evals" / "data" / "sop_questions.jsonl"
    first = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert "_comment" in first
    assert "INDEPENDENT GROUND TRUTH" in first["_comment"]


# ------------------------------------------------------------------ retrieval quality


def test_default_retrieval_clears_its_floors(sop_indexes, sop_questions) -> None:
    report = run_citation_eval(sop_indexes[RetrievalMode.BM25], sop_questions)
    assert report.page_accuracy_at(5) >= MIN_PAGE_ACCURACY_AT_5
    assert report.mrr >= MIN_MRR
    assert report.nothing_retrieved == 0


def test_retrieved_passages_actually_support_the_citation(sop_indexes, sop_questions) -> None:
    """Landing on the right page with unsupporting text is the subtler failure.

    The citation looks checkable -- the page number is right -- while the passage does not
    say the thing.
    """
    report = run_citation_eval(sop_indexes[RetrievalMode.BM25], sop_questions)
    assert report.support_at(5) >= MIN_SUPPORT_AT_5


def test_the_default_retriever_is_the_one_that_measures_best(
    sop_indexes, sop_chunks, sop_questions
) -> None:
    """The default follows the eval, not the architecture diagram.

    Phase 2 was specified as a hybrid. The hybrid measured worse than BM25 alone, because
    RRF weights a weak dense ranking equally with a strong lexical one. Shipping the
    hybrid anyway would ship a measured regression.
    """
    scores = {
        mode: run_citation_eval(sop_indexes[mode], sop_questions).mrr for mode in RetrievalMode
    }
    best = max(scores, key=scores.__getitem__)
    assert SopRetriever(chunks=sop_chunks[:1]).mode is best, (
        f"the default is not the best-measuring retriever: {scores}"
    )


def test_jurisdiction_precedence_earns_its_place(sop_chunks, sop_questions) -> None:
    """The rule in config/source_precedence.yaml must beat not having it.

    Two of the three pre-precedence failures were the retriever answering a California
    question from the national standard. If demoting the national standard does not
    measurably help, the rule is unjustified complexity and should come out -- which is
    the same standard the hybrid retriever was held to, and failed.
    """
    from tankerline.sop.precedence import SourcePrecedence, default_precedence

    base = SopRetriever(chunks=sop_chunks, mode=RetrievalMode.BM25)
    with_rule = run_citation_eval(base.with_precedence(default_precedence()), sop_questions)
    without_rule = run_citation_eval(
        base.with_precedence(SourcePrecedence.disabled()), sop_questions
    )

    assert with_rule.mrr > without_rule.mrr, (
        f"precedence does not improve MRR ({with_rule.mrr:.3f} vs {without_rule.mrr:.3f}); "
        "the rule is not earning its place"
    )
    assert with_rule.page_accuracy_at(5) >= without_rule.page_accuracy_at(5)
    assert with_rule.support_at(5) >= without_rule.support_at(5)


def test_precedence_never_loses_a_question_the_national_standard_answers(
    sop_chunks, sop_questions
) -> None:
    """Demotion reorders; it must not cost an answer outright.

    The one question in the set governed by PMS 505 is the case this rule could plausibly
    break. It must still be retrieved at the default limit.
    """
    from tankerline.sop.precedence import default_precedence

    federal = [q for q in sop_questions if q.source_id != "CA_CISRM_2026"]
    assert federal, "the question set no longer contains a federally-governed question"

    retriever = SopRetriever(
        chunks=sop_chunks, mode=RetrievalMode.BM25, precedence=default_precedence()
    )
    for question in federal:
        pages = [
            hit.chunk.printed_page
            for hit in retriever.search(question.question, limit=5)
            if hit.chunk.source_id == question.source_id
        ]
        assert set(pages) & set(question.pages), (
            f"{question.id} is governed by {question.source_id} and precedence pushed it "
            f"out of the top 5; got pages {pages}"
        )


def test_the_dense_index_is_weaker_than_bm25_here(sop_indexes, sop_questions) -> None:
    """Pins the finding that justifies the default.

    If a real embedder ever makes this fail, that is the signal to revisit the default --
    by re-running the eval rather than assuming.
    """
    bm25 = run_citation_eval(sop_indexes[RetrievalMode.BM25], sop_questions)
    dense = run_citation_eval(sop_indexes[RetrievalMode.DENSE], sop_questions)
    assert bm25.mrr > dense.mrr


# ------------------------------------------------------------------ mechanics


def test_retrieval_is_deterministic(sop_indexes) -> None:
    """Ties broken by index, so the same query always cites the same page."""
    first = [
        hit.chunk.chunk_id
        for hit in sop_indexes[RetrievalMode.BM25].search("VLAT reload base", limit=8)
    ]
    second = [
        hit.chunk.chunk_id
        for hit in sop_indexes[RetrievalMode.BM25].search("VLAT reload base", limit=8)
    ]
    assert first == second


def test_citations_are_deduplicated(sop_indexes) -> None:
    citations = sop_indexes[RetrievalMode.BM25].citations(
        "aerial supervision requirements", limit=3
    )
    assert len(citations) == len(set(citations))
    assert all(" p." in citation for citation in citations)


def test_an_unanswerable_query_returns_nothing_rather_than_noise(sop_indexes) -> None:
    """BM25 scores of zero are dropped, so an off-topic query cites nothing.

    Citing an arbitrary page for a question the corpus cannot answer is worse than
    admitting there is no answer.
    """
    assert (
        sop_indexes[RetrievalMode.BM25].search("chartreuse bicycle quarterly dividend", limit=5)
        == []
    )


def test_tokenizer_drops_stopwords() -> None:
    tokens = tokenize("What is the supervision required for a VLAT?")
    assert "vlat" in tokens
    assert "the" not in tokens and "is" not in tokens


def test_rrf_prefers_passages_both_retrievers_agree_on(sop_indexes) -> None:
    index = sop_indexes[RetrievalMode.HYBRID]
    lexical = index.bm25.search("VLAT endorsed lead", 10)
    semantic = index.dense.search("VLAT endorsed lead", 10)
    fused = reciprocal_rank_fusion([lexical, semantic], limit=5)

    assert fused
    agreed = {h.chunk.chunk_id for h in lexical[:5]} & {h.chunk.chunk_id for h in semantic[:5]}
    if agreed:
        assert fused[0].chunk.chunk_id in agreed
        assert "+" in fused[0].retriever


def test_empty_query_retrieves_nothing(sop_indexes) -> None:
    assert sop_indexes[RetrievalMode.BM25].search("", limit=5) == []
