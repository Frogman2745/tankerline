"""Distance and transit time.

Phase 0 models no terrain, no airspace, no temporary flight restrictions and no routing.
Distance is great-circle, optionally scaled by a configured route factor. Every caller of
this module is therefore working with a deliberate simplification, and the README says so
under Limitations rather than leaving a reader to infer it.
"""

from __future__ import annotations

from math import asin, cos, radians, sin, sqrt

from tankerline.config.parameters import OpsParameters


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
) -> float:
    """Configured distance between two points, in nautical miles."""
    raw = haversine_nm(
        origin[0],
        origin[1],
        destination[0],
        destination[1],
        earth_radius_nm=params.earth_radius_nm,
    )
    return raw * params.route_factor


def transit_minutes(distance: float, cruise_speed_knots: float) -> float:
    """Time to fly ``distance`` nautical miles at ``cruise_speed_knots``."""
    if cruise_speed_knots <= 0:
        raise ValueError("cruise speed must be positive to compute a transit time")
    return (distance / cruise_speed_knots) * 60.0
