"""Distance and transit time.

Phase 0 models no terrain, no airspace, no temporary flight restrictions and no routing.
Distance is great-circle, optionally scaled by a configured route factor. Every caller of
this module is therefore working with a deliberate simplification, and the README says so
under Limitations rather than leaving a reader to infer it.
"""

from __future__ import annotations

from math import asin, cos, radians, sin, sqrt

from tankerline.config.parameters import OpsParameters
from tankerline.domain.enums import WingType


def haversine_nm(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
    *,
    earth_radius_nm: float,
) -> float:
    """Great-circle distance in nautical miles."""
    phi1, phi2 = radians(lat1), radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = radians(lon2 - lon1)
    a = sin(d_phi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(d_lambda / 2) ** 2
    return 2 * earth_radius_nm * asin(sqrt(min(1.0, a)))


def distance_nm(
    origin: tuple[float, float],
    destination: tuple[float, float],
    params: OpsParameters,
    wing: WingType | None = None,
) -> float:
    """Distance between two points in nautical miles, as the given wing would fly it.

    ``wing=None`` means the great-circle distance with NO routing factor. That is the
    right answer for a geometric question -- "which airtanker base is nearest this fire"
    -- where inflating every candidate by the same multiplier changes the number without
    changing the answer, and where there is no aircraft whose wing type to use.

    Passing a wing applies that wing's factor, because a rotor following terrain and
    drainages does not fly the same track as a fixed wing crossing them.
    """
    raw = haversine_nm(
        origin[0],
        origin[1],
        destination[0],
        destination[1],
        earth_radius_nm=params.earth_radius_nm,
    )
    return raw if wing is None else raw * params.route_factor(wing)


def transit_minutes(distance: float, cruise_speed_knots: float) -> float:
    """Time to fly ``distance`` nautical miles at ``cruise_speed_knots``."""
    if cruise_speed_knots <= 0:
        raise ValueError("cruise speed must be positive to compute a transit time")
    return (distance / cruise_speed_knots) * 60.0
