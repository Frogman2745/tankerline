"""The retrieval facade, and an honest default.

Phase 2 was specified as hybrid BM25 + dense + reciprocal rank fusion. All of it is built
and all of it is measured, and the measurement says something inconvenient:

    retriever      page@1   page@5    MRR    support@1
    BM25            66.7%    90.5%   0.773      85.7%
    dense (LSA)     23.8%    57.1%   0.354      47.6%
    hybrid RRF      47.6%    66.7%   0.575      71.4%

The hybrid is *worse than BM25 alone*. Reciprocal rank fusion weights both rankings
equally, so a weak dense ranking does not merely fail to help -- it actively pulls correct
passages down the list.

So the default is BM25. Shipping the hybrid because the architecture diagram promised one
would be shipping a measured regression, and the eval exists precisely to catch that.

The right reading is not "hybrid retrieval does not work". It is that the *offline* dense
index is a placeholder, exactly as ``PatternProvider`` is in Phase 1: latent semantic
analysis over 1,189 chunks is a weak stand-in for an embedding model. The ``Embedder``
protocol is the swap point, and when a real one is plugged in this default should be
revisited -- by re-running the eval, not by assuming.

The weights are deliberately NOT tuned. Twenty-one labelled questions is far too few to
fit fusion weights against without simply memorising them.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from tankerline.sop.chunking import Chunk, chunk_document
from tankerline.sop.document import read_pages
from tankerline.sop.index import BM25Index, DenseIndex, Embedder, Hit, HybridIndex
from tankerline.sop.precedence import SourcePrecedence, default_precedence

#: Documents indexed by default.
DEFAULT_SOURCES = ("CA_CISRM_2026", "NWCG_PMS_505_2025")


class RetrievalMode(StrEnum):
    """Which retriever answers.

    BM25 is the default on measured evidence, not preference. See the module docstring.
    """

    BM25 = "bm25"
    DENSE = "dense"
    HYBRID = "hybrid"


@dataclass
class SopRetriever:
    """Retrieval over the SOP corpus, with citations."""

    chunks: tuple[Chunk, ...]
    mode: RetrievalMode = RetrievalMode.BM25
    embedder: Embedder | None = None

    #: Jurisdiction precedence applied to results. ``SourcePrecedence.disabled()`` turns
    #: it off, which is how the eval measures what it is worth.
    precedence: SourcePrecedence | None = None

    def __post_init__(self) -> None:
        self._hybrid = HybridIndex(self.chunks, embedder=self.embedder)
        if self.precedence is None:
            object.__setattr__(self, "precedence", default_precedence())

    @classmethod
    def build(
        cls,
        sources: tuple[str, ...] = DEFAULT_SOURCES,
        *,
        mode: RetrievalMode = RetrievalMode.BM25,
        embedder: Embedder | None = None,
        precedence: SourcePrecedence | None = None,
    ) -> SopRetriever:
        pages = tuple(page for source in sources for page in read_pages(source))
        return cls(
            chunks=chunk_document(pages),
            mode=mode,
            embedder=embedder,
            precedence=precedence,
        )

    def with_mode(self, mode: RetrievalMode) -> SopRetriever:
        """The same corpus and built index, answered by a different retriever.

        Comparing modes is part of the Phase 2 evidence, and rebuilding the index for each
        would refit the SVD every time. The index is read-only, so sharing it is safe.
        """
        return self._twin(mode=mode, precedence=self.precedence)

    def with_precedence(self, precedence: SourcePrecedence) -> SopRetriever:
        """The same corpus, reordered under a different precedence rule set.

        Exists so the eval can measure retrieval with and without jurisdiction precedence
        over an identical index, rather than comparing two separate builds.
        """
        return self._twin(mode=self.mode, precedence=precedence)

    def _twin(self, *, mode: RetrievalMode, precedence: SourcePrecedence) -> SopRetriever:
        twin = SopRetriever.__new__(SopRetriever)
        twin.chunks = self.chunks
        twin.mode = mode
        twin.embedder = self.embedder
        twin.precedence = precedence
        twin._hybrid = self._hybrid
        return twin

    @property
    def name(self) -> str:
        return self.mode.value

    @property
    def bm25(self) -> BM25Index:
        return self._hybrid.bm25

    @property
    def dense(self) -> DenseIndex:
        return self._hybrid.dense

    def search(self, query: str, limit: int = 10) -> list[Hit]:
        hits = self._rank(query, limit)
        if self.precedence is None:
            return hits
        return self.precedence.reorder(hits, lambda hit: hit.chunk.source_id)

    def _rank(self, query: str, limit: int) -> list[Hit]:
        match self.mode:
            case RetrievalMode.BM25:
                return self._hybrid.bm25.search(query, limit)
            case RetrievalMode.DENSE:
                return self._hybrid.dense.search(query, limit)
            case RetrievalMode.HYBRID:
                return self._hybrid.search(query, limit)
        raise AssertionError(f"unhandled retrieval mode {self.mode}")

    def citations(self, query: str, limit: int = 3) -> list[str]:
        """Just the citations, deduplicated, best first."""
        seen: list[str] = []
        for hit in self.search(query, limit=limit * 3):
            citation = hit.citation()
            if citation not in seen:
                seen.append(citation)
            if len(seen) >= limit:
                break
        return seen
