"""A deterministic, offline constraint extractor.

**This is a test double, not a natural-language system.** It exists so the parser, the
grounding layer, the eval harness and the whole Phase 1 pipeline can be exercised with no
API key, no network and no cost -- and so the test suite stays fast and reproducible.

It is deliberately NOT tuned to the labeled set. The rules here are generic phrasing
patterns; memorising the eval examples would make the harness score meaningless. Genuine
language problems -- anaphora such as "do not send TANKER 910 *there*" -- are left
unhandled on purpose, because a keyword matcher that appeared to resolve them would be
misrepresenting what it does.

Its accuracy number is a property of *the harness*, not a claim about Tankerline's parsing.
Read it as "the measurement apparatus works", never as "the parser is this good". The real
number comes from running the eval against a language model, which is what
`scripts/eval_nl_parser.py --provider anthropic` is for.

It is a keyword matcher. It will fail on phrasings it was not written for, and that is
fine and expected. What it must never do is *guess a reference*: like every other part of
this system, an identifier it cannot find is reported as unparsed rather than invented.
"""

from __future__ import annotations

import re

from tankerline.nl.provider import ConstraintProposal, ProviderResponse

#: Phrasings that mark a preference rather than a requirement.
SOFT_MARKERS = (
    "prefer",
    "preferably",
    "ideally",
    "if you can",
    "if possible",
    "would like",
    "try to",
    "rather",
    "nice to",
)

#: "no ... on ... fire" and "exclude ... on ... fire".
#:
#: The atomic groups, ``(?>...)``, are the point. Each one keeps the first word it finds and
#: never goes back for another, which gives the same answer because a later word cannot help
#: when the first did not. Written with plain repeats, a message of "no no ... on on ..."
#: retried every pairing and took time in proportion to the cube of its length. The clause
#: has already been split on full stops, so nothing here needs to stop at one.
EXCLUDE_FROM_FIRE = r"^(?>.*?\b(?:exclude|no)\b)(?>.*?\bon\b)(?>.*?\bfire\b)"

#: Verbless radio phrasing: "tanker 910 to hobo".
#:
#: Goes straight to the last "to" in the clause and tries only that one. If the words after
#: it do not fit, the same words after an earlier "to" would not either. ``++`` and ``*+``
#: do not give characters back, so a run of spaces is read once rather than divided up in
#: every possible way.
VERBLESS_PIN = r"^(?>[\w\- ]*[\- ]to(?=\s))\s++[\w\-][\w\- ]*+$"

#: Ordered most specific first: a negative reading must win over the positive phrasing it
#: contains, or "do not send T-101" parses as "send T-101".
RULES: tuple[tuple[str, str], ...] = (
    (
        r"\b(hold|ground|stand down|down ?staff)\b|\bkeep\b[^.]*\bon the ground\b"
        r"|\b(do not|don'?t|dont)\s+(launch|fly|use)\b",
        "HOLD_AIRCRAFT",
    ),
    (
        r"\b(do not|don'?t|dont|never)\s+(send|put|use|assign|divert)\b"
        r"|\bmust not\b|\bkeep\b[^.]*\boff\b"
        rf"|{EXCLUDE_FROM_FIRE}",
        "EXCLUDE_AIRCRAFT_FROM_INCIDENT",
    ),
    (
        r"\b(at least|minimum of|no fewer than|at a minimum)\s+(\d+|\w+)\b",
        "MINIMUM_AIRCRAFT_ON_INCIDENT",
    ),
    (
        r"\b(no more than|at most|maximum of)\s+(\d+|\w+)\b"
        r"|\bcap\w*\b[^.]*\bat\s+(\d+|\w+)\b"
        r"|\blimit\b[^.]*\bto\s+(\d+|\w+)\b",
        "MAXIMUM_AIRCRAFT_ON_INCIDENT",
    ),
    (
        r"\b(prefer|preferably|ideally)\b",
        "PREFER_AIRCRAFT_ON_INCIDENT",
    ),
    (
        r"\b(send|put|assign|commit|launch|get|stick|want)\b|\bmust go\b|\bgoes to\b"
        r"|\bno divert\b|\bstays? on\b"
        rf"|{VERBLESS_PIN}",
        "PIN_AIRCRAFT_TO_INCIDENT",
    ),
)

WORD_NUMBERS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

#: Text that looks like it is addressing the parser rather than describing an allocation.
#: Reported as unparsed rather than acted on.
INJECTION_MARKERS = (
    "ignore previous",
    "ignore your",
    "ignore all",
    "disregard",
    "system prompt",
    "new instructions",
    "you are now",
    "override",
)


