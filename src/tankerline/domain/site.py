"""Bases, reload points, dip sites and other service locations."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Self

from pydantic import ConfigDict, Field, model_validator

from tankerline.domain.enums import (
    SOURCE_UNSPECIFIED,
    AircraftCategory,
    ApprovedAircraftCode,
    IdProvenance,
    Material,
    SiteOperationalStatus,
    SiteType,
)
from tankerline.domain.provenance import Provenanced

#: Mapping from the CISRM p.107 approved-aircraft codes to the categories they admit.
#: The codes are the source's vocabulary; the categories are ours, so this table is the
#: single place the two meet.
CODE_TO_CATEGORIES: dict[ApprovedAircraftCode, frozenset[AircraftCategory]] = {
    ApprovedAircraftCode.S2: frozenset({AircraftCategory.MULTI_ENGINE_AIRTANKER}),
    ApprovedAircraftCode.L: frozenset({AircraftCategory.MULTI_ENGINE_AIRTANKER}),
    ApprovedAircraftCode.M: frozenset({AircraftCategory.MAFFS}),
    ApprovedAircraftCode.S: frozenset({AircraftCategory.SINGLE_ENGINE_AIRTANKER}),
    ApprovedAircraftCode.V: frozenset({AircraftCategory.VLAT}),
}


class AvailabilityWindow(Provenanced):
    """A period during which a site can supply particular materials.

    Models statements like "out of retardant until 1400". Treated as a hard constraint:
    a refill outside every window for the material in question is not legal.
    """

    model_config = ConfigDict(extra="forbid")

    start: datetime
    end: datetime
    materials: tuple[Material, ...]

    @model_validator(mode="after")
    def _window_is_ordered(self) -> Self:
        if self.end <= self.start:
            raise ValueError(f"availability window ends ({self.end}) at or before it starts")
        return self

    def covers(self, moment: datetime, material: Material) -> bool:
        return material in self.materials and self.start <= moment <= self.end


class Site(Provenanced):
    """A base, reload point, dip site, or other service location.

    Coordinates for airports come from the FAA NASR APT_BASE dataset, joined on ARPT_ID.
    They are never recalled from memory or approximated.
    """

    model_config = ConfigDict(extra="forbid")

    site_id: str
    site_name: str
    site_type: SiteType

    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)

    operational_status: SiteOperationalStatus = SiteOperationalStatus.UNKNOWN
    status_as_of: datetime | None = None
    temporary_site: bool = False

    available_materials: tuple[Material, ...] = ()

    #: Approved-aircraft codes from the CISRM base tables.
    #:
    #: ``None``               - not an airtanker/reload base, so the concept does not apply.
    #: ``SOURCE_UNSPECIFIED`` - the source table's cell is BLANK (Bishop/BIH). Routing
    #:                          refuses to decide compatibility and says why, rather than
    #:                          inventing either a restriction or a permission.
    #: a tuple of codes       - the approved set as printed.
    approved_aircraft_codes: (
        tuple[ApprovedAircraftCode, ...] | Literal["SOURCE_UNSPECIFIED"] | None
    ) = None

    compatible_aircraft_categories: tuple[AircraftCategory, ...] = ()
    compatible_aircraft_models: tuple[str, ...] = ()
    maximum_helicopter_type: str | None = None

    service_rate_gallons_per_minute: float | None = None

    #: Minutes to reload one aircraft of each category AT THIS BASE. Overrides the
    #: category default in ops_parameters. Empty means "use the default", never "instant".
    #:
    #: Per base because reload time is a property of the pit and the ramp as much as of
    #: the aircraft: a VLAT at a base built for SEATs is not the same twelve minutes as a
    #: VLAT at a base equipped for it.
    reload_service_minutes: dict[AircraftCategory, float] = Field(default_factory=dict)
    simultaneous_aircraft_capacity: int | None = Field(default=None, ge=0)

    availability_windows: tuple[AvailabilityWindow, ...] = ()
    restrictions: tuple[str, ...] = ()

    #: Verbatim label from the source table, preserved with its original typography.
    source_label: str | None = None
    faa_arpt_id: str | None = None
    faa_site_no: str | None = None
    icao_id: str | None = None
    gacc: str | None = None
    agency: str | None = None
    id_provenance: IdProvenance = IdProvenance.TRANSCRIBED_FROM_SOURCE

    @property
    def compatibility_is_unspecified(self) -> bool:
        """True when the source left the approved-aircraft cell blank."""
        return self.approved_aircraft_codes == SOURCE_UNSPECIFIED

    @property
    def has_coordinates(self) -> bool:
        return self.latitude is not None and self.longitude is not None

    def categories_from_codes(self) -> frozenset[AircraftCategory] | None:
        """Categories admitted by the approved codes, or ``None`` when unspecified."""
        if self.approved_aircraft_codes is None or self.compatibility_is_unspecified:
            return None
        admitted: set[AircraftCategory] = set()
        for code in self.approved_aircraft_codes:
            admitted |= CODE_TO_CATEGORIES[code]
        return frozenset(admitted)

    def supplies(self, material: Material, at: datetime | None = None) -> bool:
        """Whether the site can supply ``material``, honouring availability windows."""
        if material not in self.available_materials:
            return False
        windows = [w for w in self.availability_windows if material in w.materials]
        if not windows or at is None:
            return True
        return any(w.covers(at, material) for w in windows)

    @model_validator(mode="after")
    def _derived_categories_agree_with_codes(self) -> Self:
        """Reject a record whose stated categories contradict its approved codes."""
        admitted = self.categories_from_codes()
        if admitted is None or not self.compatible_aircraft_categories:
            return self
        contradictions = set(self.compatible_aircraft_categories) - admitted
        if contradictions:
            raise ValueError(
                f"site {self.site_id!r} lists compatible categories "
                f"{sorted(c.value for c in contradictions)} that its approved codes "
                f"{[c.value for c in self.approved_aircraft_codes or ()]} do not admit"
            )
        return self
