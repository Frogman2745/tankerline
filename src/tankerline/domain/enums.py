"""Controlled vocabularies for the Tankerline domain.

Every enum here is a closed set. Where a value exists only to carry a concept forward to a
later phase, it says so; where a value encodes a judgement rather than a sourced fact, it
says that too.
"""

from __future__ import annotations

from enum import StrEnum


class ScopeType(StrEnum):
    """What a scenario represents. Phase 0 supports exactly one scope."""

    T0_ALLOCATION_SNAPSHOT = "T0_ALLOCATION_SNAPSHOT"


class PolicyProfile(StrEnum):
    """Jurisdictional rule set governing supervision and allocation policy.

    CALIFORNIA_CISRM_2026 is the only profile enabled in Phase 0. FEDERAL_PMS_505_2025 is
    declared but NOT implemented: its congested-area handling differs materially from the
    California profile (PMS 505 lists ASM/LPIL ordered and ATGS/ASM required, where CISRM
    orders Lead/ATCO/ASM with ATGS as a permitted fallback). Applying California's fallback
    federally would be a policy error, so the profile refuses to load rather than
    approximate.
    """

    CALIFORNIA_CISRM_2026 = "CALIFORNIA_CISRM_2026"
    FEDERAL_PMS_505_2025 = "FEDERAL_PMS_505_2025"


# --------------------------------------------------------------------------------------
# Aircraft
# --------------------------------------------------------------------------------------


class AircraftCategory(StrEnum):
    """Aircraft category.

    Aircraft are NOT interchangeable within a category. Homogeneous subtypes may be
    grouped, but each subtype retains its own nominal payload and capabilities.
    """

    HELICOPTER = "HELICOPTER"
    MULTI_ENGINE_AIRTANKER = "MULTI_ENGINE_AIRTANKER"
    SINGLE_ENGINE_AIRTANKER = "SINGLE_ENGINE_AIRTANKER"
    VLAT = "VLAT"
    MAFFS = "MAFFS"
    WATER_SCOOPER = "WATER_SCOOPER"  # enum only in Phase 0; not modelled
    AIR_TACTICAL = "AIR_TACTICAL"
    LEAD_PLANE = "LEAD_PLANE"
    ASM = "ASM"


#: Categories PMS 505 treats as tactical resources (helicopters, airtankers, water
#: scoopers). Source: NWCG_PMS_505_2025. Used by the Level 2 SEAT rule, which counts
#: "other tactical aircraft" and must NOT count supervision-only aircraft.
TACTICAL_CATEGORIES: frozenset[AircraftCategory] = frozenset(
    {
        AircraftCategory.HELICOPTER,
        AircraftCategory.MULTI_ENGINE_AIRTANKER,
        AircraftCategory.SINGLE_ENGINE_AIRTANKER,
        AircraftCategory.VLAT,
        AircraftCategory.MAFFS,
        AircraftCategory.WATER_SCOOPER,
    }
)

#: Categories that exist to supervise rather than deliver. These DO count toward the
#: California general three-or-more-aircraft rule (which counts aircraft), and do NOT count
#: as "other tactical aircraft" for the Level 2 SEAT rule.
SUPERVISION_ONLY_CATEGORIES: frozenset[AircraftCategory] = frozenset(
    {
        AircraftCategory.AIR_TACTICAL,
        AircraftCategory.LEAD_PLANE,
        AircraftCategory.ASM,
    }
)

#: Categories subject to the airtanker ICS type/capacity bands (CA_CISRM_2026 p.91).
AIRTANKER_CATEGORIES: frozenset[AircraftCategory] = frozenset(
    {
        AircraftCategory.MULTI_ENGINE_AIRTANKER,
        AircraftCategory.SINGLE_ENGINE_AIRTANKER,
        AircraftCategory.VLAT,
        AircraftCategory.MAFFS,
    }
)


class WingType(StrEnum):
    """Fixed wing or rotor wing.

    Exists because they do not route alike: a rotor follows terrain and drainages where a
    fixed wing flies over them, so the great-circle-to-flown-track multiplier differs. It
    is derived from the category rather than stored, because an aircraft category already
    determines it and two fields that must agree eventually disagree.
    """

    FIXED_WING = "FIXED_WING"
    ROTOR_WING = "ROTOR_WING"


