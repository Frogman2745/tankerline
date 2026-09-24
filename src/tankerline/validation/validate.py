"""validate_plan: the independent hard-constraint checker.

This module and everything under ``tankerline.validation`` share NO code with the solver,
the capacity derivation, the routing rules or the baseline planner. ``test_independence``
enforces that by walking the import graph, so the boundary fails loudly rather than
eroding.

What counts as a violation is deliberately narrow. Every entry here is something a plan
must never contain -- an assignment that is illegal, impossible, or contradicts an
instruction. Leaving an incident short is NOT here: unmet demand is what triage looks like
when there is not enough to go round, and treating it as a violation would make the
zero-violations target unreachable and meaningless.
"""

from __future__ import annotations

from datetime import timedelta

from tankerline.config.parameters import OpsParameters
from tankerline.config.rules import RuleSet
from tankerline.domain.enums import (
    AIRTANKER_CATEGORIES,
    AircraftCategory,
    DemandCapUnit,
    MissionCapability,
    PlanCompliance,
    Severity,
    SolverStatus,
    ViolationCode,
)
from tankerline.domain.plan import AssignmentPlan, ValidationReport, Violation
from tankerline.domain.provenance import SourceCatalog
from tankerline.domain.scenario import Scenario
from tankerline.timeline import resolve_all_light_windows
from tankerline.validation.recompute import RecomputedCapacity, recompute_capacity
from tankerline.validation.supervision_check import check_rules

#: Tolerance when comparing the plan's claimed gallons against the recomputed figure.
GALLON_TOLERANCE = 1.0

CHECKS = (
    "aircraft_and_incident_exist",
    "no_double_assignment",
    "no_supervision_only_delivery",
    "within_response_radius",
    "compatible_refill_site",
    "duty_permits_first_sortie",
    "daylight_and_night_authorisation",
    "seat_on_ground_by_sunset_plus_grace",
    "capability_matches_request",
    "ics_type_matches_payload",
    "demand_cap_respected",
    "no_divert_respected",
    "supervision_overhead_present",
    "supervisor_coverage_limit",
    "dispatcher_hard_constraints_respected",
    "capacity_claims_reproducible",
)


def _origin_of(scenario: Scenario, aircraft_id: str) -> tuple[float, float] | None:
    """Where the validator independently believes this aircraft starts."""
    aircraft = scenario.aircraft_by_id(aircraft_id)
    if aircraft.current_latitude is not None and aircraft.current_longitude is not None:
        return aircraft.current_latitude, aircraft.current_longitude
    for location_id in (aircraft.current_location_id, aircraft.destination_id):
        if location_id is None:
            continue
        for site in scenario.sites:
            if site.site_id == location_id and site.has_coordinates:
                return site.latitude, site.longitude  # type: ignore[return-value]
        for incident in scenario.incidents:
            if incident.incident_id == location_id:
                return incident.latitude, incident.longitude
    from tankerline.domain.enums import STATUSES_IMPLYING_HOME_BASE

    if aircraft.current_status in STATUSES_IMPLYING_HOME_BASE:
        home = scenario.site(aircraft.home_base_id)
        if home.has_coordinates:
            return home.latitude, home.longitude  # type: ignore[return-value]
    return None


