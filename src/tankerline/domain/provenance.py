"""Source records and field-level provenance.

Every operationally meaningful value either names its source or is explicitly flagged as an
assumption. Two rules are enforced mechanically rather than by convention:

1. A ``source_id`` that is not in the catalog is a load-time error.
2. A value whose source is UNVERIFIED may be *used*, but anything that renders it must
   flag it. ``SourceCatalog.unverified_among`` exists so no rendering path has to
   remember to check.
"""

from __future__ import annotations

from pathlib import Path
from typing import Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from tankerline.domain.enums import SourceType, VerificationStatus
from tankerline.paths import data_dir

DEFAULT_CATALOG_PATH = data_dir() / "sources" / "catalog.yaml"


class SourceRecord(BaseModel):
    """One citable source."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_id: str
    authority: str
    document_title: str
    document_version: str = ""
    publication_date: str = ""
    url: str = ""
    page_or_section: str = ""
    jurisdiction: str = ""
    source_type: SourceType
    retrieved_at: str
    verification_status: VerificationStatus
    supports_fields: tuple[str, ...] = ()
    notes: str = ""

    #: Whether a numeric aircraft performance figure may be taken from this source.
    #:
    #: False for an operator interview. Someone describing a typical sortie as "four to
    #: five hours" is corroborating context, and building a fuel budget on it would turn a
    #: recollection into a limit. The restriction is a field rather than a note because a
    #: note cannot be tested, and tests/test_provenance_and_config.py asserts that no
    #: parameter draws its value from a record where this is False.
    use_as_aircraft_specification: bool = True

    #: Who confirmed this source against the document text, and when. Present only for
    #: VERIFIED records. This codebase's author has not personally read the CISRM or
    #: PMS 505 documents; recording the verifier keeps a transcription from being mistaken
    #: for an independent reading.
    verified_by: str | None = None
    verified_on: str | None = None

    #: Per-rule page citations, so a rule cites its own page rather than a chapter range.
    page_map: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _verified_records_name_their_verifier(self) -> Self:
        if self.verification_status is VerificationStatus.VERIFIED and not self.verified_by:
            raise ValueError(
                f"source {self.source_id!r} is VERIFIED but names no verifier; "
                "a verification with no verifier is not a verification"
            )
        return self

    def page_for(self, rule_key: str) -> str:
        """Return the specific page for a rule, falling back to the record's page range."""
        return self.page_map.get(rule_key, self.page_or_section)


class Citation(BaseModel):
    """A pointer from one rule or constraint to one page of one source."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_id: str
    page: str = ""

    def __str__(self) -> str:
        return f"{self.source_id} p.{self.page}" if self.page else self.source_id


class SourceCatalog(BaseModel):
    """The closed set of sources a scenario may cite."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    sources: tuple[SourceRecord, ...]

    @classmethod
    def load(cls, path: Path | None = None) -> SourceCatalog:
        raw = yaml.safe_load((path or DEFAULT_CATALOG_PATH).read_text(encoding="utf-8"))
        return cls.model_validate(raw)

    def by_id(self, source_id: str) -> SourceRecord:
        for source in self.sources:
            if source.source_id == source_id:
                return source
        raise KeyError(
            f"unknown source_id {source_id!r}; add it to the catalog rather than citing "
            "a source the project cannot describe"
        )

    def require_known(self, source_ids: object) -> None:
        """Raise if any of ``source_ids`` is absent from the catalog."""
        if isinstance(source_ids, str):
            source_ids = [source_ids]
        for source_id in source_ids:  # type: ignore[union-attr]
            self.by_id(source_id)

    def unverified_among(self, source_ids: object) -> tuple[str, ...]:
        """Return those ``source_ids`` whose source is UNVERIFIED.

        Anything rendering a value calls this rather than checking each record by hand, so
        an UNVERIFIED source can never be presented as authoritative by omission.
        """
        if isinstance(source_ids, str):
            source_ids = [source_ids]
        return tuple(
            source_id
            for source_id in source_ids  # type: ignore[union-attr]
            if self.by_id(source_id).verification_status is VerificationStatus.UNVERIFIED
        )


class Provenanced(BaseModel):
    """Mixin giving a record field-level provenance.

    ``field_sources`` carries *overrides only*. A field absent from it inherits the
    scenario-wide ``default_field_source``, which is what keeps synthetic scenarios from
    drowning in boilerplate.
    """

    model_config = ConfigDict(extra="forbid")

    source_ids: tuple[str, ...] = ()
    field_sources: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    assumption_flags: tuple[str, ...] = ()

    def sources_for(self, field_name: str, default_field_source: str) -> tuple[str, ...]:
        """Resolve which sources back one field."""
        return self.field_sources.get(field_name) or (default_field_source,)

    def all_cited_sources(self, default_field_source: str) -> tuple[str, ...]:
        cited = set(self.source_ids) | {default_field_source}
        for sources in self.field_sources.values():
            cited.update(sources)
        return tuple(sorted(cited))


class DerivedValue(BaseModel):
    """A computed value that retains its inputs and method.

    A derived number with no recorded derivation is indistinguishable from a guess, so the
    method and inputs travel with the value rather than living in a comment.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: float
    calculation_method: str
    calculation_inputs: dict[str, float] = Field(default_factory=dict)
    field_sources: dict[str, tuple[str, ...]] = Field(default_factory=dict)
