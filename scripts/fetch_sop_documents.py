"""Fetch the public SOP documents Tankerline cites.

    python scripts/fetch_sop_documents.py

Both are public-domain works of government, and both are the exact sources named in
`data/sources/catalog.yaml`. They are not committed — 5.5 MB of PDF does not belong in a
repository — so this script is the reproducible bridge between the sources and the code
that cites them.

Nothing here parses or interprets the documents. It only downloads them, so that the
citation checks and the retrieval index have a real primary source to run against instead
of a transcription.
"""

from __future__ import annotations

import argparse
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIR = REPO_ROOT / "data" / "sop"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

SOURCES: dict[str, tuple[str, str]] = {
    "CA_CISRM_2026": (
        "https://gacc.nifc.gov/oscc/CISRM/2026/2026_CISRM_Full_Document.pdf",
        "CA_CISRM_2026.pdf",
    ),
    "NWCG_PMS_505_2025": (
        "https://fs-prod-nwcg.s3.us-gov-west-1.amazonaws.com/s3fs-public/publication/pms505.pdf",
        "NWCG_PMS_505_2025.pdf",
    ),
}


def fetch(url: str, destination: Path) -> int:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=300) as response:
        payload = response.read()

    if not payload.startswith(b"%PDF"):
        raise SystemExit(
            f"{url} did not return a PDF (got {payload[:16]!r}). The source may have moved; "
            "check data/sources/catalog.yaml."
        )

    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(payload)
    return len(payload)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--force", action="store_true", help="re-download existing files")
    args = parser.parse_args(argv)

    for source_id, (url, filename) in SOURCES.items():
        destination = args.dir / filename
        if destination.exists() and not args.force:
            print(f"{source_id}: already present ({destination.stat().st_size:,} bytes)")
            continue
        try:
            size = fetch(url, destination)
        except Exception as error:  # pragma: no cover - network path
            print(f"{source_id}: FAILED — {error}", file=sys.stderr)
            return 1
        print(f"{source_id}: {size:,} bytes -> {destination}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
