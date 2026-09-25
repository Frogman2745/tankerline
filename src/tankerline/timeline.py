"""Official light times, low-light bands, and the SEAT sunset deadline.

Airtanker dispatch uses the official sunrise, start-up, cutoff and sunset times of the
airtanker base NEAREST THE FIRE (CA_CISRM_2026 p.90). Those are scenario inputs. An
astronomical computation is a fallback that always flags itself -- an official cutoff is a
policy decision, and a sun angle is not the same kind of thing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from tankerline.config.parameters import OpsParameters
from tankerline.domain.enums import SiteType
from tankerline.domain.incident import Incident
from tankerline.domain.scenario import LightTimes, Scenario
from tankerline.domain.site import Site
from tankerline.geo import distance_nm

#: Site types that carry official airtanker light times.
LIGHT_TIME_SITE_TYPES = frozenset({SiteType.AIRTANKER_BASE, SiteType.AIRTANKER_RELOAD_BASE})


class MissingLightTimesError(ValueError):
    """Raised when an incident has no official light times and no fallback is permitted."""


@dataclass(frozen=True, slots=True)
class IncidentLightWindow:
    """Resolved light times governing one incident, and where they came from."""

    incident_id: str
    base_site_id: str
    base_distance_nm: float
    sunrise: datetime
    start_up: datetime
    cutoff: datetime
    sunset: datetime
    is_computed_fallback: bool
    assumption_flags: tuple[str, ...] = ()

    def seat_deadline(self, grace_minutes: int) -> datetime:
        """Latest moment a SEAT may still be airborne before it must be on the ground."""
        return self.sunset + timedelta(minutes=grace_minutes)

    def is_in_low_light_band(self, moment: datetime, band_minutes: int) -> bool:
        """Whether ``moment`` falls within the band either side of sunrise or sunset."""
        band = timedelta(minutes=band_minutes)
        return (
            self.sunrise - band <= moment <= self.sunrise + band
            or self.sunset - band <= moment <= self.sunset + band
        )

    def is_daylight(self, moment: datetime) -> bool:
        """Whether ``moment`` falls inside the operating window."""
        return self.start_up <= moment <= self.cutoff


def nearest_light_time_base(
    incident: Incident,
    sites: tuple[Site, ...],
    params: OpsParameters,
) -> tuple[Site, float] | None:
    """The airtanker base nearest the fire, with its distance.

    Only bases carrying coordinates are considered: a base whose position has not been
    ingested from the FAA dataset cannot be measured against, and guessing where it is
    would be worse than admitting the gap.
    """
    # wing=None on purpose: this asks which base is NEAREST, not how an aircraft would
    # route there. Inflating every candidate by the same factor changes the number without
    # changing the answer, and there is no aircraft here whose wing type to use.
    candidates = [
        site for site in sites if site.site_type in LIGHT_TIME_SITE_TYPES and site.has_coordinates
    ]
    if not candidates:
        return None
    nearest = min(
        candidates,
        key=lambda s: distance_nm(
            (incident.latitude, incident.longitude),
            (s.latitude, s.longitude),  # type: ignore[arg-type]
            params,
        ),
    )
    return nearest, distance_nm(
        (incident.latitude, incident.longitude),
        (nearest.latitude, nearest.longitude),  # type: ignore[arg-type]
        params,
    )


def resolve_light_window(
    incident: Incident,
    scenario: Scenario,
    params: OpsParameters,
) -> IncidentLightWindow:
    """Resolve the light times governing one incident.

    Raises when no official times exist and the configuration forbids a computed fallback,
    rather than inventing a cutoff.
    """
    nearest = nearest_light_time_base(incident, scenario.sites, params)
    if nearest is None:
        raise MissingLightTimesError(
            f"incident {incident.incident_id!r} has no airtanker base with coordinates to "
            "take official light times from. Ingest FAA coordinates for at least one "
            "airtanker base, or supply light times directly."
        )

    base, base_distance = nearest
    official = scenario.light_times_for_base(base.site_id)

    if official is None:
        if not params.allow_computed_light_fallback:
            raise MissingLightTimesError(
                f"incident {incident.incident_id!r} resolves to base {base.site_id!r}, which "
                "has no official light times in this scenario, and computed fallbacks are "
                "disabled. Official times are a policy input, not an astronomical one."
            )
        raise MissingLightTimesError(
            f"incident {incident.incident_id!r} resolves to base {base.site_id!r}, which has "
            "no official light times. Phase 0 does not implement the astronomical fallback: "
            "shipping an unflagged approximation of a policy value would be worse than "
            "refusing. Supply official_light_times for this base."
        )

    return _window_from(incident, base.site_id, base_distance, official)


def _window_from(
    incident: Incident,
    base_site_id: str,
    base_distance: float,
    official: LightTimes,
) -> IncidentLightWindow:
    return IncidentLightWindow(
        incident_id=incident.incident_id,
        base_site_id=base_site_id,
        base_distance_nm=base_distance,
        sunrise=official.sunrise,
        start_up=official.start_up,
        cutoff=official.cutoff,
        sunset=official.sunset,
        is_computed_fallback=official.is_computed_fallback,
        assumption_flags=official.assumption_flags,
    )


def resolve_all_light_windows(
    scenario: Scenario,
    params: OpsParameters,
) -> dict[str, IncidentLightWindow]:
    """Light windows for every incident in the scenario, keyed by incident id."""
    return {
        incident.incident_id: resolve_light_window(incident, scenario, params)
        for incident in scenario.incidents
    }
