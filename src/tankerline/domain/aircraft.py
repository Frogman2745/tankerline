"""Aircraft records and the resolved state the solver is allowed to see."""

from __future__ import annotations

from datetime import datetime
from typing import Self

from pydantic import ConfigDict, Field, model_validator

from tankerline.domain.enums import (
    STATUS_ROLLUP,
    STATUSES_IMPLYING_HOME_BASE,
    SUPERVISION_ONLY_CATEGORIES,
    TACTICAL_CATEGORIES,
    AircraftCategory,
    AircraftStatus,
    DeliverySystem,
    Divertibility,
    ICSType,
    Material,
    MissionCapability,
    PayloadBasis,
    ResourceStatus,
    SeatLevel,
    SiteType,
    SupervisionRole,
)
from tankerline.domain.provenance import Provenanced


class Aircraft(Provenanced):
    """One aircraft, or one homogeneous subtype group.

    Aircraft are not interchangeable within a category. Two Type 1 helicopters with
    different tanks are two records, not one.
    """

    model_config = ConfigDict(extra="forbid")

    aircraft_id: str
    callsign: str
    owning_agency: str
    aircraft_model: str
    aircraft_category: AircraftCategory
    ics_type: ICSType | None = None

    home_base_id: str
    current_location_id: str | None = None
    current_latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    current_longitude: float | None = Field(default=None, ge=-180.0, le=180.0)

    current_status: AircraftStatus
    status_as_of: datetime
    available_at: datetime | None = None
    assigned_incident_id: str | None = None
    destination_id: str | None = None
    divertibility: Divertibility = Divertibility.UNKNOWN

    #: Crew duty time remaining. Phase 0 enforces one hard check -- the first sortie must
    #: fit. Full duty accounting is deferred to Phase 5.
    remaining_duty_minutes: int = Field(ge=0)

    #: True for crewed aircraft. The California general three-or-more-aircraft rule counts
    #: aircraft, so uncrewed platforms are excluded from that count.
    is_manned: bool = True

    #: Airtanker/pilot combination is initial-attack rated. False triggers a supervision
    #: requirement (CA_CISRM_2026 pp.89-90).
    ia_rated: bool | None = None
    foreign_government: bool = False
    seat_level: SeatLevel | None = None

    nominal_payload_gallons: float | None = Field(default=None, ge=0.0)
    effective_payload_gallons: float | None = Field(default=None, ge=0.0)
    payload_basis: PayloadBasis = PayloadBasis.ASSUMED

    delivery_system: DeliverySystem = DeliverySystem.NONE
    supported_materials: tuple[Material, ...] = ()
    mission_capabilities: tuple[MissionCapability, ...] = ()

    cruise_speed_knots: float | None = Field(default=None, gt=0.0)
    endurance_minutes: float | None = Field(default=None, gt=0.0)

    #: Necessary but not sufficient for night work. The incident's night_ops_authorized
    #: gate must also be open (CA_CISRM_2026 p.97).
    night_capable: bool = False

    supervision_roles: tuple[SupervisionRole, ...] = ()
    endorsements: tuple[str, ...] = ()
    compatible_site_types: tuple[SiteType, ...] = ()

    # ---------------------------------------------------------------- derived properties

    @property
    def resource_status(self) -> ResourceStatus:
        """Coarse movement state, rolled up from the detailed operational status."""
        return STATUS_ROLLUP[self.current_status]

    @property
    def is_supervision_only(self) -> bool:
        """True for aircraft whose purpose is supervision rather than delivery.

        Per NWCG_PMS_505_2025, supervision resources are distinct from tactical resources.
        These aircraft count toward the general three-or-more-aircraft rule but never as
        "other tactical aircraft" for the Level 2 SEAT rule.
        """
        return self.aircraft_category in SUPERVISION_ONLY_CATEGORIES

    @property
    def is_tactical_resource(self) -> bool:
        """True for helicopters, airtankers and scoopers (NWCG_PMS_505_2025)."""
        return self.aircraft_category in TACTICAL_CATEGORIES

    @property
    def payload_gallons(self) -> float:
        """Usable payload, preferring a scenario-specific value over the nominal one.

        A current load calculation is never replaced by nominal capacity.
        """
        if self.effective_payload_gallons is not None:
            return self.effective_payload_gallons
        return self.nominal_payload_gallons or 0.0

    def has_endorsement(self, endorsement: str) -> bool:
        return endorsement in self.endorsements

    # -------------------------------------------------------------------- invariants

    @model_validator(mode="after")
    def _location_is_known_or_explicit(self) -> Self:
        """Only AVAILABLE_AT_BASE may fall back to home base for its position.

        A home-base record is never proof of current availability there, so every other
        status must state where the aircraft actually is, or where it is heading.
        """
        if self.current_status in STATUSES_IMPLYING_HOME_BASE:
            return self
        has_position = (
            self.current_location_id is not None
            or (self.current_latitude is not None and self.current_longitude is not None)
            or self.destination_id is not None
        )
        if not has_position:
            raise ValueError(
                f"aircraft {self.aircraft_id!r} has status {self.current_status.value} but no "
                "current_location_id, coordinates, or destination_id; only "
                "AVAILABLE_AT_BASE may fall back to home_base_id"
            )
        return self

    @model_validator(mode="after")
    def _coordinates_are_paired(self) -> Self:
        if (self.current_latitude is None) != (self.current_longitude is None):
            raise ValueError(
                f"aircraft {self.aircraft_id!r} has only one of current_latitude/"
                "current_longitude; a half-coordinate is not a position"
            )
        return self

    @model_validator(mode="after")
    def _seat_level_belongs_to_seats(self) -> Self:
        if (
            self.seat_level is not None
            and self.aircraft_category is not AircraftCategory.SINGLE_ENGINE_AIRTANKER
        ):
            raise ValueError(
                f"aircraft {self.aircraft_id!r} declares seat_level but is a "
                f"{self.aircraft_category.value}; seat_level applies to SEATs only"
            )
        return self


class ResolvedAircraftState(Provenanced):
    """The only view of an aircraft the solver and validator may consume.

    Carries no status enum. The detailed ``AircraftStatus`` exists for display and audit,
    and letting the solver branch on it would smuggle presentation vocabulary into
    allocation logic. Everything the solver needs about *when* and *where* has already
    been resolved into these fields.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    aircraft_id: str
    aircraft: Aircraft

    #: Resolved starting position at the decision time.
    origin_latitude: float
    origin_longitude: float
    origin_site_id: str | None

    #: Earliest moment the aircraft can depart.
    available_at: datetime

    divertibility: Divertibility
    current_assignment: str | None
    remaining_duty_minutes: int

    @property
    def is_committed_elsewhere(self) -> bool:
        return self.current_assignment is not None
