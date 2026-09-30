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

#: Seeds with a board checked in.
#:
#: 13   an 18:00 decision with an hour to the cutoff.
#: 118  the closest mid-day equivalent, but wind grounds its Level 2 SEAT before the
#:      supervision question is reached, so judgment 4's logic cannot be tested on it.
#: 141  17:00, six fires, twelve aircraft, only three supervisors, and wind grounds NOTHING
#:      except one 37.5 kt fire. Supervision scarcity is the binding constraint instead, and
#:      SYN-INC-04 at 9.4 kt is low enough for a Level 2 SEAT, so the Level 2 trigger is
#:      reachable. This is also the only case board with enough optimizer freedom for
#:      tests/test_replay_cases_are_rule_derived.py to detect a transcribed case.
#: 109  16:00, three fires, twelve aircraft, five supervisors, wind grounds nothing. The
#:      resource-RICH contrast: what the model does when nothing is scarce.
#: 100  14:00, five fires, twelve aircraft, three supervisors. Chosen for an UNANCHORED
#:      judgment session, so this note stays to scenario facts and says nothing about the
#:      plan -- the other entries above were written after their boards had been judged, and
#:      the same freedom would void this one. Every fire reports a wind figure, none is
#:      night-authorized, none is congested/WUI, and all five have GOOD visibility, so no
#:      secondary gate stands in front of the allocation question. Priority does not track
#:      capacity: three fires share priority 2 with caps of 4,000, 20,000 and 12,000, and
#:      the priority 4 fire absorbs 12,000.
SEEDS = (13, 118, 141, 109, 100)


def main() -> int:
    docs = resource_root() / "docs"
    for seed in SEEDS:
        path = docs / f"seed{seed}_situation.txt"
        path.write_text(describe(seed) + "\n", encoding="utf-8")
        print(f"wrote {path.relative_to(resource_root())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
