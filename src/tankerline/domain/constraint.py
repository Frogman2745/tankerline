"""Dispatcher constraints: the human's instructions to the allocator.

In Phase 0 these are constructed directly. In Phase 1 an LLM parses dispatcher prose into
these same objects -- and because they are validated Pydantic models over a closed set of
kinds, a parse that produces nonsense fails at the boundary rather than reaching the
solver. The LLM proposes a constraint; it never proposes an assignment.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Self

from pydantic import ConfigDict, model_validator

from tankerline.domain.provenance import Provenanced


class ConstraintKind(StrEnum):
    """The closed set of instructions a dispatcher can give the allocator."""

    #: This aircraft must be assigned to this incident.
    PIN_AIRCRAFT_TO_INCIDENT = "PIN_AIRCRAFT_TO_INCIDENT"
    #: This aircraft must not be assigned to this incident.
    EXCLUDE_AIRCRAFT_FROM_INCIDENT = "EXCLUDE_AIRCRAFT_FROM_INCIDENT"
    #: This aircraft must not be assigned anywhere.
    HOLD_AIRCRAFT = "HOLD_AIRCRAFT"
    #: This incident must receive at least N delivery aircraft.
    MINIMUM_AIRCRAFT_ON_INCIDENT = "MINIMUM_AIRCRAFT_ON_INCIDENT"
    #: This incident must receive no more than N delivery aircraft.
    MAXIMUM_AIRCRAFT_ON_INCIDENT = "MAXIMUM_AIRCRAFT_ON_INCIDENT"
    #: Prefer assigning this aircraft to this incident, without requiring it.
    PREFER_AIRCRAFT_ON_INCIDENT = "PREFER_AIRCRAFT_ON_INCIDENT"


class ConstraintStrength(StrEnum):
    """Whether a constraint binds or merely leans.

    HARD constraints enter the model as assumption literals, so when a scenario is
    infeasible the solver can name the contradicting subset instead of shrugging.
    """

    HARD = "HARD"
    SOFT = "SOFT"


class DispatcherConstraint(Provenanced):
    """One instruction from the dispatcher."""

    model_config = ConfigDict(extra="forbid")

    constraint_id: str
    kind: ConstraintKind
    strength: ConstraintStrength

    aircraft_id: str | None = None
    incident_id: str | None = None
    count: int | None = None

    #: Weight applied when SOFT. Ignored when HARD.
    penalty: int = 0

    #: The dispatcher's own words, when this came from natural language (Phase 1).
    origin_text: str | None = None
    rationale: str | None = None

    @model_validator(mode="after")
    def _required_operands_present(self) -> Self:
        needs_aircraft = {
            ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT,
            ConstraintKind.EXCLUDE_AIRCRAFT_FROM_INCIDENT,
            ConstraintKind.HOLD_AIRCRAFT,
            ConstraintKind.PREFER_AIRCRAFT_ON_INCIDENT,
        }
        needs_incident = {
            ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT,
            ConstraintKind.EXCLUDE_AIRCRAFT_FROM_INCIDENT,
            ConstraintKind.PREFER_AIRCRAFT_ON_INCIDENT,
            ConstraintKind.MINIMUM_AIRCRAFT_ON_INCIDENT,
            ConstraintKind.MAXIMUM_AIRCRAFT_ON_INCIDENT,
        }
        needs_count = {
            ConstraintKind.MINIMUM_AIRCRAFT_ON_INCIDENT,
            ConstraintKind.MAXIMUM_AIRCRAFT_ON_INCIDENT,
        }
        if self.kind in needs_aircraft and not self.aircraft_id:
            raise ValueError(
                f"constraint {self.constraint_id!r} ({self.kind.value}) needs an aircraft_id"
            )
        if self.kind in needs_incident and not self.incident_id:
            raise ValueError(
                f"constraint {self.constraint_id!r} ({self.kind.value}) needs an incident_id"
            )
        if self.kind in needs_count and self.count is None:
            raise ValueError(f"constraint {self.constraint_id!r} ({self.kind.value}) needs a count")
        if self.count is not None and self.count < 0:
            raise ValueError(f"constraint {self.constraint_id!r} has a negative count")
        return self

    @model_validator(mode="after")
    def _soft_constraints_carry_a_penalty(self) -> Self:
        if self.strength is ConstraintStrength.SOFT and self.penalty <= 0:
            raise ValueError(
                f"constraint {self.constraint_id!r} is SOFT but carries no penalty; a soft "
                "constraint with zero weight has no effect and is almost certainly a mistake"
            )
        return self

    def describe(self) -> str:
        match self.kind:
            case ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT:
                return f"{self.aircraft_id} must go to {self.incident_id}"
            case ConstraintKind.EXCLUDE_AIRCRAFT_FROM_INCIDENT:
                return f"{self.aircraft_id} must not go to {self.incident_id}"
            case ConstraintKind.HOLD_AIRCRAFT:
                return f"{self.aircraft_id} is held and must not be assigned"
            case ConstraintKind.MINIMUM_AIRCRAFT_ON_INCIDENT:
                return f"{self.incident_id} must receive at least {self.count} aircraft"
            case ConstraintKind.MAXIMUM_AIRCRAFT_ON_INCIDENT:
                return f"{self.incident_id} must receive no more than {self.count} aircraft"
            case ConstraintKind.PREFER_AIRCRAFT_ON_INCIDENT:
                return f"{self.aircraft_id} is preferred on {self.incident_id}"
