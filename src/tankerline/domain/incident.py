"""Incidents and the demand cap that bounds what allocating to them is worth."""

from __future__ import annotations

from datetime import datetime

from pydantic import ConfigDict, Field

from tankerline.domain.enums import (
    AircraftCategory,
    AttackPhase,
    DemandCapSource,
    DemandCapUnit,
    MissionCapability,
    SupervisionRole,
    VisibilityCondition,
)
from tankerline.domain.provenance import Provenanced


class DemandCapRequiredError(ValueError):
    """Raised when an operational incident states no bound on how much it can absorb.

    Error code ``DEMAND_CAP_REQUIRED``.

    Without a cap, a value-weighted objective is unbounded per incident: the forty-thousandth
    gallon on the highest-value fire scores exactly as much as the first, so the optimizer
    concentrates every resource there. The two tempting escapes are both wrong. Leaving it
    uncapped produces artificial concentration; deriving gallons from acreage or incident
    level invents a delivery standard no source states. So an operational scenario that
    supplies no cap is rejected, and a synthetic scenario must declare its own.
    """


class DemandCap(Provenanced):
    """An explicit bound on how much delivery an incident can usefully absorb."""

    model_config = ConfigDict(extra="forbid")

    value: float = Field(gt=0.0)
    unit: DemandCapUnit
    source: DemandCapSource
    is_assumption: bool = False

    @property
    def saturates_objective(self) -> bool:
        """Whether this cap bounds the objective or bounds the assignment count.

        A cap in gallons saturates the value term directly. A cap in aircraft or sorties
        becomes a hard count constraint instead: converting those into gallons would
        require a payload assumption the cap's source never made.
        """
        return self.unit is DemandCapUnit.GALLONS


class Incident(Provenanced):
    """One wildfire incident at the decision time."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str
    incident_name: str
    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)
    jurisdiction: str

    incident_priority: int = Field(ge=1)
    attack_phase: AttackPhase = AttackPhase.INITIAL_ATTACK

    requested_missions: tuple[MissionCapability, ...] = ()

    #: The dispatcher's order. Satisfaction is scored as its own objective term rather
    #: than enforced, so a plan that fills the need with different iron is still legal.
    requested_aircraft_types: tuple[AircraftCategory, ...] = ()
    requested_aircraft_by_category: dict[AircraftCategory, int] = Field(default_factory=dict)
    requested_delivery_gallons: float | None = Field(default=None, gt=0.0)
    max_delivery_aircraft: int | None = Field(default=None, gt=0)

    #: An explicit cap, used only when nothing higher in the priority order is present.
    explicit_scenario_cap: DemandCap | None = None

    aircraft_currently_assigned: tuple[str, ...] = ()
    aircraft_currently_over_incident: tuple[str, ...] = ()

    congested_or_wui: bool = False
    visibility_condition: VisibilityCondition = VisibilityCondition.UNKNOWN
    turbulence_or_weather_complexity: bool = False

    #: Sustained surface wind over the incident, in knots.
    #:
    #: ``None`` means NOT REPORTED, not calm. The wind limit cannot be evaluated against a
    #: figure nobody supplied, so the constraint does not bind -- and that is an explicit
    #: modelling decision rather than an oversight. Reporting a plan as wind-compliant when
    #: no wind was ever given would be exactly the false assurance this model has just
    #: removed elsewhere. Scenarios that omit it get no wind check and the plan says so.
    sustained_wind_knots: float | None = Field(default=None, ge=0.0)

    #: Night operations require a request initiated by the IC or aerial supervisor and
    #: approved (CA_CISRM_2026 p.97). The supervision chart does not apply to night ops.
    night_ops_authorized: bool = False

    supervision_requested_by: tuple[SupervisionRole, ...] = ()

    #: Aircraft protected by an IC No Divert declaration (CA_CISRM_2026 p.79).
    no_divert_aircraft_ids: tuple[str, ...] = ()

    #: Groups incidents managed as one area of operation for aerial supervision. Two
    #: incidents share a supervisor only when they name the same group -- proximity alone
    #: never implies shared coverage.
    supervision_group_id: str | None = None

    status_as_of: datetime | None = None

    #: Relative weight of what is threatened. Weights that turn incident attributes into
    #: this score live in ops_parameters.yaml and are all TODO(SME).
    value_at_risk_score: float = Field(default=0.0, ge=0.0)

    def resolve_demand_cap(self, *, is_synthetic: bool) -> DemandCap:
        """Resolve the demand cap by priority, or refuse to proceed.

        Priority: requested_delivery_gallons, then requested_aircraft_by_category, then
        max_delivery_aircraft, then an explicit scenario cap.
        """
        if self.requested_delivery_gallons is not None:
            return DemandCap(
                value=self.requested_delivery_gallons,
                unit=DemandCapUnit.GALLONS,
                source=DemandCapSource.DISPATCH_ORDER,
                field_sources=self.field_sources,
            )
        if self.requested_aircraft_by_category:
            return DemandCap(
                value=float(sum(self.requested_aircraft_by_category.values())),
                unit=DemandCapUnit.AIRCRAFT,
                source=DemandCapSource.DISPATCH_ORDER,
                field_sources=self.field_sources,
            )
        if self.max_delivery_aircraft is not None:
            return DemandCap(
                value=float(self.max_delivery_aircraft),
                unit=DemandCapUnit.AIRCRAFT,
                source=DemandCapSource.DISPATCH_ORDER,
                field_sources=self.field_sources,
            )
        if self.explicit_scenario_cap is not None:
            return self.explicit_scenario_cap
        if is_synthetic:
            raise DemandCapRequiredError(
                f"DEMAND_CAP_REQUIRED: synthetic incident {self.incident_id!r} states no "
                "demand cap. The generator must supply an explicit, documented cap; it "
                "must never be derived from acreage, incident level or fire size."
            )
        raise DemandCapRequiredError(
            f"DEMAND_CAP_REQUIRED: incident {self.incident_id!r} states no requested "
            "gallons, requested aircraft, maximum delivery aircraft, or explicit cap. "
            "Allocation benefit cannot be left uncapped, and no defensible basis exists "
            "for inferring one from incident size."
        )