#: Which wing type each category flies on. Exhaustive: `wing_type_of` raises on a category
#: missing here rather than picking a default, because a default would silently apply a
#: fixed-wing routing factor to a helicopter.
WING_TYPE_BY_CATEGORY: dict[AircraftCategory, WingType] = {
    AircraftCategory.HELICOPTER: WingType.ROTOR_WING,
    AircraftCategory.MULTI_ENGINE_AIRTANKER: WingType.FIXED_WING,
    AircraftCategory.SINGLE_ENGINE_AIRTANKER: WingType.FIXED_WING,
    AircraftCategory.VLAT: WingType.FIXED_WING,
    AircraftCategory.MAFFS: WingType.FIXED_WING,
    AircraftCategory.WATER_SCOOPER: WingType.FIXED_WING,
    AircraftCategory.AIR_TACTICAL: WingType.FIXED_WING,
    AircraftCategory.LEAD_PLANE: WingType.FIXED_WING,
    AircraftCategory.ASM: WingType.FIXED_WING,
}


def wing_type_of(category: AircraftCategory) -> WingType:
    """The wing type for a category, or a loud failure.

    HLCO supervision flies on a helicopter and every other supervision role on a fixed
    wing, which is why this is keyed on category rather than on role.
    """
    try:
        return WING_TYPE_BY_CATEGORY[category]
    except KeyError:  # pragma: no cover - guarded by a test over every category
        raise KeyError(
            f"{category.value} has no wing type. Add it to WING_TYPE_BY_CATEGORY rather "
            "than defaulting: a default would route a rotor like a fixed wing."
        ) from None


class ICSType(StrEnum):
    """Airtanker ICS type. Capacity bands are defined in ops_parameters.yaml.

    Source: CA_CISRM_2026 p.91.
    """

    TYPE_1 = "1"
    TYPE_2 = "2"
    TYPE_3 = "3"
    TYPE_4 = "4"


class AircraftStatus(StrEnum):
    """Detailed operational status, for display and audit only.

    The solver never reads this enum. It consumes the derived fields listed in
    ``ResolvedAircraftState``. Status values track the changes units announce over the
    radio (CA_CISRM_2026 p.76).
    """

    AVAILABLE_AT_BASE = "AVAILABLE_AT_BASE"
    AVAILABLE_AWAY_FROM_BASE = "AVAILABLE_AWAY_FROM_BASE"
    COMMITTED = "COMMITTED"
    ON_INCIDENT = "ON_INCIDENT"
    EN_ROUTE_TO_INCIDENT = "EN_ROUTE_TO_INCIDENT"
    EN_ROUTE_TO_BASE = "EN_ROUTE_TO_BASE"
    RELOADING = "RELOADING"
    REFUELING = "REFUELING"
    CREW_CHANGE = "CREW_CHANGE"
    DELAYED = "DELAYED"
    MAINTENANCE = "MAINTENANCE"
    OUT_OF_SERVICE = "OUT_OF_SERVICE"
    UNKNOWN = "UNKNOWN"


#: Statuses for which home_base_id may be used as the starting location. Every other status
#: requires an explicit current location, a destination, or exclusion from allocation. A
#: home-base record is never proof of current availability there.
STATUSES_IMPLYING_HOME_BASE: frozenset[AircraftStatus] = frozenset(
    {AircraftStatus.AVAILABLE_AT_BASE}
)


class ResourceStatus(StrEnum):
    """Coarse movement state of a resource.

    Deliberately separate from the supervision *requirement* state: a requirement and a
    resource's movement are different things, and collapsing them into one enum is what
    made the old ``ORDERED_EN_ROUTE`` value ambiguous. See ``RequirementStatus``.

    ``AVAILABLE_AT_BASE`` here means "available for assignment". It keeps the source's
    spelling, but location is carried by ``current_location_id`` and is authoritative;
    both AVAILABLE_AT_BASE and AVAILABLE_AWAY_FROM_BASE map onto it.
    """

    AVAILABLE_AT_BASE = "AVAILABLE_AT_BASE"
    COMMITTED = "COMMITTED"
    ORDERED = "ORDERED"
    EN_ROUTE = "EN_ROUTE"
    ON_SCENE = "ON_SCENE"
    UNAVAILABLE = "UNAVAILABLE"