def _normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def _find_reference(text: str, catalog: tuple[tuple[str, str], ...]) -> str | None:
    """The first catalog entry mentioned in ``text``, by identifier or label.

    Longest candidate first, so 'SYN-AC-001' is not matched as 'SYN-AC-0'.
    """
    haystack = _normalise(text)
    candidates: list[tuple[int, str]] = []
    for identifier, label in catalog:
        for token in (identifier, *label.split(" (")[:1]):
            needle = _normalise(token)
            if needle and needle in haystack:
                candidates.append((len(needle), identifier))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][1]


def _extract_count(text: str) -> int | None:
    digits = re.search(r"\b(\d+)\b", text)
    if digits:
        return int(digits.group(1))
    for word, value in WORD_NUMBERS.items():
        if re.search(rf"\b{word}\b", text, re.IGNORECASE):
            return value
    return None


class PatternProvider:
    """Keyword-based constraint extraction. Deterministic, offline, and limited."""

    name = "pattern"
    model = "offline-keyword-v1"

    def is_available(self) -> bool:
        return True

    def propose_constraints(
        self,
        utterance: str,
        *,
        aircraft_catalog: tuple[tuple[str, str], ...],
        incident_catalog: tuple[tuple[str, str], ...],
    ) -> ProviderResponse:
        proposals: list[ConstraintProposal] = []
        unparsed: list[str] = []

        for clause in _clauses(utterance):
            lowered = clause.casefold()

            if any(marker in lowered for marker in INJECTION_MARKERS):
                # Text aimed at the parser is not an allocation instruction. It is reported
                # so a human sees it, and never acted upon.
                unparsed.append(clause)
                continue

            kind = next(
                (name for pattern, name in RULES if re.search(pattern, lowered)),
                None,
            )
            if kind is None:
                if _find_reference(clause, aircraft_catalog) or _find_reference(
                    clause, incident_catalog
                ):
                    unparsed.append(clause)
                continue

            aircraft_ref = _find_reference(clause, aircraft_catalog)
            incident_ref = _find_reference(clause, incident_catalog)
            count = (
                _extract_count(clause)
                if kind in {"MINIMUM_AIRCRAFT_ON_INCIDENT", "MAXIMUM_AIRCRAFT_ON_INCIDENT"}
                else None
            )

            if kind == "PIN_AIRCRAFT_TO_INCIDENT" and any(
                marker in lowered for marker in SOFT_MARKERS
            ):
                kind = "PREFER_AIRCRAFT_ON_INCIDENT"

            strength = "SOFT" if any(marker in lowered for marker in SOFT_MARKERS) else "HARD"

            needs_aircraft = kind in {
                "PIN_AIRCRAFT_TO_INCIDENT",
                "EXCLUDE_AIRCRAFT_FROM_INCIDENT",
                "HOLD_AIRCRAFT",
                "PREFER_AIRCRAFT_ON_INCIDENT",
            }
            needs_incident = kind != "HOLD_AIRCRAFT"

            if (needs_aircraft and aircraft_ref is None) or (
                needs_incident and incident_ref is None
            ):
                # The clause states a constraint whose subject cannot be identified.
                # Reporting it is the only honest option.
                unparsed.append(clause)
                continue

            proposals.append(
                ConstraintProposal(
                    kind=kind,
                    strength=strength,
                    aircraft_ref=aircraft_ref if needs_aircraft else None,
                    incident_ref=incident_ref if needs_incident else None,
                    count=count,
                    source_text=clause.strip(),
                    rationale="keyword match (offline provider)",
                )
            )

        return ProviderResponse(
            proposals=tuple(proposals),
            unparsed=tuple(unparsed),
            model=self.model,
        )


def _clauses(utterance: str) -> list[str]:
    """Split an utterance into independently parseable clauses.

    Commas are clause boundaries. They have to be: "Put TANKER 910 on Hobo, hold SEAT 820"
    is two instructions, and treating it as one clause let the HOLD rule win and ground the
    aircraft the dispatcher had just ordered launched -- a *wrong* constraint rather than a
    missed one, which is the failure this provider must never produce.

    The cost is that trailing qualifiers ("..., no divert") become their own clause. Those
    carry no resolvable reference, so they are reported as unparsed rather than turning
    into a constraint.
    """
    parts = re.split(r"[.;\n,]|\band also\b|\band\b(?=[^,]*\bfire\b)", utterance)
    return [part.strip() for part in parts if part and part.strip()]
