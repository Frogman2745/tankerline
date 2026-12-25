"""What one dispatcher message can cost, and proof that bounding it changed no reading.

The API is public and parses inside its one event loop, so a message that takes a minute to
parse stops the page, the API and the health check for that minute. Two rules took time in
proportion to the cube of the message length, and the 64 KiB body limit allowed a message
that would have run for more than a day.
"""

from __future__ import annotations

import itertools
import re
import time

import pytest
from fastapi.testclient import TestClient

from tankerline.api.app import create_app
from tankerline.api.models import MAX_MESSAGE_CHARS
from tankerline.nl.providers.pattern_provider import (
    EXCLUDE_FROM_FIRE,
    VERBLESS_PIN,
    PatternProvider,
)

#: The two rules as they were first written. Correct, and cubic.
ORIGINAL_EXCLUDE = r"\b(exclude|no)\b[^.]*\bon\b.*\bfire\b"
ORIGINAL_VERBLESS = r"^\s*[\w\- ]+\bto\b\s+[\w\- ]+\s*$"


def _seconds(message: str) -> float:
    started = time.perf_counter()
    PatternProvider().propose_constraints(message, aircraft_catalog=(), incident_catalog=())
    return time.perf_counter() - started


@pytest.mark.parametrize(
    "message",
    [
        pytest.param("a to" + " " * 1500 + "!", id="spaces-after-to"),
        pytest.param("a " + "to " * 500 + "!", id="repeated-to"),
        pytest.param("no " * 500 + "on " * 500, id="no-and-on-without-fire"),
    ],
)
def test_a_padded_message_is_parsed_quickly(message: str) -> None:
    """Milliseconds now. The first and last took about two seconds each at this length, and
    eight times as long for every doubling."""
    assert _seconds(message) < 0.5


def _agree(original: str, rewritten: str, words: tuple[str, ...], length: int) -> tuple[int, int]:
    """Compare two patterns on every clause built from ``words``; (clauses, matches)."""
    clauses = matches = 0
    for size in range(1, length + 1):
        for combination in itertools.product(words, repeat=size):
            # The provider strips each clause and splits on full stops and newlines.
            clause = "".join(combination).strip()
            expected = bool(re.search(original, clause))
            assert bool(re.search(rewritten, clause)) is expected, repr(clause)
            clauses += 1
            matches += expected
    return clauses, matches


def test_the_faster_exclusion_rule_reads_every_clause_the_same_way() -> None:
    clauses, matches = _agree(
        ORIGINAL_EXCLUDE, EXCLUDE_FROM_FIRE, ("no", "exclude", "on", "fire", " ", "-", "x"), 6
    )
    assert 0 < matches < clauses


def test_the_faster_verbless_rule_reads_every_clause_the_same_way() -> None:
    clauses, matches = _agree(
        ORIGINAL_VERBLESS, VERBLESS_PIN, ("to", " ", "\t", "-", "a", "!", "é"), 6
    )
    assert 0 < matches < clauses


# --------------------------------------------------------------- the length limit


@pytest.fixture(scope="module")
def client():
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("path", "field"), [("/api/parse", "message"), ("/api/plan", "dispatcher_message")]
)
def test_a_message_over_the_limit_is_refused(client, path: str, field: str) -> None:
    at_limit = client.post(path, json={"seed": 13, field: "x" * MAX_MESSAGE_CHARS})
    over = client.post(path, json={"seed": 13, field: "x" * (MAX_MESSAGE_CHARS + 1)})
    assert at_limit.status_code == 200
    assert over.status_code == 422
    assert str(MAX_MESSAGE_CHARS) in str(over.json()["detail"])


def test_the_page_stops_typing_at_the_same_limit(client) -> None:
    page = client.get("/").text
    field = re.search(r'<input id="message"[^>]*>', page)
    assert field and f'maxlength="{MAX_MESSAGE_CHARS}"' in field.group(0)
