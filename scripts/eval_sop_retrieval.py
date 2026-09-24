"""Run the SOP retrieval / citation eval.

    python scripts/eval_sop_retrieval.py
    python scripts/eval_sop_retrieval.py --retriever bm25
    python scripts/eval_sop_retrieval.py --retriever dense

Comparing the three is the point. BM25 and the dense index fail on different questions,
and the hybrid should beat both -- if it does not, the fusion is not earning its place.

Needs the public SOP PDFs: python scripts/fetch_sop_documents.py
"""

from __future__ import annotations

import argparse
import sys
import time

from tankerline.sop.chunking import chunk_document
from tankerline.sop.document import MissingDocumentError, read_pages
from tankerline.sop.evaluate import (
    format_citation_report,
    load_questions,
    run_citation_eval,
)
from tankerline.sop.index import HybridIndex

SOURCES = ("CA_CISRM_2026", "NWCG_PMS_505_2025")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retriever", default="hybrid", choices=["hybrid", "bm25", "dense", "all"])
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--show-failures", type=int, default=8)
    args = parser.parse_args(argv)

    try:
        pages = tuple(page for source in SOURCES for page in read_pages(source))
    except MissingDocumentError as error:
        print(str(error), file=sys.stderr)
        return 2

    started = time.perf_counter()
    chunks = chunk_document(pages)
    questions = load_questions()

    hybrid = HybridIndex(chunks)
    built = time.perf_counter() - started
    print(
        f"{len(pages)} pages -> {len(chunks)} chunks, index built in {built:.1f}s, "
        f"{len(questions)} questions\n"
    )

    wanted = ["bm25", "dense", "hybrid"] if args.retriever == "all" else [args.retriever]
    indexes = {"bm25": hybrid.bm25, "dense": hybrid.dense, "hybrid": hybrid}

    for name in wanted:
        report = run_citation_eval(indexes[name], questions, limit=args.limit)
        print(f"===== {name} =====")
        print(format_citation_report(report, show_failures=args.show_failures))
        print()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
