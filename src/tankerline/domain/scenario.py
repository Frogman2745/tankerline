"""The scenario: everything on the board at the decision time."""

from __future__ import annotations

from datetime import datetime
from typing import Self

from pydantic import ConfigDict, Field, model_validator

from tankerline.domain.aircraft import Aircraft
from tankerline.domain.constraint import DispatcherConstraint
from tankerline.domain.enums import PolicyProfile, ScopeType
from tankerline.domain.incident import Incident
from tankerline.domain.provenance import Provenanced
from tankerline.domain.site import Site
from tankerline.domain.supervision import SupervisionResource

SYNTHETIC_SOURCE_ID = "SYNTHETIC_SCENARIO"


class LightTimes(Provenanced):
    """Official light times for one airtanker base on the scenario date.

    Airtanker dispatch uses the official sunrise, start-up, cutoff and sunset times of the
    airtanker base NEAREST THE FIRE (CA_CISRM_2026 p.90). These are scenario inputs.
    Astronomically computed times are a fallback only, and one that always flags itself:
    an official cutoff is a policy decision, and recomputing it from celestial mechanics
    silently substitutes a different kind of thing.
    """

    model_config = ConfigDict(extra="forbid")

    base_site_id: str
    sunrise: datetime
    start_up: datetime
    cutoff: datetime
    sunset: datetime

    #: True when these times were computed rather than taken from the official schedule.
    is_computed_fallback: bool = False

    @model_validator(mode="after")
    def _times_are_ordered(self) -> Self:
        if not (self.sunrise <= self.start_up and self.cutoff <= self.sunset):
            raise ValueError(
                f"light times for {self.base_site_id!r} are out of order: expected "
                "sunrise <= start_up and cutoff <= sunset"
            )
        if self.sunrise >= self.sunset:
            raise ValueError(
                f"light times for {self.base_site_id!r} have sunrise at or after sunset"
            )
        return self

    @model_validator(mode="after")
    def _computed_times_flag_themselves(self) -> Self:
        if (
            self.is_computed_fallback
            and "LIGHT_TIMES_COMPUTED_NOT_OFFICIAL" not in self.assumption_flags
        ):
            raise ValueError(
                f"light times for {self.base_site_id!r} are a computed fallback but carry no "
                "LIGHT_TIMES_COMPUTED_NOT_OFFICIAL assumption flag"
            )
        return self


