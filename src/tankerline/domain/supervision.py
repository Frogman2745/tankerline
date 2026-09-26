"""Aerial supervision: resources, rules-as-data, and rule evaluation.

Supervision rules are data, not code. A rule names what makes it fire, what would satisfy
it, and how hard it binds -- and every rule cites its own page rather than inheriting a
chapter range.

The severity a rule carries determines which mechanism enforces it, and the three
mechanisms are genuinely different:

    RECOMMENDED        -> an objective penalty. Never causes infeasibility.
    ORDER_REQUIRED     -> an action item produced after the solve. Not a constraint at
                          all: operations may continue while the resource is en route, on
                          order, or unavailable (CA_CISRM_2026 p.88).
    OVERHEAD_REQUIRED  -> a hard reified constraint in the CP-SAT model.

Only OVERHEAD_REQUIRED rules can make a scenario infeasible.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Self

from pydantic import ConfigDict, Field, model_validator

from tankerline.domain.enums import (
    AircraftCategory,
    CoverageMode,
    PolicyProfile,
    RequirementStatus,
    ResourceStatus,
    Severity,
    SupervisionRole,
)
from tankerline.domain.provenance import Citation, Provenanced


class TriggerKind(StrEnum):
    """What makes a supervision rule fire.

    Every trigger is evaluated against the *plan*, never against an input count. Asking
    the scenario how many aircraft will be over an incident presupposes the answer the
    allocator is meant to produce.
    """

    #: N or more aircraft over or assigned to the incident.
    AIRCRAFT_COUNT_AT_LEAST = "AIRCRAFT_COUNT_AT_LEAST"
    #: Any aircraft of the named category is assigned.
    CATEGORY_ASSIGNED = "CATEGORY_ASSIGNED"
    #: Any assigned aircraft carries the named boolean flag at the named value.
    AIRCRAFT_FLAG = "AIRCRAFT_FLAG"
    #: The incident names any role in supervision_requested_by.
    SUPERVISION_REQUESTED_BY_NONEMPTY = "SUPERVISION_REQUESTED_BY_NONEMPTY"
    #: An assigned aircraft of the named category drops inside a low-light band.
    DROP_IN_LOWLIGHT_BAND = "DROP_IN_LOWLIGHT_BAND"
    #: A Level 2 SEAT is assigned alongside more than N other tactical aircraft.
    LEVEL_2_SEAT_WITH_OTHER_TACTICAL = "LEVEL_2_SEAT_WITH_OTHER_TACTICAL"
    #: A retardant drop is planned in a congested or urban-interface area.
    CONGESTED_WUI_RETARDANT = "CONGESTED_WUI_RETARDANT"
    #: Marginal weather, poor visibility, or turbulence at the incident.
    WEATHER_COMPLEXITY = "WEATHER_COMPLEXITY"


class Trigger(Provenanced):
    """The condition under which a rule fires."""

    model_config = ConfigDict(extra="forbid")

    kind: TriggerKind
    category: AircraftCategory | None = None
    flag_name: str | None = None
    flag_value: bool = True
    threshold: int | None = None
    #: Whether supervision-only aircraft count toward ``threshold``.
    #:
    #: True for California's general three-or-more-aircraft rule, which counts *aircraft*.
    #: False for the Level 2 SEAT rule, which counts *other tactical aircraft* -- PMS 505
    #: distinguishes supervision resources from tactical ones, giving helicopters,
    #: airtankers and water scoopers as examples of the latter.
    count_supervision_aircraft: bool = True

    @model_validator(mode="after")
    def _required_parameters_present(self) -> Self:
        needs_category = {TriggerKind.CATEGORY_ASSIGNED, TriggerKind.DROP_IN_LOWLIGHT_BAND}
        if self.kind in needs_category and self.category is None:
            raise ValueError(f"trigger {self.kind.value} requires a category")
        if self.kind is TriggerKind.AIRCRAFT_FLAG and not self.flag_name:
            raise ValueError("trigger AIRCRAFT_FLAG requires a flag_name")
        needs_threshold = {
            TriggerKind.AIRCRAFT_COUNT_AT_LEAST,
            TriggerKind.LEVEL_2_SEAT_WITH_OTHER_TACTICAL,
        }
        if self.kind in needs_threshold and self.threshold is None:
            raise ValueError(f"trigger {self.kind.value} requires a threshold")
        return self


class RequirementGroup(Provenanced):
    """A disjunction of roles, any one of which satisfies this part of a requirement.

    "Required if no ATGS" and "Required if no Lead/ATCO/ASM" both mean *either role
    satisfies the rule*, so they become ``any_of`` rather than separate rules.
    """

    model_config = ConfigDict(extra="forbid")

    any_of: tuple[SupervisionRole, ...] = Field(min_length=1)
    #: An endorsement the satisfying resource must also hold, e.g. VLAT_LEAD, MAFFS_LEAD.
    endorsement: str | None = None

    def is_satisfied_by(
        self,
        role: SupervisionRole,
        endorsements: tuple[str, ...],
        role_satisfaction: dict[SupervisionRole, frozenset[SupervisionRole]],
    ) -> bool:
        effective = role_satisfaction.get(role, frozenset({role}))
        if not effective & set(self.any_of):
            return False
        return self.endorsement is None or self.endorsement in endorsements

    def describe(self) -> str:
        roles = "/".join(r.value for r in self.any_of)
        return f"{roles} with {self.endorsement}" if self.endorsement else roles


class Requirement(Provenanced):
    """What must be over the incident for a rule to be satisfied.

    ``all_of`` holds requirement groups that must *all* be met; each group is itself a
    disjunction. The nesting is not decoration -- two chart rows genuinely need it. The
    Requested row demands "Lead/ATCO/ASM **and** ATGS", and the Weather row the same. A
    flat disjunction cannot say that.
    """

    model_config = ConfigDict(extra="forbid")

    all_of: tuple[RequirementGroup, ...] = Field(min_length=1)

    #: A permitted substitute when nothing in ``all_of`` is available.
    #:
    #: Used by California's congested-area rule, where Lead/ATCO/ASM is ordered first and
    #: ATGS may be used if no Lead is available. That is a preference with a fallback, not
    #: a plain four-way disjunction, and flattening it would lose the ordering the action
    #: item needs to communicate.
    fallback: RequirementGroup | None = None

    def describe(self) -> str:
        primary = " and ".join(g.describe() for g in self.all_of)
        if self.fallback is None:
            return primary
        return f"{primary} (or {self.fallback.describe()} if none available)"


class SupervisionRule(Provenanced):
    """One row of a supervision requirements chart, as data."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str
    description: str
    trigger: Trigger
    requirement: Requirement
    severity: Severity
    policy_profile: PolicyProfile
    citation: Citation

    #: The California supervision chart does not apply to night aviation operations
    #: (CA_CISRM_2026 p.90 footnote). Rules marked False are not instantiated for an
    #: incident whose night_ops_authorized gate is open.
    applies_to_night_ops: bool = False

    #: Phrases that must appear on the cited page of the primary source.
    #:
    #: These make the citation checkable rather than decorative. A rule whose anchors no
    #: longer appear at its cited page has drifted from the document that justifies it,
    #: and tests/test_sop_rule_provenance.py fails rather than letting the citation rot.
    source_anchors: tuple[str, ...] = ()

    @property
    def is_hard(self) -> bool:
        """Whether this rule enters the CP-SAT model as a hard constraint."""
        return self.severity is Severity.OVERHEAD_REQUIRED

    @property
    def is_action_item_only(self) -> bool:
        """ORDER_REQUIRED rules never constrain; they produce an action item."""
        return self.severity is Severity.ORDER_REQUIRED