def validate_plan(
    plan: AssignmentPlan,
    scenario: Scenario,
    params: OpsParameters,
    ruleset: RuleSet,
    catalog: SourceCatalog | None = None,
) -> ValidationReport:
    """Report every hard-constraint violation in ``plan``."""
    violations: list[Violation] = []

    if plan.solver_status is SolverStatus.INFEASIBLE:
        # An infeasible result carries no assignments to check. That it carries an
        # explanation instead is asserted by the infeasibility tests, not here.
        return ValidationReport(plan_label=plan.plan_label, checks_run=CHECKS)

    light_windows = resolve_all_light_windows(scenario, params)
    known_aircraft = {a.aircraft_id for a in scenario.aircraft}
    known_incidents = {i.incident_id for i in scenario.incidents}

    recomputed: dict[tuple[str, str], RecomputedCapacity] = {}

    # ---------------------------------------------------------------- per assignment
    seen: dict[str, str] = {}
    for assignment in plan.assignments:
        aircraft_id = assignment.aircraft_id
        incident_id = assignment.incident_id

        if aircraft_id not in known_aircraft or incident_id not in known_incidents:
            violations.append(
                Violation(
                    code=ViolationCode.UNASSIGNED_AIRCRAFT_IN_PLAN,
                    detail="the plan references an aircraft or incident not in the scenario",
                    aircraft_id=aircraft_id,
                    incident_id=incident_id,
                )
            )
            continue

        if aircraft_id in seen:
            violations.append(
                Violation(
                    code=ViolationCode.AIRCRAFT_DOUBLE_ASSIGNED,
                    detail=f"already assigned to {seen[aircraft_id]}",
                    aircraft_id=aircraft_id,
                    incident_id=incident_id,
                )
            )
        seen[aircraft_id] = incident_id

        aircraft = scenario.aircraft_by_id(aircraft_id)
        incident = scenario.incident(incident_id)
        light = light_windows[incident_id]

        if aircraft.is_supervision_only:
            violations.append(
                Violation(
                    code=ViolationCode.SUPERVISION_ONLY_AIRCRAFT_ASSIGNED,
                    detail=f"{aircraft.aircraft_category.value} is a supervision resource, "
                    "not a delivery aircraft",
                    aircraft_id=aircraft_id,
                    incident_id=incident_id,
                )
            )
            continue

        origin = _origin_of(scenario, aircraft_id)
        if origin is None:
            violations.append(
                Violation(
                    code=ViolationCode.UNASSIGNED_AIRCRAFT_IN_PLAN,
                    detail="aircraft position cannot be resolved without guessing",
                    aircraft_id=aircraft_id,
                    incident_id=incident_id,
                )
            )
            continue

        available_at = max(aircraft.available_at or scenario.decision_time, scenario.decision_time)
        capacity = recompute_capacity(
            aircraft,
            origin,
            available_at,
            aircraft.remaining_duty_minutes,
            incident,
            scenario.sites,
            light,
            scenario.window_end,
            params,
        )
        recomputed[(aircraft_id, incident_id)] = capacity

        # --- reach ---------------------------------------------------------------
        if not capacity.reachable:
            violations.append(
                Violation(
                    code=ViolationCode.UNREACHABLE,
                    detail=capacity.problem,
                    aircraft_id=aircraft_id,
                    incident_id=incident_id,
                )
            )
            continue

        # --- wind ----------------------------------------------------------------
        # Recomputed from the incident and the parameter table, deliberately NOT read off
        # the capacity object the solver used. The validator is a second opinion or it is
        # nothing, and sharing this arithmetic would make agreement automatic.
        wind = incident.sustained_wind_knots
        if wind is not None:
            limit = params.max_wind_knots(aircraft.aircraft_category)
            if wind > limit:
                violations.append(
                    Violation(
                        code=ViolationCode.WIND_EXCEEDS_AIRCRAFT_LIMIT,
                        detail=(
                            f"{wind:.0f} kt sustained over {incident_id} exceeds the "
                            f"{limit:.0f} kt limit for "
                            f"{aircraft.aircraft_category.value}"
                        ),
                        aircraft_id=aircraft_id,
                        incident_id=incident_id,
                    )
                )

        # --- refill routing ------------------------------------------------------
        if capacity.material is None:
            violations.append(
                Violation(
                    code=ViolationCode.CAPABILITY_MISMATCH,
                    detail=f"{aircraft_id} cannot deliver anything {incident_id} requests",
                    aircraft_id=aircraft_id,
                    incident_id=incident_id,
                )
            )
            continue

        if capacity.refill_site_id is None:
            code = (
                ViolationCode.REFILL_SITE_COMPATIBILITY_UNKNOWN
                if capacity.refill_compatibility_unknown
                else ViolationCode.NO_COMPATIBLE_REFILL_SITE
            )
            violations.append(
                Violation(
                    code=code,
                    detail=capacity.problem,
                    aircraft_id=aircraft_id,
                    incident_id=incident_id,
                )
            )
            continue

        if aircraft.aircraft_category is AircraftCategory.VLAT:
            site = scenario.site(capacity.refill_site_id)
            codes = site.approved_aircraft_codes
            approved = (
                codes is not None
                and not site.compatibility_is_unspecified
                and "V" in [c.value for c in codes]
            )
            if not approved:
                violations.append(
                    Violation(
                        code=ViolationCode.VLAT_RELOAD_BASE_NOT_APPROVED,
                        detail=f"{capacity.refill_site_id} is not approved for VLAT",
                        aircraft_id=aircraft_id,
                        incident_id=incident_id,
                        site_id=capacity.refill_site_id,
                        citation=_cisrm(ruleset, "91"),
                    )
                )

        # --- capability ----------------------------------------------------------
        requested = set(incident.requested_missions) & {
            MissionCapability.WATER_DROP,
            MissionCapability.RETARDANT_DROP,
        }
        if requested and not (requested & set(aircraft.mission_capabilities)):
            violations.append(
                Violation(
                    code=ViolationCode.CAPABILITY_MISMATCH,
                    detail=f"{aircraft_id} provides none of the requested missions",
                    aircraft_id=aircraft_id,
                    incident_id=incident_id,
                )
            )

        # --- duty ----------------------------------------------------------------
        if aircraft.remaining_duty_minutes < params.minimum_remaining_duty_minutes:
            violations.append(
                Violation(
                    code=ViolationCode.INSUFFICIENT_DUTY_FOR_FIRST_SORTIE,
                    detail=f"{aircraft.remaining_duty_minutes} min remaining is below the "
                    f"{params.minimum_remaining_duty_minutes} min floor",
                    aircraft_id=aircraft_id,
                    incident_id=incident_id,
                )
            )
        elif capacity.first_sortie_minutes > aircraft.remaining_duty_minutes:
            violations.append(
                Violation(
                    code=ViolationCode.INSUFFICIENT_DUTY_FOR_FIRST_SORTIE,
                    detail=f"first sortie needs {capacity.first_sortie_minutes:.0f} min but "
                    f"{aircraft.remaining_duty_minutes} min remain",
                    aircraft_id=aircraft_id,
                    incident_id=incident_id,
                )
            )

        # --- night and daylight --------------------------------------------------
        if incident.night_ops_authorized:
            if not aircraft.night_capable:
                violations.append(
                    Violation(
                        code=ViolationCode.AIRCRAFT_NOT_NIGHT_CAPABLE,
                        detail=f"{aircraft_id} is not night capable",
                        aircraft_id=aircraft_id,
                        incident_id=incident_id,
                        citation=_cisrm(ruleset, "97"),
                    )
                )
            elif MissionCapability.NIGHT_OPERATIONS not in aircraft.mission_capabilities:
                violations.append(
                    Violation(
                        code=ViolationCode.AIRCRAFT_NOT_NIGHT_CAPABLE,
                        detail=f"{aircraft_id} lacks the NIGHT_OPERATIONS capability",
                        aircraft_id=aircraft_id,
                        incident_id=incident_id,
                        citation=_cisrm(ruleset, "97"),
                    )
                )
        else:
            last_drop = _last_drop(capacity)
            if last_drop is not None and last_drop > light.cutoff:
                violations.append(
                    Violation(
                        code=ViolationCode.RETURN_AFTER_DAYLIGHT_CUTOFF,
                        detail=f"last drop at {last_drop.isoformat()} is after the official "
                        f"cutoff {light.cutoff.isoformat()} at {light.base_site_id}, and "
                        "night operations are not authorised",
                        aircraft_id=aircraft_id,
                        incident_id=incident_id,
                        citation=_cisrm(ruleset, "90"),
                    )
                )

        # --- SEAT sunset + grace -------------------------------------------------
        if aircraft.aircraft_category is AircraftCategory.SINGLE_ENGINE_AIRTANKER:
            deadline = light.sunset + timedelta(minutes=params.seat_sunset_grace_minutes)
            last_drop = _last_drop(capacity)
            if last_drop is not None and last_drop > deadline:
                violations.append(
                    Violation(
                        code=ViolationCode.SEAT_ON_GROUND_AFTER_SUNSET_PLUS_30,
                        detail=f"last drop at {last_drop.isoformat()} is past the SEAT "
                        f"deadline of {deadline.isoformat()}",
                        aircraft_id=aircraft_id,
                        incident_id=incident_id,
                        citation=_cisrm(ruleset, "89-90"),
                    )
                )

        # --- ICS type vs payload -------------------------------------------------
        if aircraft.aircraft_category in AIRTANKER_CATEGORIES and aircraft.ics_type:
            band_problem = _ics_band_problem(aircraft, params)
            if band_problem:
                violations.append(
                    Violation(
                        code=ViolationCode.ICS_TYPE_PAYLOAD_MISMATCH,
                        detail=band_problem,
                        aircraft_id=aircraft_id,
                        incident_id=incident_id,
                        citation=_cisrm(ruleset, "91"),
                    )
                )

        # --- capacity claim ------------------------------------------------------
        if abs(assignment.deliverable_gallons - capacity.gallons) > GALLON_TOLERANCE:
            violations.append(
                Violation(
                    code=ViolationCode.CAPACITY_CLAIM_MISMATCH,
                    detail=f"plan claims {assignment.deliverable_gallons:.0f} gal from "
                    f"{assignment.sorties_in_window} sorties; independent recomputation "
                    f"gives {capacity.gallons:.0f} gal from {capacity.sorties}",
                    aircraft_id=aircraft_id,
                    incident_id=incident_id,
                )
            )

    # ---------------------------------------------------------------- per incident
    for incident in scenario.incidents:
        cap = incident.resolve_demand_cap(is_synthetic=scenario.is_synthetic)
        here = plan.assignments_for(incident.incident_id)
        if cap.unit is not DemandCapUnit.GALLONS and len(here) > int(cap.value):
            violations.append(
                Violation(
                    code=ViolationCode.DEMAND_CAP_EXCEEDED,
                    detail=f"{len(here)} aircraft assigned against a cap of {int(cap.value)}",
                    incident_id=incident.incident_id,
                )
            )

        for aircraft_id in incident.no_divert_aircraft_ids:
            if aircraft_id not in known_aircraft:
                continue
            aircraft = scenario.aircraft_by_id(aircraft_id)
            if aircraft.assigned_incident_id != incident.incident_id:
                continue
            elsewhere = [
                a
                for a in plan.assignments
                if a.aircraft_id == aircraft_id and a.incident_id != incident.incident_id
            ]
            if elsewhere:
                violations.append(
                    Violation(
                        code=ViolationCode.NO_DIVERT_VIOLATED,
                        detail=f"{aircraft_id} is under an IC No Divert on "
                        f"{incident.incident_id} but the plan moves it to "
                        f"{elsewhere[0].incident_id}",
                        aircraft_id=aircraft_id,
                        incident_id=incident.incident_id,
                        citation=_cisrm(ruleset, "79"),
                    )
                )

    # ---------------------------------------------------------------- supervision
    coverage: dict[str, int] = {}
    for placement in plan.supervision_assignments:
        coverage[placement.supervision_resource_id] = (
            coverage.get(placement.supervision_resource_id, 0) + 1
        )
    for resource_id, count in coverage.items():
        resource = scenario.supervision_resource(resource_id)
        limit = (
            params.default_max_incidents_per_supervisor
            if resource.coverage_mode.value == "SINGLE_INCIDENT"
            else resource.max_simultaneous_incidents
        )
        if count > limit:
            violations.append(
                Violation(
                    code=ViolationCode.SUPERVISOR_OVER_TOO_MANY_INCIDENTS,
                    detail=f"{resource_id} is placed over {count} incidents against a limit "
                    f"of {limit}",
                    rule_id=None,
                )
            )

    relaxed = plan.compliance is PlanCompliance.NONCOMPLIANT_EXPLORATORY
    for check in check_rules(scenario, plan, ruleset, params, light_windows, recomputed):
        if not check.fired or check.satisfied:
            continue
        if check.severity is not Severity.OVERHEAD_REQUIRED:
            # RECOMMENDED is a penalty and ORDER_REQUIRED is an action item. Neither is
            # ever a violation, whatever the plan does.
            continue
        if relaxed:
            # The plan already declares itself noncompliant and exploratory, so the breach
            # is disclosed rather than hidden. Reporting it again as a violation would make
            # policy relaxation indistinguishable from a bug.
            continue
        rule = ruleset.by_id(check.rule_id)
        violations.append(
            Violation(
                code=ViolationCode.SUPERVISION_OVERHEAD_MISSING,
                detail=f"{check.rule_id} requires "
                f"{' and '.join(check.unmet_group_descriptions)} overhead",
                incident_id=check.incident_id,
                rule_id=check.rule_id,
                citation=rule.citation,
            )
        )

    # ---------------------------------------------------- dispatcher hard constraints
    violations.extend(_check_dispatcher_constraints(plan, scenario))

    unverified: tuple[str, ...] = ()
    if catalog is not None:
        cited = set(scenario.all_cited_sources(scenario.default_field_source))
        for aircraft in scenario.aircraft:
            cited |= set(aircraft.all_cited_sources(scenario.default_field_source))
        unverified = catalog.unverified_among(sorted(cited))

    return ValidationReport(
        plan_label=plan.plan_label,
        violations=tuple(violations),
        checks_run=CHECKS,
        unverified_sources_cited=unverified,
    )


