"""Run the SOP retrieval / citation eval.

    python scripts/eval_sop_retrieval.py
    python scripts/eval_sop_retrieval.py --retriever bm25
    python scripts/eval_sop_retrieval.py --retriever all --precedence both

Comparing the three retrievers is the point. BM25 and the dense index fail on different
questions, and the hybrid should beat both -- if it does not, the fusion is not earning
its place.

``--precedence both`` runs each retriever with and without the jurisdiction precedence
rule in ``config/source_precedence.yaml``. That is the comparison which justifies having
the rule at all, and it is the one to re-run before changing it.

This eval goes through ``SopRetriever``, the same object the API uses. An earlier version
called the raw indexes directly, which measured a path the service does not take -- and
so was blind to anything applied above the index, precedence included. An eval that does
not exercise the shipped code path is measuring a different program.

Needs the public SOP PDFs: python scripts/fetch_sop_documents.py
"""

from __future__ import annotations

import argparse
import sys
import time

from tankerline.sop.document import MissingDocumentError
from tankerline.sop.evaluate import (
    format_citation_report,
    load_questions,
    run_citation_eval,
)
from tankerline.sop.precedence import SourcePrecedence, default_precedence
from tankerline.sop.retrieve import DEFAULT_SOURCES, RetrievalMode, SopRetriever


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retriever", default="hybrid", choices=["hybrid", "bm25", "dense", "all"])
    parser.add_argument(
        "--precedence",
        default="on",
        choices=["on", "off", "both"],
        help="Jurisdiction precedence from config/source_precedence.yaml.",
    )
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--show-failures", type=int, default=8)
    args = parser.parse_args(argv)

    started = time.perf_counter()
    try:
        base = SopRetriever.build(DEFAULT_SOURCES, mode=RetrievalMode.BM25)
    except MissingDocumentError as error:
        print(str(error), file=sys.stderr)
        return 2

    questions = load_questions()
    built = time.perf_counter() - started
    print(f"{len(base.chunks)} chunks, index built in {built:.1f}s, {len(questions)} questions\n")

    modes = (
        [RetrievalMode.BM25, RetrievalMode.DENSE, RetrievalMode.HYBRID]
        if args.retriever == "all"
        else [RetrievalMode(args.retriever)]
    )
    settings: list[tuple[str, SourcePrecedence]] = []
    if args.precedence in ("on", "both"):
        settings.append(("precedence on", default_precedence()))
    if args.precedence in ("off", "both"):
        settings.append(("precedence off", SourcePrecedence.disabled()))

    for mode in modes:
        for label, precedence in settings:
            retriever = base.with_mode(mode).with_precedence(precedence)
            report = run_citation_eval(retriever, questions, limit=args.limit)
            print(f"===== {mode.value}, {label} =====")
            print(format_citation_report(report, show_failures=args.show_failures))
            print()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
