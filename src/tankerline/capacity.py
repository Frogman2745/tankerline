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
    WIND_NOT_REPORTED = "WIND_NOT_REPORTED"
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
    # aircraft that may not fly in this wind has no capacity to calculate.
    #
    # UNREPORTED WIND IS UNKNOWN, NOT PERMISSIVE. `None` means nobody filed an observation,
    # and for two rounds this gate was simply skipped in that case, on the reasoning that a
    # limit cannot be evaluated against a figure nobody gave. That made absence of data the
    # most permissive input in the model: a fire with no observation was worked 68% of the
    # time against 57% for a fire with a figure.
    #
    # BLANKET REFUSAL WAS IMPLEMENTED FIRST AND REVERTED. It removed the bias outright, 68%
    # to 0%, and matched how this codebase treats missing data elsewhere -- a blank
    # approved-aircraft cell yields REFILL_COMPATIBILITY_UNKNOWN and refuses. It also
    # grounded the foreign-government tanker on seed 118 that SME judgment 1 keeps committed
    # to its fire, because that fire reports no wind. Refusing to plan for a fire until
    # somebody files a weather report is wrong in a way that gets the tool ignored.
    #
    # THE DISTINCTION THAT RESOLVES BOTH is not mine. I considered it when reverting and
    # rejected it as inventing policy. The expert then stated it themselves, in seed 109
    # judgment 3: "I would not LAUNCH the largest retardant package toward it merely because
    # the system cannot prove that the wind exceeds a limit." Seed 118's tanker was already
    # over its fire; seed 109's package would be launched into one nobody has looked at. So:
    #
    #   already committed to THIS incident -> keeps working, and the plan says the wind was
    #       never evaluated (see `unreported_wind_action_items` in solver/context.py)
    #   anything else -> refused, because launching new capacity into weather nobody has
    #       reported is a decision a human should make, not one an optimizer should infer
    #       from the absence of a number
    #
    # ENDORSED BY THE SME on 2026-09-29, with this supporting rationale:
    #
    #     "An aircraft already overhead has crew observing conditions;
    #      launching new capacity into unreported wind is committing blind."
    #
    # THOSE ARE NOT THE SME'S WORDS. An assistant advising them wrote that sentence and
    # they relayed it. An earlier version of this comment called it "their reasoning, in
    # their own words", which was my error: they endorsed it, and endorsing a sentence is
    # not composing one. What is theirs is the decision that the rule is right. The
    # judgment records this as sme_quote_relayed; see evals/data/expert_replays.jsonl.
    #
    # The rationale is worth keeping whoever wrote it, because it explains the asymmetry
    # the rule depends on: a crew already overhead is LOOKING at the conditions the model
    # has no figure for, and an aircraft not yet there would be committed to conditions
    # nobody has observed. That is also why the exception is scoped to the aircraft's OWN
    # incident -- a crew overhead one fire observes that fire and no other.
    if incident.sustained_wind_knots is None:
        if aircraft.assigned_incident_id != incident.incident_id:
            return reject(
                Ineligibility.WIND_NOT_REPORTED,
                f"no sustained wind reported for {incident.incident_id}; "
                f"{aircraft.aircraft_id} is not already committed there, and new capacity "
                "is not launched into unevaluated weather",
            )
    else:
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
