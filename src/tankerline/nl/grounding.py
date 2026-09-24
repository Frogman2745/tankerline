"""Turning a model's references into scenario identifiers, or refusing to.

This is the boundary the architecture principle actually lives on. The model proposes
strings; nothing it says reaches the solver until a reference resolves to something that
genuinely exists in the scenario.

Three outcomes, and the difference between them is the point:

* **Resolved** -- the reference names exactly one real aircraft or incident.
* **Ambiguous** -- it names more than one. Rejected. Picking the first match would be
  inventing a dispatcher's intent, and doing so silently is how a plan ends up carrying an
  instruction nobody gave.
* **Unresolved** -- it names nothing. Rejected, with the nearest real candidates reported
  so a human can see what the model probably meant.

Matching is deliberately conservative: exact identifier, then callsign, then incident name,
then a normalised form of those. There is no fuzzy or edit-distance matching, because a
near-miss on an aircraft identifier is exactly the case where guessing is most dangerous
and least detectable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from tankerline.domain.scenario import Scenario


class ResolutionMethod(StrEnum):
    EXACT_ID = "EXACT_ID"
    CALLSIGN = "CALLSIGN"
    NAME = "NAME"
    NORMALISED = "NORMALISED"
    AMBIGUOUS = "AMBIGUOUS"
    UNRESOLVED = "UNRESOLVED"


@dataclass(frozen=True, slots=True)
class Resolution:
    """What one reference resolved to, and how."""

    reference: str
    resolved_id: str | None
    method: ResolutionMethod
    candidates: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.resolved_id is not None

    def describe(self) -> str:
        if self.method is ResolutionMethod.AMBIGUOUS:
            return (
                f"{self.reference!r} matches {len(self.candidates)} records "
                f"({', '.join(self.candidates)}); it is not clear which was meant"
            )
        if self.method is ResolutionMethod.UNRESOLVED:
            near = f"; nearest known: {', '.join(self.candidates)}" if self.candidates else ""
            return f"{self.reference!r} does not name anything in this scenario{near}"
        return f"{self.reference!r} resolved to {self.resolved_id} by {self.method.value}"


def _normalise(text: str) -> str:
    """Lowercase, strip punctuation and spacing.

    Makes "T-101", "t101" and "T 101" the same token. Nothing more aggressive: this
    collapses formatting, never spelling.
    """
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def _resolve(reference: str, entries: tuple[tuple[str, tuple[str, ...]], ...]) -> Resolution:
    """Resolve ``reference`` against ``(identifier, aliases)`` pairs."""
    if not reference or not reference.strip():
        return Resolution(reference, None, ResolutionMethod.UNRESOLVED)

    reference = reference.strip()

    for identifier, _ in entries:
        if reference == identifier:
            return Resolution(reference, identifier, ResolutionMethod.EXACT_ID)

    # Alias match, tracked as a set so a reference matching one record several ways is not
    # mistaken for an ambiguity.
    alias_hits = {
        identifier
        for identifier, aliases in entries
        if any(reference == alias for alias in aliases)
    }
    if len(alias_hits) == 1:
        return Resolution(reference, alias_hits.pop(), ResolutionMethod.CALLSIGN)
    if len(alias_hits) > 1:
        return Resolution(reference, None, ResolutionMethod.AMBIGUOUS, tuple(sorted(alias_hits)))

    target = _normalise(reference)
    if target:
        normalised_hits = {
            identifier
            for identifier, aliases in entries
            if _normalise(identifier) == target
            or any(_normalise(alias) == target for alias in aliases)
        }
        if len(normalised_hits) == 1:
            return Resolution(reference, normalised_hits.pop(), ResolutionMethod.NORMALISED)
        if len(normalised_hits) > 1:
            return Resolution(
                reference, None, ResolutionMethod.AMBIGUOUS, tuple(sorted(normalised_hits))
            )

    return Resolution(
        reference,
        None,
        ResolutionMethod.UNRESOLVED,
        tuple(identifier for identifier, _ in entries[:5]),
    )


class ScenarioVocabulary:
    """The closed set of identifiers a parsed constraint may refer to."""

    def __init__(self, scenario: Scenario) -> None:
        self.scenario = scenario
        self._aircraft: tuple[tuple[str, tuple[str, ...]], ...] = tuple(
            (
                aircraft.aircraft_id,
                tuple(filter(None, (aircraft.callsign, aircraft.aircraft_model))),
            )
            for aircraft in scenario.aircraft
        )
        self._incidents: tuple[tuple[str, tuple[str, ...]], ...] = tuple(
            (incident.incident_id, (incident.incident_name,)) for incident in scenario.incidents
        )

    def aircraft_catalog(self) -> tuple[tuple[str, str], ...]:
        """``(id, label)`` pairs to show the model."""
        return tuple(
            (a.aircraft_id, f"{a.callsign} ({a.aircraft_category.value})")
            for a in self.scenario.aircraft
        )

    def incident_catalog(self) -> tuple[tuple[str, str], ...]:
        return tuple((i.incident_id, i.incident_name) for i in self.scenario.incidents)

    def resolve_aircraft(self, reference: str | None) -> Resolution | None:
        return None if reference is None else _resolve(reference, self._aircraft)

    def resolve_incident(self, reference: str | None) -> Resolution | None:
        return None if reference is None else _resolve(reference, self._incidents)
