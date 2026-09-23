"""Turning aircraft records into the resolved state the solver may consume.

This is the one place the detailed ``AircraftStatus`` is read. Everything downstream sees
only position, availability, divertibility, current assignment and remaining duty -- so no
allocation logic can branch on a vocabulary that exists for dispatchers and displays.
"""

from __future__ import annotations

from datetime import datetime

from tankerline.domain.aircraft import Aircraft, ResolvedAircraftState
from tankerline.domain.enums import STATUSES_IMPLYING_HOME_BASE, AircraftStatus, ResourceStatus
from tankerline.domain.scenario import Scenario

#: Statuses that remove an aircraft from allocation entirely.
EXCLUDED_STATUSES = frozenset(
    {
        AircraftStatus.MAINTENANCE,
        AircraftStatus.OUT_OF_SERVICE,
        AircraftStatus.UNKNOWN,
    }
)


class UnresolvablePositionError(ValueError):
    """Raised when an aircraft's position cannot be established without guessing."""


def resolve_position(aircraft: Aircraft, scenario: Scenario) -> tuple[float, float, str | None]:
    """Where the aircraft actually is at the decision time.

    Explicit coordinates win, then a named site or incident, then -- only for
    AVAILABLE_AT_BASE -- the home base. A home-base record is never proof of current
    availability there, so any other status without a position is an error rather than a
    default.
    """
    if aircraft.current_latitude is not None and aircraft.current_longitude is not None:
        return aircraft.current_latitude, aircraft.current_longitude, aircraft.current_location_id

    for location_id in (aircraft.current_location_id, aircraft.destination_id):
        if location_id is None:
            continue
        for site in scenario.sites:
            if site.site_id == location_id and site.has_coordinates:
                return site.latitude, site.longitude, site.site_id  # type: ignore[return-value]
        for incident in scenario.incidents:
            if incident.incident_id == location_id:
                return incident.latitude, incident.longitude, incident.incident_id

    if aircraft.current_status in STATUSES_IMPLYING_HOME_BASE:
        home = scenario.site(aircraft.home_base_id)
        if home.has_coordinates:
            return home.latitude, home.longitude, home.site_id  # type: ignore[return-value]
        raise UnresolvablePositionError(
            f"aircraft {aircraft.aircraft_id!r} is AVAILABLE_AT_BASE at {home.site_id!r}, which "
            "has no coordinates. Ingest FAA coordinates for that base rather than "
            "approximating its position."
        )

    raise UnresolvablePositionError(
        f"aircraft {aircraft.aircraft_id!r} has status {aircraft.current_status.value} and no "
        "resolvable position. Only AVAILABLE_AT_BASE may fall back to home base."
    )


def resolve_availability(aircraft: Aircraft, decision_time: datetime) -> datetime:
    """The earliest moment this aircraft can depart."""
    if aircraft.available_at is None:
        return decision_time
    return max(aircraft.available_at, decision_time)


def resolve_state(aircraft: Aircraft, scenario: Scenario) -> ResolvedAircraftState:
    latitude, longitude, site_id = resolve_position(aircraft, scenario)
    return ResolvedAircraftState(
        aircraft_id=aircraft.aircraft_id,
        aircraft=aircraft,
        origin_latitude=latitude,
        origin_longitude=longitude,
        origin_site_id=site_id,
        available_at=resolve_availability(aircraft, scenario.decision_time),
        divertibility=aircraft.divertibility,
        current_assignment=aircraft.assigned_incident_id,
        remaining_duty_minutes=aircraft.remaining_duty_minutes,
        source_ids=aircraft.source_ids,
        field_sources=aircraft.field_sources,
        assumption_flags=aircraft.assumption_flags,
    )


def allocatable_states(scenario: Scenario) -> tuple[ResolvedAircraftState, ...]:
    """Every aircraft available for allocation, resolved.

    Aircraft in maintenance, out of service, or of unknown status are excluded rather than
    optimistically assumed available.
    """
    return tuple(
        resolve_state(aircraft, scenario)
        for aircraft in scenario.aircraft
        if aircraft.current_status not in EXCLUDED_STATUSES
        and aircraft.resource_status is not ResourceStatus.UNAVAILABLE
        and not aircraft.is_supervision_only
    )


def delivery_aircraft(scenario: Scenario) -> tuple[Aircraft, ...]:
    return tuple(a for a in scenario.aircraft if not a.is_supervision_only)