#: Rollup from the detailed operational status to the coarse movement state.
#:
#: ASSUMPTION (MODEL_ASSUMPTION): RELOADING, REFUELING and CREW_CHANGE map to COMMITTED
#: rather than UNAVAILABLE. Those aircraft are temporarily off-line but expected back, and
#: `available_at` carries when. TODO(SME): verify this rollup matches dispatch practice.
STATUS_ROLLUP: dict[AircraftStatus, ResourceStatus] = {
    AircraftStatus.AVAILABLE_AT_BASE: ResourceStatus.AVAILABLE_AT_BASE,
    AircraftStatus.AVAILABLE_AWAY_FROM_BASE: ResourceStatus.AVAILABLE_AT_BASE,
    AircraftStatus.COMMITTED: ResourceStatus.COMMITTED,
    AircraftStatus.ON_INCIDENT: ResourceStatus.ON_SCENE,
    AircraftStatus.EN_ROUTE_TO_INCIDENT: ResourceStatus.EN_ROUTE,
    AircraftStatus.EN_ROUTE_TO_BASE: ResourceStatus.EN_ROUTE,
    AircraftStatus.RELOADING: ResourceStatus.COMMITTED,
    AircraftStatus.REFUELING: ResourceStatus.COMMITTED,
    AircraftStatus.CREW_CHANGE: ResourceStatus.COMMITTED,
    AircraftStatus.DELAYED: ResourceStatus.UNAVAILABLE,
    AircraftStatus.MAINTENANCE: ResourceStatus.UNAVAILABLE,
    AircraftStatus.OUT_OF_SERVICE: ResourceStatus.UNAVAILABLE,
    AircraftStatus.UNKNOWN: ResourceStatus.UNAVAILABLE,
}


class Divertibility(StrEnum):
    NO_DIVERT = "NO_DIVERT"
    DIVERTIBLE = "DIVERTIBLE"
    UNKNOWN = "UNKNOWN"


class SeatLevel(StrEnum):
    LEVEL_1 = "LEVEL_1"
    LEVEL_2 = "LEVEL_2"
    UNKNOWN = "UNKNOWN"


class DeliverySystem(StrEnum):
    BUCKET = "BUCKET"
    FIXED_TANK_GROUND_FILL = "FIXED_TANK_GROUND_FILL"
    FIXED_TANK_SNORKEL = "FIXED_TANK_SNORKEL"
    AIRTANKER_FIXED_TANK = "AIRTANKER_FIXED_TANK"
    SCOOPER = "SCOOPER"  # enum only in Phase 0
    NONE = "NONE"


class Material(StrEnum):
    WATER = "WATER"
    FOAM = "FOAM"  # enum only in Phase 0; not modelled
    GEL = "GEL"  # enum only in Phase 0; not modelled
    RETARDANT = "RETARDANT"
    FUEL = "FUEL"


class MissionCapability(StrEnum):
    WATER_DROP = "WATER_DROP"
    RETARDANT_DROP = "RETARDANT_DROP"
    CREW_TRANSPORT = "CREW_TRANSPORT"
    CARGO = "CARGO"
    HOIST_RESCUE = "HOIST_RESCUE"
    AERIAL_IGNITION = "AERIAL_IGNITION"
    AIR_TACTICAL_SUPERVISION = "AIR_TACTICAL_SUPERVISION"
    LEAD_PLANE = "LEAD_PLANE"
    HELICOPTER_COORDINATION = "HELICOPTER_COORDINATION"
    NIGHT_OPERATIONS = "NIGHT_OPERATIONS"


class PayloadBasis(StrEnum):
    PUBLISHED_NOMINAL = "PUBLISHED_NOMINAL"
    LOAD_CALCULATION = "LOAD_CALCULATION"
    ASSUMED = "ASSUMED"


# --------------------------------------------------------------------------------------
# Sites
# --------------------------------------------------------------------------------------


class SiteType(StrEnum):
    HOME_BASE = "HOME_BASE"
    HELITACK_BASE = "HELITACK_BASE"
    HELIBASE = "HELIBASE"
    HELISPOT = "HELISPOT"
    AIRTANKER_BASE = "AIRTANKER_BASE"
    AIRTANKER_RELOAD_BASE = "AIRTANKER_RELOAD_BASE"
    WATER_DIP_SITE = "WATER_DIP_SITE"
    PORTABLE_WATER_TANK = "PORTABLE_WATER_TANK"
    RETARDANT_RELOAD_SITE = "RETARDANT_RELOAD_SITE"
    MOBILE_RETARDANT_BASE = "MOBILE_RETARDANT_BASE"  # CA_CISRM_2026 p.98
    FUEL_SITE = "FUEL_SITE"  # type only in Phase 0; no constraints
    MAINTENANCE_SITE = "MAINTENANCE_SITE"  # type only in Phase 0; no constraints
    INCIDENT = "INCIDENT"


