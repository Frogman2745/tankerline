"""The audit record: what was decided, from what inputs, under which rules.

A plan without an audit record is an assertion. The record exists so a run can be
reproduced and challenged months later, by someone who was not there, using nothing but
what is written down.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from tankerline.domain.plan import AllocationResult


def digest_of(payload: object) -> str:
    """Stable SHA-256 of any JSON-serialisable payload."""
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def digest_of_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class AuditRecord(BaseModel):
    """An immutable record of one allocation run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    scenario_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    tankerline_version: str

    #: Digests pinning exactly which inputs and rules produced this result. Changing a
    #: parameter or a supervision rule changes a digest, so a result can never be
    #: attributed to the wrong configuration.
    scenario_digest: str
    ops_parameters_digest: str
    supervision_rules_digest: str
    source_catalog_digest: str

    solver_random_seed: int
    generator_seed: int | None = None

    result: AllocationResult

    #: Sources cited anywhere in this run whose verification status is UNVERIFIED.
    #: Surfaced at the top level so an audit reader meets them without going looking.
    unverified_sources_cited: tuple[str, ...] = ()

    #: Modelling assumptions in force for this run.
    assumptions: tuple[str, ...] = ()

    #: Human approval. Phase 0 records the field; nothing in Tankerline ever sets it
    #: automatically, because nothing in Tankerline is permitted to approve a plan.
    approved_by: str | None = None
    approved_at: datetime | None = None

    @property
    def is_approved(self) -> bool:
        return self.approved_by is not None

    def summary_line(self) -> str:
        status = self.result.optimized_plan.solver_status.value
        clean = "clean" if self.result.is_clean else "VIOLATIONS PRESENT"
        return (
            f"{self.scenario_id} @ {self.result.decision_time.isoformat()} "
            f"-> {status}, {len(self.result.optimized_plan.assignments)} assignments, "
            f"{len(self.result.deviations)} deviations, validation {clean}"
        )
