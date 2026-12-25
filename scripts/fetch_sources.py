"""Fetch the public source documents Tankerline cites, and verify what arrives.

    python scripts/fetch_sources.py
    python scripts/fetch_sources.py --check          # verify local copies, download nothing
    python scripts/fetch_sources.py --print-checksums

Both documents are public-domain works of government and both are the exact sources named
in `data/sources/catalog.yaml`. They are **not committed** — 5 MB of PDF does not belong
in a repository, and a repository is a bad place to redistribute somebody else's document
from. This script is the reproducible bridge between the sources and the code that cites
them.

WHY THE CHECKSUMS MATTER, and they matter more here than in most fetch scripts. Every page
citation this project emits is an offset into a specific PDF: `CA_CISRM_2026 p.89` means
the eighty-ninth printed page of *this* file. The publisher can reissue at the same URL
with a page added to the front matter, and every citation in the repository silently
becomes wrong while every test still passes — the retrieval eval would keep scoring well
against a corpus that had quietly shifted underneath it. A checksum turns that from a
silent corruption into a loud failure.

So a mismatch is not a warning here. The file is written to `<name>.unverified` and the
run fails, because a document that is not the one the citations were checked against is
worse than no document at all: without it the SOP endpoint returns 503 and the tests skip,
which is honest. With the wrong one, everything looks fine and the page numbers lie.

Nothing here parses or interprets the documents. It downloads, hashes, and stops.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIR = REPO_ROOT / "data" / "sop"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


@dataclass(frozen=True)
class Source:
    source_id: str
    url: str
    filename: str
    sha256: str
    size_bytes: int

    #: What the checksum was taken from, so a future maintainer knows whether re-pinning
    #: it is routine or requires re-verifying every page citation in the repository.
    pinned_note: str


#: Checksums taken from the copies the page anchors were verified against: the CISRM on
#: 2026-09-23, PMS 505 on 2026-12-25 when its December 2026 edition replaced the 2025 one.
#: `tests/test_sop_rule_provenance.py` checks 12 rule anchors against these exact files,
#: and the printed-page offsets in `data/sources/catalog.yaml` are offsets into them.
#:
#: TO RE-PIN after a publisher reissue: run with --print-checksums, update these values,
#: then re-run the full suite. If the page anchors still pass, the reissue did not move
#: the pages. If they fail, every citation needs rechecking before the new hash is
#: committed. Do not update the hash to make a test pass.
SOURCES: tuple[Source, ...] = (
    Source(
        source_id="CA_CISRM_2026",
        url="https://gacc.nifc.gov/oscc/CISRM/2026/2026_CISRM_Full_Document.pdf",
        filename="CA_CISRM_2026.pdf",
        sha256="e59911ab8cf2723dcdf3262d69d9dd813a8b7743e57ef398e750812f72cd60ba",
        size_bytes=3_308_074,
        pinned_note=(
            "2026 CISRM full document, verified against document text by AI assistant "
            "2026-09-23; SME spot-check pending"
        ),
    ),
    Source(
        source_id="NWCG_PMS_505_2026",
        url="https://fs-prod-nwcg.s3.us-gov-west-1.amazonaws.com/s3fs-public/publication/pms505.pdf",
        filename="NWCG_PMS_505_2026.pdf",
        sha256="63eb04aff05729c9a2bd19e1d67f768fbf369ac3c5aeee4d4184017d60765766",
        size_bytes=1_628_807,
        pinned_note="NWCG Standards for Aerial Supervision, PMS 505, December 2026",
    ),
)


#: GitHub Actions folds plain stderr into the step log, where a checksum mismatch reads
#: like any other line. An ::error:: annotation puts it on the run summary instead, which
#: is where somebody glancing at a red build actually looks.
IN_GITHUB_ACTIONS = os.environ.get("GITHUB_ACTIONS") == "true"


def annotate(message: str) -> None:
    """Raise a CI annotation for the one failure that must never be skimmed past."""
    if IN_GITHUB_ACTIONS:
        print(f"::error title=Source document verification failed::{message.splitlines()[0]}")


def sha256_of(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=300) as response:
        return response.read()


def verify(payload: bytes, source: Source) -> tuple[bool, str]:
    """Whether this payload is the document the citations were checked against.

    Every failure names the document. A CI log saying only "checksum mismatch" makes the
    reader go and find out which of two documents moved, and the answer changes what they
    do next: the CISRM carries the supervision chart and every page anchor this repository
    cites, while PMS 505 is quoted but not indexed for citations.
    """
    if not payload.startswith(b"%PDF"):
        return False, (
            f"{source.source_id} ({source.filename}) is NOT A PDF "
            f"(starts {payload[:8]!r}) from {source.url} -- the source may have moved, or "
            f"a proxy returned an error page"
        )

    actual = sha256_of(payload)
    if actual != source.sha256:
        return False, (
            f"{source.source_id} ({source.filename}) CHECKSUM MISMATCH\n"
            f"      url      {source.url}\n"
            f"      expected {source.sha256}\n"
            f"      got      {actual}\n"
            f"      expected {source.size_bytes:,} bytes, got {len(payload):,}\n"
            f"      pinned as: {source.pinned_note}"
        )
    return True, f"sha256 verified, {len(payload):,} bytes"


def check_local(directory: Path) -> int:
    """Verify whatever is already on disk. Downloads nothing."""
    print(f"Checking local copies in {directory}\n")
    problems = 0
    for source in SOURCES:
        path = directory / source.filename
        if not path.exists():
            print(f"  MISSING  {source.filename}")
            problems += 1
            continue
        ok, detail = verify(path.read_bytes(), source)
        if not ok:
            annotate(detail)
        print(f"  {'OK      ' if ok else 'MISMATCH'} {source.filename}: {detail}")
        problems += 0 if ok else 1

    print()
    if problems:
        print(f"{problems} document(s) missing or not the pinned version.")
        return 1
    print("All documents match the checksums the page citations were verified against.")
    return 0


def print_checksums(directory: Path) -> int:
    """For re-pinning after a deliberate, verified publisher reissue."""
    for source in SOURCES:
        path = directory / source.filename
        if not path.exists():
            print(f"{source.source_id}: missing")
            continue
        payload = path.read_bytes()
        print(f'{source.source_id}: sha256="{sha256_of(payload)}" size={len(payload)}')
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument(
        "--check", action="store_true", help="verify local copies without downloading"
    )
    parser.add_argument(
        "--print-checksums", action="store_true", help="print actual hashes, for re-pinning"
    )
    parser.add_argument("--force", action="store_true", help="re-download even if present")
    args = parser.parse_args(argv)

    directory: Path = args.dir
    if args.check:
        return check_local(directory)
    if args.print_checksums:
        return print_checksums(directory)

    directory.mkdir(parents=True, exist_ok=True)
    failures = 0

    for source in SOURCES:
        destination = directory / source.filename

        if destination.exists() and not args.force:
            ok, detail = verify(destination.read_bytes(), source)
            if ok:
                print(f"  have  {source.filename}: {detail}")
                continue
            print(f"  stale {source.filename}: {detail}")
            print("        re-downloading")

        print(f"  get   {source.source_id} <- {source.url}")
        try:
            payload = download(source.url)
        except (urllib.error.URLError, TimeoutError) as error:
            print(f"        FAILED: {error}", file=sys.stderr)
            failures += 1
            continue

        ok, detail = verify(payload, source)
        if not ok:
            quarantine = destination.with_suffix(destination.suffix + ".unverified")
            quarantine.write_bytes(payload)
            annotate(detail)
            print(f"        REJECTED: {detail}", file=sys.stderr)
            print(f"        written to {quarantine.name} and NOT used.", file=sys.stderr)
            failures += 1
            continue

        destination.write_bytes(payload)
        print(f"        {detail}")

    print()
    if failures:
        print(
            f"{failures} document(s) could not be verified.\n"
            "\n"
            "If the publisher has reissued the document, that is a decision, not a\n"
            "formality: the page citations throughout this repository are offsets into\n"
            "the pinned file. Re-pin with --print-checksums, then re-run the suite and\n"
            "confirm tests/test_sop_rule_provenance.py still passes before committing\n"
            "the new hash. Never update a hash to make a test go green.",
            file=sys.stderr,
        )
        return 1

    print(f"{len(SOURCES)} document(s) present and verified in {directory}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