class SupervisionResource(Provenanced):
    """An aerial supervision resource and the incidents it may cover."""

    model_config = ConfigDict(extra="forbid")

    supervision_resource_id: str
    supervision_role: SupervisionRole
    resource_status: ResourceStatus = ResourceStatus.AVAILABLE_AT_BASE

    current_location_id: str | None = None
    current_latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    current_longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    available_at: datetime | None = None

    endorsements: tuple[str, ...] = ()
    supported_operation_types: tuple[str, ...] = ()

    #: The airframe this resource is flying, e.g. ``CAL_FIRE_OV10A``.
    #:
    #: ENDURANCE BELONGS TO THE AIRFRAME, NOT THE ROLE, which is the correction the SME
    #: specification made. An OV-10 operating as an ASM retains OV-10 endurance, so naming
    #: the platform here is what lets a verified figure be used instead of the conservative
    #: category default. ``None`` falls back to the role's temporary default, and that
    #: default carries its own verification_status into the reach decision.
    platform: str | None = None

    #: This airframe's gross endurance, BEFORE reserve, if the record states its own.
    #:
    #: Gross is load-bearing. The fuel budget subtracts the reserve exactly once, so a
    #: figure that had already had reserve removed would be charged twice -- and the only
    #: symptom would be plans that are quietly more conservative than the aircraft is.
    gross_endurance_minutes_before_reserve: int | None = Field(default=None, gt=0)

    #: This airframe's cruise speed, on the record, with no role fallback anywhere.
    #:
    #: Delivery aircraft got theirs first; supervision resources were left reading a
    #: category average, and the sensitivity sweep then ranked that average second, third
    #: and fifth of every placeholder in the model. It ranked that high for a structural
    #: reason: supervision is a HARD constraint, so a speed that is wrong for this
    #: airframe does not make a plan worse, it makes a different plan illegal.
    #:
    #: ``None`` means the record is incomplete, never "use the role default". Reach
    #: refuses to compute rather than substituting a number nobody supplied.
    cruise_speed_knots: float | None = Field(default=None, gt=0.0)

    #: Coverage. One ATGS can support multiple fire starts -- PMS 505 p.99 describes the
    #: responsibilities -- but proximity alone never implies simultaneous coverage. Phase 0
    #: defaults to one incident, and anything wider requires the scenario to state a
    #: supervision group explicitly.
    supervision_group_id: str | None = None
    coverage_mode: CoverageMode = CoverageMode.SINGLE_INCIDENT
    coverage_basis: str | None = None
    max_simultaneous_incidents: int = Field(default=1, ge=1)
    manual_approval_required: bool = False

    @model_validator(mode="after")
    def _wider_coverage_states_its_basis(self) -> Self:
        if self.coverage_mode is CoverageMode.SINGLE_INCIDENT:
            return self
        if self.supervision_group_id is None:
            raise ValueError(
                f"supervision resource {self.supervision_resource_id!r} declares "
                f"coverage_mode {self.coverage_mode.value} without a supervision_group_id; "
                "shared coverage requires incidents to be explicitly grouped, never "
                "inferred from proximity"
            )
        if self.max_simultaneous_incidents <= 1:
            raise ValueError(
                f"supervision resource {self.supervision_resource_id!r} declares "
                f"coverage_mode {self.coverage_mode.value} but allows only "
                f"{self.max_simultaneous_incidents} incident"
            )
        return self

    def may_cover(self, incident_supervision_group_id: str | None) -> bool:
        """Whether this resource may be assigned over an incident at all."""
        if self.coverage_mode is CoverageMode.SINGLE_INCIDENT:
            return True
        return (
            incident_supervision_group_id is not None
            and incident_supervision_group_id == self.supervision_group_id
        )