class SiteOperationalStatus(StrEnum):
    OPEN = "OPEN"
    LIMITED = "LIMITED"
    CLOSED = "CLOSED"
    UNKNOWN = "UNKNOWN"


class ApprovedAircraftCode(StrEnum):
    """Approved-aircraft codes printed in the CISRM base tables (p.107)."""

    S2 = "S2"  # CAL FIRE Air Tanker
    L = "L"  # Large Air Tanker (LAT)
    M = "M"  # MAFFS
    S = "S"  # Single Engine Air Tanker (SEAT)
    V = "V"  # Very Large Air Tanker (VLAT)


#: Sentinel for a base whose approved-aircraft cell is BLANK in the source table (Bishop,
#: BIH). This is not an empty approved set. Reading a blank cell as "nothing approved"
#: invents a restriction the source does not state; reading it as "everything approved"
#: invents a permission. Routing refuses to decide and reports why.
SOURCE_UNSPECIFIED = "SOURCE_UNSPECIFIED"


class IdProvenance(StrEnum):
    """How an identifier came to be attached to a record."""

    TRANSCRIBED_FROM_SOURCE = "TRANSCRIBED_FROM_SOURCE"
    FAA_APT_BASE_CROSSWALK = "FAA_APT_BASE_CROSSWALK"


# --------------------------------------------------------------------------------------
# Incidents
# --------------------------------------------------------------------------------------


class AttackPhase(StrEnum):
    INITIAL_ATTACK = "INITIAL_ATTACK"
    EXTENDED_ATTACK = "EXTENDED_ATTACK"


class VisibilityCondition(StrEnum):
    GOOD = "GOOD"
    MARGINAL = "MARGINAL"
    POOR = "POOR"
    UNKNOWN = "UNKNOWN"


# --------------------------------------------------------------------------------------
# Aerial supervision
# --------------------------------------------------------------------------------------


class SupervisionRole(StrEnum):
    ATGS = "ATGS"
    LEAD = "LEAD"
    ASM = "ASM"
    ATCO = "ATCO"
    HLCO = "HLCO"


class Severity(StrEnum):
    """How strongly a supervision rule binds, and therefore which mechanism enforces it.

    RECOMMENDED       - objective penalty. Never causes infeasibility.
    ORDER_REQUIRED    - the resource shall be ORDERED; operations may continue while it is
                        en route, on order, or unavailable. Produces an action item after
                        the solve. Never a constraint, and never causes infeasibility.
    OVERHEAD_REQUIRED - the resource shall be OVER the incident when air tactical
                        operations are conducted. A hard reified CP-SAT constraint.

    Source: CA_CISRM_2026 p.88 for the Required/Ordered distinction.
    """

    RECOMMENDED = "RECOMMENDED"
    ORDER_REQUIRED = "ORDER_REQUIRED"
    OVERHEAD_REQUIRED = "OVERHEAD_REQUIRED"


class RequirementStatus(StrEnum):
    """State of a supervision *requirement* under a given plan.

    Deliberately carries no movement information; that lives in ``ResourceStatus``. The
    display state ``ordered_en_route`` is derived from the pair, never stored.
    """

    NOT_TRIGGERED = "NOT_TRIGGERED"
    ORDER_REQUIRED = "ORDER_REQUIRED"
    REQUIRED_ON_SCENE = "REQUIRED_ON_SCENE"
    SATISFIED = "SATISFIED"

    #: The requirement could not be determined -- a rule fired but the data needed to
    #: judge whether it is met was missing. DATA_SPEC v0.2 section 5 declares this state
    #: and the code had no way to express it, so an undeterminable requirement had to be
    #: reported as one of the definite states. Silence is the wrong answer for a system
    #: this careful about unverified data.
    UNKNOWN = "UNKNOWN"

    # REMOVED: WAIVED_WITH_MITIGATION. It was declared and never produced by any code
    # path, and no source in this repository supports it. A "waived" supervision state
    # that nothing can justify is a way to make non-compliance look approved. A plan that
    # departs from the chart is labelled NONCOMPLIANT_EXPLORATORY at the plan level, where
    # a reader will actually see it, rather than softened at the requirement level.


class CoverageMode(StrEnum):
    """How many incidents one supervision resource covers.

    Phase 0 defaults to SINGLE_INCIDENT. Anything wider requires the scenario to state an
    explicit supervision group; proximity alone never implies shared coverage.
    """

    SINGLE_INCIDENT = "SINGLE_INCIDENT"
    MULTIPLE_STARTS = "MULTIPLE_STARTS"
    SHARED_AREA = "SHARED_AREA"


