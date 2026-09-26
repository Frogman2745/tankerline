"""How much an aircraft could deliver to an incident inside the evaluation window.

Everything here is computed BEFORE the solve and enters the CP-SAT model as a constant.
That is the decision that keeps the model boolean and fast: sortie counts are derived from
distance, duty, light and turnaround, never searched over. Phase 5's rolling-horizon
re-planner is where sortie sequencing becomes a decision.

    first_arrival = max(decision_time, available_at) + mobilization + transit(origin -> fire)

    cycle_time    = transit(fire -> nearest compatible refill)
                  + service
                  + transit(refill -> fire)
                  + turnaround

    window_end    = min(evaluation window end,
                        light cutoff, or SEAT sunset + grace,
                        duty bound,
                        endurance bound)

    sorties       = 1 + floor((window_end - first_arrival) / cycle_time)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from math import floor

from tankerline.config.parameters import OpsParameters
from tankerline.domain.aircraft import Aircraft, ResolvedAircraftState
from tankerline.domain.enums import AircraftCategory, MissionCapability, wing_type_of
from tankerline.domain.incident import Incident
from tankerline.domain.site import Site
from tankerline.geo import distance_nm, transit_minutes
from tankerline.routing import RefillOption, nearest_refill_site, recovery_site
from tankerline.timeline import IncidentLightWindow


class MissingCruiseSpeedError(ValueError):
    """An aircraft record carries no cruise speed and none may be assumed."""


class Ineligibility(StrEnum):
    """Why an aircraft cannot work an incident at all."""

    NONE = "NONE"
    OUT_OF_RANGE = "OUT_OF_RANGE"
    NO_COMPATIBLE_REFILL_SITE = "NO_COMPATIBLE_REFILL_SITE"
    REFILL_COMPATIBILITY_UNKNOWN = "REFILL_COMPATIBILITY_UNKNOWN"
    ARRIVES_AFTER_WINDOW = "ARRIVES_AFTER_WINDOW"
    INSUFFICIENT_DUTY = "INSUFFICIENT_DUTY"
    BELOW_MINIMUM_DUTY = "BELOW_MINIMUM_DUTY"
    NIGHT_OPS_NOT_AUTHORIZED = "NIGHT_OPS_NOT_AUTHORIZED"
    NOT_NIGHT_CAPABLE = "NOT_NIGHT_CAPABLE"
    NO_DELIVERABLE_MATERIAL = "NO_DELIVERABLE_MATERIAL"
    NO_PAYLOAD = "NO_PAYLOAD"
    WIND_EXCEEDS_LIMIT = "WIND_EXCEEDS_LIMIT"
    NO_RECOVERY_BASE = "NO_RECOVERY_BASE"


@dataclass(frozen=True, slots=True)
class Capacity:
    """What one aircraft could deliver to one incident, and why."""

    aircraft_id: str
    incident_id: str
    eligible: bool
    ineligibility: Ineligibility

    distance_nm: float = 0.0
    departure_at: datetime | None = None
    first_arrival_at: datetime | None = None
    cycle_time_minutes: float = 0.0
    effective_window_end: datetime | None = None
    sorties: int = 0
    deliverable_gallons: float = 0.0
    refill_site_id: str | None = None
    drop_times: tuple[datetime, ...] = field(default_factory=tuple)
    detail: str = ""

    @property
    def is_productive(self) -> bool:
        return self.eligible and self.sorties > 0


def _cruise_knots(aircraft: Aircraft, params: OpsParameters) -> float:
    """This aircraft's cruise speed, or a refusal.

    NO CATEGORY FALLBACK. A category average silently replaces a missing figure with one
    that is wrong for this airframe, and every transit, sortie count and daylight
    calculation downstream inherits it without saying so. An aircraft record with no
    cruise speed is incomplete data, and incomplete data should be visible.
    """
    if aircraft.cruise_speed_knots is None or aircraft.cruise_speed_knots <= 0:
        raise MissingCruiseSpeedError(
            f"{aircraft.aircraft_id} ({aircraft.aircraft_category.value}) has no "
            f"cruise_speed_knots. Supply it on the aircraft record rather than falling "
            f"back to a category average, which would be wrong for this airframe and "
            f"would not say so."
        )
    return float(aircraft.cruise_speed_knots)


def _window_end_for(
    aircraft: Aircraft,
    incident: Incident,
    light: IncidentLightWindow,
    scenario_window_end: datetime,
    params: OpsParameters,
) -> tuple[datetime, str]:
    """The earliest binding end-of-work moment, and what bound it."""
    bounds: list[tuple[datetime, str]] = [(scenario_window_end, "evaluation window")]

    if incident.night_ops_authorized:
        # Night operations are their own branch: the day cutoff does not bind, and the
        # supervision chart does not apply (CA_CISRM_2026 p.90, p.97).
        pass
    else:
        bounds.append((light.cutoff, f"official cutoff at {light.base_site_id}"))

    if aircraft.aircraft_category is AircraftCategory.SINGLE_ENGINE_AIRTANKER:
        bounds.append(
            (
                light.seat_deadline(params.seat_sunset_grace_minutes),
                f"SEAT on the ground by sunset + {params.seat_sunset_grace_minutes} min",
            )
        )

    return min(bounds, key=lambda pair: pair[0])


def compute_capacity(
    state: ResolvedAircraftState,
    incident: Incident,
    sites: tuple[Site, ...],
    light: IncidentLightWindow,
    scenario_window_end: datetime,
    params: OpsParameters,
) -> Capacity:
    """Derive what this aircraft could deliver to this incident."""
    aircraft = state.aircraft
    category = aircraft.aircraft_category

    def reject(reason: Ineligibility, detail: str, **extra: object) -> Capacity:
        return Capacity(
            aircraft_id=state.aircraft_id,
            incident_id=incident.incident_id,
            eligible=False,
            ineligibility=reason,
            detail=detail,
            **extra,  # type: ignore[arg-type]
        )

    # --- night gate -------------------------------------------------------------------
    departure_at = (
        max(state.available_at, light.start_up)
        if not incident.night_ops_authorized
        else state.available_at
    )
    if incident.night_ops_authorized:
        if not aircraft.night_capable:
            return reject(
                Ineligibility.NOT_NIGHT_CAPABLE,
                f"{aircraft.aircraft_id} is not night capable",
            )
        if MissionCapability.NIGHT_OPERATIONS not in aircraft.mission_capabilities:
            return reject(
                Ineligibility.NOT_NIGHT_CAPABLE,
                f"{aircraft.aircraft_id} lacks the NIGHT_OPERATIONS capability",
            )

    # --- duty floor -------------------------------------------------------------------
    if state.remaining_duty_minutes < params.minimum_remaining_duty_minutes:
        return reject(
            Ineligibility.BELOW_MINIMUM_DUTY,
            f"{state.remaining_duty_minutes} min duty remaining is below the "
            f"{params.minimum_remaining_duty_minutes} min floor",
        )

    # --- payload ----------------------------------------------------------------------
    if aircraft.payload_gallons <= 0:
        return reject(
            Ineligibility.NO_PAYLOAD,
            f"{aircraft.aircraft_id} carries no usable payload",
        )

    # --- reach ------------------------------------------------------------------------
    wing = wing_type_of(category)
    leg_nm = distance_nm(
        (state.origin_latitude, state.origin_longitude),
        (incident.latitude, incident.longitude),
        params,
        wing,
    )
    # Wind is a hard limit, checked before anything is computed about the sortie: an
    # aircraft that may not fly in this wind has no capacity to calculate. None means the
    # wind was not reported, and an unreported wind cannot be exceeded -- see the field
    # comment on Incident.sustained_wind_knots.
    # UNREPORTED WIND IS UNKNOWN, NOT PERMISSIVE -- and the answer is to SAY SO, not to
    # refuse. This gate stays skipped when no figure was supplied, because a wind limit
    # genuinely cannot be evaluated against a figure nobody gave. What changes is that the
    # plan no longer stays silent about it: every incident with unreported wind that
    # receives aircraft carries an explicit action item. See
    # `unreported_wind_action_items` in solver/context.py.
    #
    # REFUSAL WAS IMPLEMENTED FIRST AND REVERTED, which is worth recording because the
    # reason was evidence rather than preference. This codebase already refuses on missing
    # data elsewhere -- a blank approved-aircraft cell yields REFILL_COMPATIBILITY_UNKNOWN
    # -- so refusing here was the consistent choice, and it removed the measured bias
    # completely: fires with unreported wind went from receiving aircraft 68% of the time to
    # 0%.
    #
    # It also contradicted an SME judgment. Seed 118's SYN-INC-02 is the priority 1 fire and
    # reports no wind, and the SME's judgment 1 is to keep the foreign-government tanker
    # committed to it. Refusal grounded that aircraft for want of an observation its own
    # crew is overhead to make. A model that refuses to plan for a fire because nobody has
    # filed a weather report is wrong in a way that gets the tool ignored, and the SME
    # judgment is the higher authority.
    #
    # So the bias metric does NOT go to zero under this fix, by design. The defect was never
    # that those fires get worked; it was that the resulting plan read as wind-compliant. The
    # measurement that goes to zero is the one that matters: assignments to an
    # unreported-wind fire with nothing in the plan saying so.
    if incident.sustained_wind_knots is not None:
        wind_limit = params.max_wind_knots(category)
        if incident.sustained_wind_knots > wind_limit:
            return reject(
                Ineligibility.WIND_EXCEEDS_LIMIT,
                f"{incident.sustained_wind_knots:.0f} kt sustained exceeds the "
                f"{wind_limit:.0f} kt limit for {category.value}",
            )

    max_radius = params.max_response_radius_nm(category)
    if leg_nm > max_radius:
        return reject(
            Ineligibility.OUT_OF_RANGE,
            f"{leg_nm:.0f} nm exceeds the {max_radius:.0f} nm response radius for {category.value}",
            distance_nm=leg_nm,
        )

    # --- refill routing ---------------------------------------------------------------
    refill: RefillOption = nearest_refill_site(
        aircraft, incident, sites, params, at=state.available_at
    )
    if not refill.is_usable:
        reason = (
            Ineligibility.REFILL_COMPATIBILITY_UNKNOWN
            if refill.unknown_compatibility_site_ids
            else Ineligibility.NO_COMPATIBLE_REFILL_SITE
        )
        if refill.material is None:
            reason = Ineligibility.NO_DELIVERABLE_MATERIAL
        return reject(reason, refill.reason, distance_nm=leg_nm)

    # --- timings ----------------------------------------------------------------------
    knots = _cruise_knots(aircraft, params)
    mobilization = params.mobilization_minutes(category)
    transit_to_fire = transit_minutes(leg_nm, knots)
    first_arrival = departure_at + timedelta(minutes=mobilization + transit_to_fire)

    refill_leg = transit_minutes(refill.distance_from_incident_nm, knots)
    cycle = (
        refill_leg
        + params.reload_minutes(aircraft, refill.site)
        + refill_leg
        + params.turnaround_minutes(category)
    )
    if cycle <= 0:
        cycle = params.turnaround_minutes(category) or 1.0

    window_end, bound_by = _window_end_for(aircraft, incident, light, scenario_window_end, params)

    if first_arrival > window_end:
        return reject(
            Ineligibility.ARRIVES_AFTER_WINDOW,
            f"arrives {first_arrival.isoformat()}, after the binding limit "
            f"({bound_by}) at {window_end.isoformat()}",
            distance_nm=leg_nm,
            departure_at=departure_at,
            first_arrival_at=first_arrival,
            cycle_time_minutes=cycle,
            effective_window_end=window_end,
            refill_site_id=refill.site.site_id if refill.site else None,
        )

    # --- first-sortie duty check ------------------------------------------------------
    # Phase 0 enforces exactly one duty rule: the crew must have enough time to launch,
    # reach the fire, drop, and recover to a refill site. Full duty accounting is Phase 5.
    first_sortie_minutes = mobilization + transit_to_fire + refill_leg
    if first_sortie_minutes > state.remaining_duty_minutes:
        return reject(
            Ineligibility.INSUFFICIENT_DUTY,
            f"first sortie needs {first_sortie_minutes:.0f} min but only "
            f"{state.remaining_duty_minutes} min of duty remain",
            distance_nm=leg_nm,
            departure_at=departure_at,
            first_arrival_at=first_arrival,
            cycle_time_minutes=cycle,
            effective_window_end=window_end,
            refill_site_id=refill.site.site_id if refill.site else None,
        )

    # --- recovery ---------------------------------------------------------------------
    # WHERE THIS AIRCRAFT LANDS, and how long it takes to get there after the last drop.
    #
    # Every time-of-day limit in this model used to be enforced against the LAST DROP,
    # because nothing here knew an aircraft has to go home. A plan whose final drop fell
    # one minute inside the official cutoff was scored legal while the aircraft was still
    # airborne -- 826 of 948 late-day assignments sat within an hour of the cutoff, the
    # tightest with 0.1 minutes of slack against a 188 nm leg home.
    recovery = recovery_site(aircraft, incident, sites, params, at=state.available_at)
    if not recovery.is_resolvable:
        return reject(
            Ineligibility.NO_RECOVERY_BASE,
            f"{aircraft.aircraft_id} has nowhere to land after the last drop: {recovery.reason}",
            distance_nm=leg_nm,
        )
    return_minutes = transit_minutes(recovery.distance_nm, knots)

    # --- sortie count -----------------------------------------------------------------
    duty_end = departure_at + timedelta(minutes=state.remaining_duty_minutes)
    endurance_end = (
        departure_at + timedelta(minutes=aircraft.endurance_minutes)
        if aircraft.endurance_minutes
        else window_end
    )
    effective_end = min(window_end, duty_end, endurance_end)

    # The aircraft must be WHEELS DOWN by effective_end, so the last drop has to happen a
    # full return leg before it. Subtracting the leg here is the whole correction.
    latest_last_drop = effective_end - timedelta(minutes=return_minutes)

    if first_arrival > latest_last_drop:
        sorties = 0
    else:
        usable_minutes = (latest_last_drop - first_arrival).total_seconds() / 60.0
        sorties = 1 + int(floor(usable_minutes / cycle))

    drop_times = tuple(first_arrival + timedelta(minutes=cycle * k) for k in range(sorties))

    return Capacity(
        aircraft_id=state.aircraft_id,
        incident_id=incident.incident_id,
        eligible=sorties > 0,
        ineligibility=Ineligibility.NONE if sorties > 0 else Ineligibility.ARRIVES_AFTER_WINDOW,
        distance_nm=leg_nm,
        departure_at=departure_at,
        first_arrival_at=first_arrival,
        cycle_time_minutes=cycle,
        effective_window_end=effective_end,
        sorties=sorties,
        deliverable_gallons=sorties * aircraft.payload_gallons,
        refill_site_id=refill.site.site_id if refill.site else None,
        drop_times=drop_times,
        detail=f"bound by {bound_by}; refill at {refill.site.site_id if refill.site else 'n/a'}",
    )


def build_capacity_table(
    states: tuple[ResolvedAircraftState, ...],
    incidents: tuple[Incident, ...],
    sites: tuple[Site, ...],
    light_windows: dict[str, IncidentLightWindow],
    scenario_window_end: datetime,
    params: OpsParameters,
) -> dict[tuple[str, str], Capacity]:
    """Capacity for every (aircraft, incident) pair, keyed by the pair."""
    return {
        (state.aircraft_id, incident.incident_id): compute_capacity(
            state,
            incident,
            sites,
            light_windows[incident.incident_id],
            scenario_window_end,
            params,
        )
        for state in states
        for incident in incidents
    }
