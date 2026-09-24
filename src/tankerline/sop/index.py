"""Hybrid retrieval: BM25 and a dense index, fused by reciprocal rank.

The two retrievers fail differently, which is the whole reason for running both.

BM25 is lexical. It is excellent when the dispatcher uses the document's own words --
"VLAT", "MAFFS", "no divert" -- and blind when they do not. Ask it about "flying after
dark" and it will not find the page that says "Night Aviation Operations".

The dense index is latent-semantic: a TF-IDF matrix reduced by truncated SVD, so terms
that co-occur across the corpus end up near each other. It bridges vocabulary gaps BM25
cannot, and in exchange it is vaguer about exact identifiers.

**This is LSA, not neural embeddings.** It is computed locally from the corpus itself,
deterministically, with no model and no network -- which is why it is the default.
``Embedder`` is a protocol so a real embedding model can replace it without touching
anything else, exactly as the LLM provider does in Phase 1.

Fusion is reciprocal rank fusion, which combines *rankings* rather than scores. That
matters: BM25 scores and cosine similarities are not commensurable, and normalising them
onto a common scale would be inventing a comparison the numbers do not support.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

import numpy as np

from tankerline.sop.chunking import Chunk

#: Okapi BM25 parameters. Standard values; the corpus is too small to tune them against
#: without overfitting to the labeled questions.
BM25_K1 = 1.5
BM25_B = 0.75

#: Rank constant for reciprocal rank fusion. 60 is the value from the original paper and
#: is not sensitive enough to be worth tuning here.
RRF_K = 60

#: Latent dimensions for the dense index.
LSA_COMPONENTS = 192

TOKEN = re.compile(r"[a-z0-9]+")

#: Words too common in this corpus to discriminate between passages.
STOPWORDS = frozenset(
    """a an and are as at be been being by for from has have in is it its of on or that the
    to was were will with shall should may must not no than then this these those which who
    when where whether while""".split()
)


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN.findall(text.casefold()) if t not in STOPWORDS and len(t) > 1]


@dataclass(frozen=True, slots=True)
class Hit:
    """One retrieved chunk and why it surfaced."""

    chunk: Chunk
    score: float
    rank: int
    retriever: str

    def citation(self) -> str:
        return self.chunk.citation()


# ------------------------------------------------------------------ lexical


class BM25Index:
    """Okapi BM25 over the chunk corpus."""

    name = "bm25"

    def __init__(self, chunks: tuple[Chunk, ...]) -> None:
        self.chunks = chunks
        self._docs = [tokenize(chunk.text) for chunk in chunks]
        self._lengths = np.array([len(doc) for doc in self._docs], dtype=np.float32)
        self._avg_length = float(self._lengths.mean()) if len(self._lengths) else 0.0

        self._term_frequency: list[Counter] = [Counter(doc) for doc in self._docs]
        document_frequency: Counter = Counter()
        for doc in self._docs:
            document_frequency.update(set(doc))

        total = len(self._docs)
        self._idf = {
            term: math.log(1 + (total - count + 0.5) / (count + 0.5))
            for term, count in document_frequency.items()
        }

    def search(self, query: str, limit: int = 20) -> list[Hit]:
        terms = tokenize(query)
        if not terms or not self.chunks:
            return []

        scores = np.zeros(len(self.chunks), dtype=np.float32)
        for term in terms:
            idf = self._idf.get(term)
            if idf is None:
                continue
            for index, frequencies in enumerate(self._term_frequency):
                frequency = frequencies.get(term)
                if not frequency:
                    continue
                norm = 1 - BM25_B + BM25_B * (self._lengths[index] / (self._avg_length or 1.0))
                scores[index] += idf * (frequency * (BM25_K1 + 1)) / (frequency + BM25_K1 * norm)

        return _top_hits(self.chunks, scores, limit, self.name)


# ------------------------------------------------------------------ dense


@runtime_checkable
class Embedder(Protocol):
    """Turns text into dense vectors.

    Swap point for a real embedding model. The default is computed from the corpus itself
    so the whole pipeline runs offline and deterministically.
    """

    name: str

    def fit(self, texts: list[str]) -> None: ...

    def encode(self, texts: list[str]) -> np.ndarray: ...


class LsaEmbedder:
    """TF-IDF reduced by truncated SVD.

    Deterministic and offline. Not a neural embedding, and the name says so rather than
    implying a capability it does not have.
    """

    name = "lsa"

    def __init__(self, components: int = LSA_COMPONENTS) -> None:
        self.components = components
        self._vocabulary: dict[str, int] = {}
        self._idf: np.ndarray | None = None
        self._projection: np.ndarray | None = None

    def fit(self, texts: list[str]) -> None:
        docs = [tokenize(text) for text in texts]
        vocabulary = sorted({term for doc in docs for term in doc})
        self._vocabulary = {term: i for i, term in enumerate(vocabulary)}
        if not vocabulary:
            return

        matrix = np.zeros((len(docs), len(vocabulary)), dtype=np.float32)
        for row, doc in enumerate(docs):
            for term, count in Counter(doc).items():
                matrix[row, self._vocabulary[term]] = count

        document_frequency = (matrix > 0).sum(axis=0)
        self._idf = np.log((1 + len(docs)) / (1 + document_frequency)).astype(np.float32) + 1.0
        weighted = _l2(matrix * self._idf)

        components = min(self.components, min(weighted.shape) - 1)
        if components < 1:
            # A corpus with one document has no latent structure to find. Falling back to
            # an identity projection would keep the interface working while allocating a
            # vocabulary-squared matrix -- 144 MB for a 6,000-term vocabulary -- to
            # accomplish nothing. Leaving the projection unset disables dense retrieval
            # instead, which is the honest answer for a corpus too small to reduce.
            self._projection = None
            return

        # Right singular vectors are the term -> latent projection.
        _, _, vt = np.linalg.svd(weighted, full_matrices=False)
        self._projection = vt[:components].T.astype(np.float32)

    def encode(self, texts: list[str]) -> np.ndarray:
        if self._projection is None or self._idf is None:
            return np.zeros((len(texts), 1), dtype=np.float32)

        matrix = np.zeros((len(texts), len(self._vocabulary)), dtype=np.float32)
        for row, text in enumerate(texts):
            for term, count in Counter(tokenize(text)).items():
                column = self._vocabulary.get(term)
                if column is not None:
                    matrix[row, column] = count

        return _l2(_l2(matrix * self._idf) @ self._projection)


class DenseIndex:
    """Cosine similarity over embedded chunks."""

    name = "dense"

    def __init__(self, chunks: tuple[Chunk, ...], embedder: Embedder | None = None) -> None:
        self.chunks = chunks
        self.embedder = embedder or LsaEmbedder()
        texts = [chunk.text for chunk in chunks]
        self.embedder.fit(texts)
        self._vectors = self.embedder.encode(texts) if texts else np.zeros((0, 1), np.float32)

    def search(self, query: str, limit: int = 20) -> list[Hit]:
        if not len(self.chunks):
            return []
        vector = self.embedder.encode([query])
        scores = (self._vectors @ vector.T).ravel().astype(np.float32)
        return _top_hits(self.chunks, scores, limit, self.name)


# ------------------------------------------------------------------ fusion


def reciprocal_rank_fusion(
    rankings: list[list[Hit]],
    limit: int = 10,
    k: int = RRF_K,
) -> list[Hit]:
    """Fuse rankings by reciprocal rank.

    Combines positions, not scores. BM25 scores and cosine similarities live on different
    scales with different distributions, and normalising them onto a common axis would
    assert a comparison the numbers do not support.
    """
    scores: dict[str, float] = {}
    best: dict[str, Chunk] = {}
    sources: dict[str, list[str]] = {}

    for ranking in rankings:
        for hit in ranking:
            key = hit.chunk.chunk_id
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + hit.rank)
            best[key] = hit.chunk
            sources.setdefault(key, []).append(hit.retriever)

    ordered = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))
    return [
        Hit(
            chunk=best[key],
            score=score,
            rank=position,
            retriever="+".join(sorted(set(sources[key]))),
        )
        for position, (key, score) in enumerate(ordered[:limit], start=1)
    ]


# ------------------------------------------------------------------ helpers


def _l2(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.maximum(norms, 1e-9)


def _top_hits(
    chunks: tuple[Chunk, ...], scores: np.ndarray, limit: int, retriever: str
) -> list[Hit]:
    if not len(scores):
        return []
    # Ties broken by index so results are reproducible run to run.
    order = np.lexsort((np.arange(len(scores)), -scores))[:limit]
    return [
        Hit(chunk=chunks[i], score=float(scores[i]), rank=rank, retriever=retriever)
        for rank, i in enumerate(order, start=1)
        if scores[i] > 0
    ]


@dataclass
class HybridIndex:
    """BM25 and dense retrieval over one corpus, fused."""

    chunks: tuple[Chunk, ...]
    bm25: BM25Index = field(init=False)
    dense: DenseIndex = field(init=False)
    embedder: Embedder | None = None

    def __post_init__(self) -> None:
        self.bm25 = BM25Index(self.chunks)
        self.dense = DenseIndex(self.chunks, self.embedder)

    def search(self, query: str, limit: int = 10, candidates: int = 30) -> list[Hit]:
        return reciprocal_rank_fusion(
            [self.bm25.search(query, candidates), self.dense.search(query, candidates)],
            limit=limit,
        )