# --------------------------------------------------------------------------------------
# Demand
# --------------------------------------------------------------------------------------


class DemandCapUnit(StrEnum):
    """Unit a demand cap is expressed in.

    GALLONS saturates the objective. AIRCRAFT and SORTIES become hard assignment-count
    constraints instead: converting them into gallons would fabricate a payload assumption
    the source never made.
    """

    GALLONS = "GALLONS"
    AIRCRAFT = "AIRCRAFT"
    SORTIES = "SORTIES"


class DemandCapSource(StrEnum):
    USER_REQUEST = "USER_REQUEST"
    DISPATCH_ORDER = "DISPATCH_ORDER"
    SYNTHETIC_SCENARIO = "SYNTHETIC_SCENARIO"


# --------------------------------------------------------------------------------------
# Provenance
# --------------------------------------------------------------------------------------


class SourceType(StrEnum):
    PRIMARY_PUBLIC_GUIDANCE = "PRIMARY_PUBLIC_GUIDANCE"
    AGENCY_AIRCRAFT_SPECIFICATION = "AGENCY_AIRCRAFT_SPECIFICATION"
    TRAINING_GUIDANCE = "TRAINING_GUIDANCE"
    LIVE_OPERATIONAL_STATUS = "LIVE_OPERATIONAL_STATUS"
    LOCAL_POLICY = "LOCAL_POLICY"
    USER_PROVIDED = "USER_PROVIDED"
    #: A value supplied by the project's subject-matter expert from operational
    #: experience, not transcribed from a document. Ranks below a published source and
    #: above a model assumption -- and unlike either, it cannot be checked by re-reading
    #: a page, so it carries the expert's name and the date they gave it.
    SME_JUDGMENT = "SME_JUDGMENT"
    #: An operator describing practice in an interview or podcast. Corroborating context
    #: only: a recollection of a typical sortie is not a specification, and a range like
    #: "four to five hours" is not a limit a calculation may be built on. Records of this
    #: type carry use_as_aircraft_specification = False.
    OPERATOR_INTERVIEW = "OPERATOR_INTERVIEW"
    MODEL_ASSUMPTION = "MODEL_ASSUMPTION"
    DERIVED_VALUE = "DERIVED_VALUE"
    SYNTHETIC_SCENARIO = "SYNTHETIC_SCENARIO"
    PUBLIC_DATASET = "PUBLIC_DATASET"


class VerificationStatus(StrEnum):
    VERIFIED = "VERIFIED"
    UNVERIFIED = "UNVERIFIED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


# --------------------------------------------------------------------------------------
# Results
# --------------------------------------------------------------------------------------


class SolverStatus(StrEnum):
    OPTIMAL = "OPTIMAL"
    FEASIBLE = "FEASIBLE"
    INFEASIBLE = "INFEASIBLE"
    MODEL_INVALID = "MODEL_INVALID"
    UNKNOWN = "UNKNOWN"


class PlanCompliance(StrEnum):
    """Whether a plan respects policy, or was produced under an explicit relaxation."""

    COMPLIANT = "COMPLIANT"
    NONCOMPLIANT_EXPLORATORY = "NONCOMPLIANT_EXPLORATORY"


class DeviationReason(StrEnum):
    """Why the optimized plan diverged from the closest-resource baseline."""

    HIGHER_VALUE_AT_RISK_ELSEWHERE = "HIGHER_VALUE_AT_RISK_ELSEWHERE"
    SUPERVISION_UNAVAILABLE = "SUPERVISION_UNAVAILABLE"
    RELOAD_INCOMPATIBLE = "RELOAD_INCOMPATIBLE"
    NO_DIVERT_PROTECTED = "NO_DIVERT_PROTECTED"
    DUTY_OR_DAYLIGHT_LIMIT = "DUTY_OR_DAYLIGHT_LIMIT"
    DEMAND_CAP_REACHED = "DEMAND_CAP_REACHED"
    ORDER_TYPE_MATCH = "ORDER_TYPE_MATCH"

    #: The aircraft the baseline put here are working other incidents instead.
    #:
    #: WEAKER THAN HIGHER_VALUE_AT_RISK_ELSEWHERE ON PURPOSE. That one claims a cause --
    #: the optimizer preferred a more valuable fire -- and is only used when the value
    #: scores bear it out. This one claims only what was observed: the aircraft went
    #: somewhere, and here is where. On a board where the optimizer redistributes across
    #: fires of equal or lower value, no causal rung fits and the answer used to be
    #: UNEXPLAINED, which told a reader nothing they could act on. Naming the destinations
    #: is a fact they can evaluate.
    REDEPLOYED_ACROSS_INCIDENTS = "REDEPLOYED_ACROSS_INCIDENTS"

    #: Every difference here was forced by a HARD dispatcher instruction about a specific
    #: aircraft -- a hold, an exclusion, or a pin. Naming the objective as the cause would
    #: credit a human's decision to the optimizer. When an instruction explains only PART
    #: of a deviation, this is not the reason: the remainder is explained on its own terms
    #: and the instruction is named in the text, so the optimizer's decisions are not
    #: credited to the human either. Count limits never produce it; they are stated as
    #: context, because whether a limit changed anything is not knowable here.
    DISPATCHER_CONSTRAINT = "DISPATCHER_CONSTRAINT"

    UNEXPLAINED = "UNEXPLAINED"


