"""Regenerate the situation boards checked into docs/.

    python scripts/write_situations.py

These are plain-text `describe` output for the seeds an SME is judging, committed so the
judgments can be written away from a terminal. `tests/test_replay_eval.py` fails if a file
drifts from what `describe` prints, because an expert reasoning about a scenario the model
no longer produces would have their judgment recorded as a disagreement about operations.

Edit the code, not the files.
"""

from __future__ import annotations

from tankerline.paths import resource_root
from tankerline.replay.describe import describe

#: Seeds with a board checked in. Seed 13 is an 18:00 decision with an hour to the cutoff;
#: seed 118 is the closest mid-day equivalent in the corpus.
SEEDS = (13, 118)


def main() -> int:
    docs = resource_root() / "docs"
    for seed in SEEDS:
        path = docs / f"seed{seed}_situation.txt"
        path.write_text(describe(seed) + "\n", encoding="utf-8")
        print(f"wrote {path.relative_to(resource_root())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