class RuleEvaluation(Provenanced):
    """The state of one rule against one incident under one plan."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str
    incident_id: str
    severity: Severity
    status: RequirementStatus
    citation: Citation

    satisfied_by: tuple[str, ...] = ()
    unmet_groups: tuple[str, ...] = ()
    action_item: str | None = None

    def ordered_en_route(self, supervisor_status: ResourceStatus | None) -> bool:
        """Derived display state, never stored.

        Combining a requirement's state with a resource's movement into one persisted enum
        is what made the old ``ORDERED_EN_ROUTE`` value ambiguous; deriving it keeps both
        halves independently meaningful.
        """
        return (
            self.status in {RequirementStatus.ORDER_REQUIRED, RequirementStatus.REQUIRED_ON_SCENE}
            and supervisor_status is ResourceStatus.EN_ROUTE
        )


#: Which aircraft category each supervision role is treated as, for CATEGORY-WIDE limits.
#:
#: This no longer supplies a cruise speed. Speed is per airframe and lives on the resource
#: record, because it is a property of the aeroplane and not of the role; the map is now
#: only for limits that genuinely are stated per category -- the wind limit and the
#: mobilization time -- both of which remain TODO(SME) in their own right.
#:
#: TODO(SME): verify that an ATGS platform sits under AIR_TACTICAL's wind limit, a Lead
#: under LEAD_PLANE's, and so on. This is a mapping of role onto category, not a claim
#: about any particular airframe.
ROLE_SPEED_CATEGORY: dict[SupervisionRole, AircraftCategory] = {
    SupervisionRole.ATGS: AircraftCategory.AIR_TACTICAL,
    SupervisionRole.ATCO: AircraftCategory.AIR_TACTICAL,
    SupervisionRole.LEAD: AircraftCategory.LEAD_PLANE,
    SupervisionRole.ASM: AircraftCategory.ASM,
    SupervisionRole.HLCO: AircraftCategory.HELICOPTER,
}


#: Which roles a given role can satisfy.
#:
#: An ASM performs Lead and ATGS duties simultaneously (CA_CISRM_2026 p.90), so an ASM
#: satisfies a group asking for either. Expressed as data rather than branching logic so
#: the SME can correct it without touching Python.
#:
#: TODO(SME): verify this expansion. In particular, confirm that an ASM satisfies an ATGS
#: requirement for every rule, and not only where a rule's any_of already names ASM.
DEFAULT_ROLE_SATISFACTION: dict[SupervisionRole, frozenset[SupervisionRole]] = {
    SupervisionRole.ATGS: frozenset({SupervisionRole.ATGS}),
    SupervisionRole.LEAD: frozenset({SupervisionRole.LEAD}),
    SupervisionRole.ATCO: frozenset({SupervisionRole.ATCO}),
    SupervisionRole.HLCO: frozenset({SupervisionRole.HLCO}),
    SupervisionRole.ASM: frozenset(
        {SupervisionRole.ASM, SupervisionRole.LEAD, SupervisionRole.ATGS}
    ),
}