class ViolationCode(StrEnum):
    """Hard-constraint violations reported by the independent validator.

    Every code here is something a plan must never contain. Unmet demand is NOT in this
    list: leaving an incident short is a cost the objective competes over, not an illegal
    plan.
    """

    UNREACHABLE = "UNREACHABLE"
    INSUFFICIENT_DUTY_FOR_FIRST_SORTIE = "INSUFFICIENT_DUTY_FOR_FIRST_SORTIE"
    RETURN_AFTER_DAYLIGHT_CUTOFF = "RETURN_AFTER_DAYLIGHT_CUTOFF"
    SEAT_ON_GROUND_AFTER_SUNSET_PLUS_30 = "SEAT_ON_GROUND_AFTER_SUNSET_PLUS_30"
    NIGHT_OPS_NOT_AUTHORIZED = "NIGHT_OPS_NOT_AUTHORIZED"
    AIRCRAFT_NOT_NIGHT_CAPABLE = "AIRCRAFT_NOT_NIGHT_CAPABLE"
    CAPABILITY_MISMATCH = "CAPABILITY_MISMATCH"
    WIND_EXCEEDS_AIRCRAFT_LIMIT = "WIND_EXCEEDS_AIRCRAFT_LIMIT"
    MISSING_CRUISE_SPEED = "MISSING_CRUISE_SPEED"
    NO_COMPATIBLE_REFILL_SITE = "NO_COMPATIBLE_REFILL_SITE"
    VLAT_RELOAD_BASE_NOT_APPROVED = "VLAT_RELOAD_BASE_NOT_APPROVED"
    REFILL_SITE_COMPATIBILITY_UNKNOWN = "REFILL_SITE_COMPATIBILITY_UNKNOWN"
    SITE_CLOSED = "SITE_CLOSED"
    SITE_MATERIAL_UNAVAILABLE = "SITE_MATERIAL_UNAVAILABLE"
    AIRCRAFT_DOUBLE_ASSIGNED = "AIRCRAFT_DOUBLE_ASSIGNED"
    NO_DIVERT_VIOLATED = "NO_DIVERT_VIOLATED"
    SUPERVISION_OVERHEAD_MISSING = "SUPERVISION_OVERHEAD_MISSING"
    SUPERVISION_ENDORSEMENT_MISSING = "SUPERVISION_ENDORSEMENT_MISSING"
    SUPERVISOR_OVER_TOO_MANY_INCIDENTS = "SUPERVISOR_OVER_TOO_MANY_INCIDENTS"
    DEMAND_CAP_EXCEEDED = "DEMAND_CAP_EXCEEDED"
    ICS_TYPE_PAYLOAD_MISMATCH = "ICS_TYPE_PAYLOAD_MISMATCH"
    DISPATCHER_HARD_CONSTRAINT_VIOLATED = "DISPATCHER_HARD_CONSTRAINT_VIOLATED"
    UNASSIGNED_AIRCRAFT_IN_PLAN = "UNASSIGNED_AIRCRAFT_IN_PLAN"
    #: The plan claims a sortie count or gallon figure the validator cannot reproduce.
    #: Not a policy breach -- an internal inconsistency, which is worth catching loudly
    #: because it means the solver and the checker disagree about physics.
    CAPACITY_CLAIM_MISMATCH = "CAPACITY_CLAIM_MISMATCH"
    SUPERVISION_ONLY_AIRCRAFT_ASSIGNED = "SUPERVISION_ONLY_AIRCRAFT_ASSIGNED"