class Scenario(Provenanced):
    """One initial aircraft allocation snapshot at t=0.

    Not a dispatch day. The scenario describes what is on the board at a single decision
    time, and the plan answers where the aircraft should go from there.
    """

    model_config = ConfigDict(extra="forbid")

    scenario_id: str
    scope_type: ScopeType = ScopeType.T0_ALLOCATION_SNAPSHOT

    #: The moment the allocation decision is made. t=0.
    decision_time: datetime
    #: Window over which delivered capacity is scored. Replaces the old planning horizon,
    #: which contradicted the scoring window it was supposed to bound.
    evaluation_window_minutes: int = Field(gt=0)

    jurisdiction_policy_profile: PolicyProfile = PolicyProfile.CALIFORNIA_CISRM_2026
    supervision_constraints_enabled: bool = True

    #: When true, OVERHEAD_REQUIRED supervision degrades to a heavy penalty and the
    #: resulting plan is labelled NONCOMPLIANT_EXPLORATORY. Relaxation is always visible.
    allow_policy_relaxation: bool = False

    incidents: tuple[Incident, ...] = ()
    aircraft: tuple[Aircraft, ...] = ()
    sites: tuple[Site, ...] = ()
    supervision_resources: tuple[SupervisionResource, ...] = ()
    dispatcher_constraints: tuple[DispatcherConstraint, ...] = ()

    #: Official light times, keyed by airtanker base site id.
    official_light_times: tuple[LightTimes, ...] = ()

    #: Scenario-wide default source. Per-field overrides are needed only where a value
    #: differs from this, which is what keeps synthetic scenarios readable.
    default_field_source: str = SYNTHETIC_SOURCE_ID
    assumptions: tuple[str, ...] = ()

    @property
    def is_synthetic(self) -> bool:
        return self.default_field_source == SYNTHETIC_SOURCE_ID

    @property
    def window_end(self) -> datetime:
        from datetime import timedelta

        return self.decision_time + timedelta(minutes=self.evaluation_window_minutes)

    def incident(self, incident_id: str) -> Incident:
        for incident in self.incidents:
            if incident.incident_id == incident_id:
                return incident
        raise KeyError(f"unknown incident_id {incident_id!r}")

    def aircraft_by_id(self, aircraft_id: str) -> Aircraft:
        for craft in self.aircraft:
            if craft.aircraft_id == aircraft_id:
                return craft
        raise KeyError(f"unknown aircraft_id {aircraft_id!r}")

    def site(self, site_id: str) -> Site:
        for site in self.sites:
            if site.site_id == site_id:
                return site
        raise KeyError(f"unknown site_id {site_id!r}")

    def supervision_resource(self, resource_id: str) -> SupervisionResource:
        for resource in self.supervision_resources:
            if resource.supervision_resource_id == resource_id:
                return resource
        raise KeyError(f"unknown supervision_resource_id {resource_id!r}")

    def light_times_for_base(self, base_site_id: str) -> LightTimes | None:
        for entry in self.official_light_times:
            if entry.base_site_id == base_site_id:
                return entry
        return None

    # -------------------------------------------------------------------- invariants

    @model_validator(mode="after")
    def _identifiers_are_unique(self) -> Self:
        for label, ids in (
            ("incident", [i.incident_id for i in self.incidents]),
            ("aircraft", [a.aircraft_id for a in self.aircraft]),
            ("site", [s.site_id for s in self.sites]),
            (
                "supervision resource",
                [r.supervision_resource_id for r in self.supervision_resources],
            ),
        ):
            duplicates = {i for i in ids if ids.count(i) > 1}
            if duplicates:
                raise ValueError(f"duplicate {label} ids: {sorted(duplicates)}")
        return self

    @model_validator(mode="after")
    def _references_resolve(self) -> Self:
        site_ids = {s.site_id for s in self.sites}
        aircraft_ids = {a.aircraft_id for a in self.aircraft}
        incident_ids = {i.incident_id for i in self.incidents}

        for craft in self.aircraft:
            if craft.home_base_id not in site_ids:
                raise ValueError(
                    f"aircraft {craft.aircraft_id!r} names home_base_id "
                    f"{craft.home_base_id!r}, which is not a site in this scenario"
                )
            if (
                craft.current_location_id
                and craft.current_location_id not in site_ids | incident_ids
            ):
                raise ValueError(
                    f"aircraft {craft.aircraft_id!r} names current_location_id "
                    f"{craft.current_location_id!r}, which is neither a site nor an incident"
                )
            if craft.assigned_incident_id and craft.assigned_incident_id not in incident_ids:
                raise ValueError(
                    f"aircraft {craft.aircraft_id!r} names assigned_incident_id "
                    f"{craft.assigned_incident_id!r}, which is not an incident"
                )

        for incident in self.incidents:
            unknown = set(incident.no_divert_aircraft_ids) - aircraft_ids
            if unknown:
                raise ValueError(
                    f"incident {incident.incident_id!r} declares No Divert for unknown "
                    f"aircraft {sorted(unknown)}"
                )

        for entry in self.official_light_times:
            if entry.base_site_id not in site_ids:
                raise ValueError(
                    f"official light times name base {entry.base_site_id!r}, which is not a site"
                )
        return self

    @model_validator(mode="after")
    def _policy_profile_is_implemented(self) -> Self:
        if self.jurisdiction_policy_profile is not PolicyProfile.CALIFORNIA_CISRM_2026:
            raise ValueError(
                f"policy profile {self.jurisdiction_policy_profile.value} is declared but not "
                "implemented in Phase 0. Its supervision rules differ materially from the "
                "California profile -- approximating one with the other would be a policy "
                "error, so the scenario is refused rather than silently mis-ruled."
            )
        return self
