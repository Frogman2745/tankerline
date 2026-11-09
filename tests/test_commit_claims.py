"""A commit that says it encoded or scored judgments must have changed the judgment data.

WHY THIS EXISTS. Commit 6b08c249 carries a long, specific message about encoding ten
pending judgments, the counts they produced, and which of them disagreed. It changed one
test file. The JSONL edits were never staged, the two cases did not exist in the tree, and
every number in that message was unreproducible. Nothing caught it -- not the test suite,
not CI, not review -- because a commit message is prose and nothing reads prose.

The failure is worse than a lost afternoon. A commit message is the durable record of what
happened, and one that describes work not present is indistinguishable, later, from work
that was present and then regressed. That sends the next person hunting for a deletion that
never occurred.

This test reads the claim and checks it against the diff.
"""

from __future__ import annotations

import re
import subprocess

import pytest

from tankerline.paths import resource_root

#: A commit body asserting that judgments were encoded or scored.
#:
#: Deliberately narrow, for the same reason the SME-authorship detector is: a checker that
#: fires on commits discussing the eval in passing gets switched off. It matches only
#: encode/score within a short span of "judgment", and drops matches that are NEGATED --
#: a797d7bb says "the judgment blocks still have not arrived, so nothing is encoded", which
#: is the opposite of a claim and was flagged until negation was handled.
CLAIM = re.compile(
    r"(encod\w*|scor\w*)[^.\n]{0,60}judgment|judgment[^.\n]{0,60}(encod\w*|scor\w*)",
    re.IGNORECASE,
)
NEGATION = re.compile(r"\b(not|nothing|never|cannot|can't|without|no|none)\b", re.IGNORECASE)

#: Where judgments live. A claim about them has to have touched one of these.
JUDGMENT_DATA = ("evals/data/",)

#: Commits known to make a claim their diff does not support.
#:
#: 6b08c249 is the defect this test was written for. It stays in history rather than being
#: rewritten -- the commit is published, and rewriting shared history to hide a bad message
#: is a worse practice than carrying an honest note about it. Nothing else may be added here
#: without the same kind of explanation.
KNOWN_UNSUPPORTED_CLAIMS = {
    "6b08c249c07077f87e7db4e1e48049eb8e23f7c9": (
        "Claims to encode and score ten judgments; changed only "
        "tests/test_replay_cases_are_rule_derived.py. The work was redone in 9f27afa."
    ),
    # A false positive, not a false claim -- and recorded here rather than by rewriting
    # published history, for the reason given above. The matched words, '"N more
    # judgments", with encoding notes one level further down', describe where the UI shows
    # each judgment's existing rationale text. No judgment was encoded or scored, and the
    # message does not say one was. The detector was left as narrow as it is: loosening it
    # to skip "encoding notes" would also skip a real claim phrased that way.
    "c3220b1c96e0be8fd097aba2e39a00707a705c9e": (
        "UI-only commit; 'encoding notes' refers to displaying the existing rationale "
        "field in the page. Matched the detector by proximity, claims no encoding."
    ),
    # The commit that added the entry above quoted the same phrase in its own message to
    # explain it, and so matched for the same reason. Also UI and test only.
    "8b5e0a15a8acde26e8107edf8d16d01372ba5483": (
        "Quoted c3220b1's flagged phrase while explaining it; changed app.js and this "
        "test file only, claims no encoding."
    ),
}


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=resource_root(),
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def _claims(body: str) -> list[str]:
    """The unnegated encode/score claims in this message."""
    found = []
    for match in CLAIM.finditer(body):
        window = body[max(0, match.start() - 70) : match.end()]
        if NEGATION.search(window):
            continue
        found.append(" ".join(match.group(0).split()))
    return found


def _history() -> list[tuple[str, str]]:
    raw = _git("log", "--format=%H%x00%B%x01")
    out = []
    for entry in raw.split("\x01"):
        if entry.strip():
            sha, body = entry.strip().split("\x00", 1)
            out.append((sha, body))
    return out


def test_a_commit_claiming_to_encode_judgments_changed_the_judgment_data() -> None:
    history = _history()

    assert len(history) > 20, (
        f"only {len(history)} commits visible, so this test would pass by seeing nothing. "
        "CI must check out full history: set `fetch-depth: 0` on actions/checkout."
    )

    unsupported: list[str] = []
    checked = 0
    for sha, body in history:
        claims = _claims(body)
        if not claims:
            continue
        checked += 1
        if sha in KNOWN_UNSUPPORTED_CLAIMS:
            continue
        files = _git("show", "--name-only", "--format=", sha).splitlines()
        if not any(f.startswith(JUDGMENT_DATA) for f in files if f.strip()):
            unsupported.append(
                f"{sha[:9]} claims {claims[0]!r} but changed no file under "
                f"{'/'.join(JUDGMENT_DATA)}\n    {body.splitlines()[0]}"
            )

    assert checked >= 2, (
        f"only {checked} commits in the whole history make an encode/score claim; the "
        "detector has probably stopped matching and this test is passing vacuously"
    )
    assert not unsupported, (
        "these commits describe work on judgment data that their diff does not contain:\n  "
        + "\n  ".join(unsupported)
        + "\n\nEither stage the judgment data, or do not claim it in the message. A commit "
        "message describing work that is not there is read later as a regression."
    )


def test_the_known_unsupported_commit_really_is_unsupported() -> None:
    """The allowlist must hold real entries, not become a place to silence failures.

    An allowlist nobody verifies is how a guard rots: the next unsupported claim gets
    appended, the test goes green, and the check is gone. This re-derives the one entry.
    """
    for sha in KNOWN_UNSUPPORTED_CLAIMS:
        body = _git("show", "--format=%B", "--no-patch", sha)
        assert _claims(body), f"{sha[:9]} is allowlisted but makes no encode/score claim"
        files = [f for f in _git("show", "--name-only", "--format=", sha).splitlines() if f.strip()]
        assert not any(f.startswith(JUDGMENT_DATA) for f in files), (
            f"{sha[:9]} is allowlisted as unsupported, but its diff DOES touch judgment "
            "data. Remove it from KNOWN_UNSUPPORTED_CLAIMS."
        )


def test_the_claim_detector_would_catch_a_fabricated_message() -> None:
    """Proves the detector is not inert.

    A guard never seen to fire is a hypothesis. These are the real message's own words and
    the real false positive that forced negation handling.
    """
    assert _claims("Encode and score the ten pending judgments for seeds 141 and 109")
    assert _claims("Re-encoded the four judgments and re-scored")
    assert not _claims(
        "The judgment blocks still have not arrived, so nothing is encoded this round"
    )
    assert not _claims("Rename a variable in the solver")


@pytest.mark.parametrize("path", JUDGMENT_DATA)
def test_the_judgment_data_paths_exist(path: str) -> None:
    """A guard pointed at a moved directory silently checks nothing."""
    assert (resource_root() / path).exists(), (
        f"{path} does not exist, so the check above can never find a claim supported"
    )