def _last_drop(capacity: RecomputedCapacity):
    if capacity.first_arrival_at is None or capacity.sorties <= 0:
        return None
    return capacity.first_arrival_at + timedelta(
        minutes=capacity.cycle_minutes * (capacity.sorties - 1)
    )


def _ics_band_problem(aircraft, params: OpsParameters) -> str | None:
    """Whether a declared ICS type is consistent with the aircraft's nominal payload."""
    payload = aircraft.nominal_payload_gallons
    if payload is None:
        return None
    for band in params.ics_capacity_bands.values():
        if band.get("ics_type") != aircraft.ics_type.value:
            continue
        minimum = band.get("minimum") or 0
        maximum = band.get("maximum")
        if payload < minimum:
            continue
        if maximum is None or payload <= maximum:
            return None
    return (
        f"nominal payload {payload:.0f} gal does not fall in any band for ICS type "
        f"{aircraft.ics_type.value}"
    )


def _check_dispatcher_constraints(plan: AssignmentPlan, scenario: Scenario) -> list[Violation]:
    from tankerline.domain.constraint import ConstraintKind, ConstraintStrength

    violations: list[Violation] = []
    assigned = {(a.aircraft_id, a.incident_id) for a in plan.assignments}
    by_incident: dict[str, int] = {}
    for assignment in plan.assignments:
        by_incident[assignment.incident_id] = by_incident.get(assignment.incident_id, 0) + 1

    for constraint in scenario.dispatcher_constraints:
        if constraint.strength is not ConstraintStrength.HARD:
            continue
        breached = False

        match constraint.kind:
            case ConstraintKind.PIN_AIRCRAFT_TO_INCIDENT:
                breached = (constraint.aircraft_id, constraint.incident_id) not in assigned
            case ConstraintKind.EXCLUDE_AIRCRAFT_FROM_INCIDENT:
                breached = (constraint.aircraft_id, constraint.incident_id) in assigned
            case ConstraintKind.HOLD_AIRCRAFT:
                breached = any(a.aircraft_id == constraint.aircraft_id for a in plan.assignments)
            case ConstraintKind.MINIMUM_AIRCRAFT_ON_INCIDENT:
                breached = by_incident.get(constraint.incident_id, 0) < (constraint.count or 0)
            case ConstraintKind.MAXIMUM_AIRCRAFT_ON_INCIDENT:
                breached = by_incident.get(constraint.incident_id, 0) > (constraint.count or 0)
            case _:
                breached = False

        if breached:
            violations.append(
                Violation(
                    code=ViolationCode.DISPATCHER_HARD_CONSTRAINT_VIOLATED,
                    detail=constraint.describe(),
                    aircraft_id=constraint.aircraft_id,
                    incident_id=constraint.incident_id,
                )
            )
    return violations


def _cisrm(ruleset: RuleSet, page: str):
    from tankerline.domain.provenance import Citation

    return Citation(source_id="CA_CISRM_2026", page=page)
