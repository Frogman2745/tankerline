"""Supervision rules as CP-SAT constraints.

Every trigger is reified against the plan's own decision variables, so a rule fires
because of what the plan does rather than because of something the scenario asserted in
advance.

Two counting rules differ deliberately, and the difference is load-bearing. The general
three-or-more rule counts *aircraft*, supervision included, and a supervisor may satisfy
the requirement while also contributing to the count -- which is fine, because the rule is
evaluated against the completed assignment set rather than iteratively. The Level 2 SEAT
rule counts *other tactical aircraft*, supervision excluded, per NWCG_PMS_505_2025. Were
supervision counted there too, assigning a supervisor could trip a further supervision
requirement.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ortools.sat.python import cp_model

from tankerline.domain.enums import AircraftCategory, SeatLevel, Severity
from tankerline.domain.supervision import SupervisionRule, TriggerKind
from tankerline.solver.context import SolveContext

#: Aircraft flags a rule may test, mapped to the attribute that carries them.
#:
#: ASSUMPTION: an unknown ia_rated (None) does NOT trigger the not-IA-rated rule. The
#: alternative -- treating unknown as unrated -- would demand supervision on the basis of
#: missing data rather than of a stated fact. Neither reading is free, and this one is
#: recorded here rather than buried.
#: TODO(SME): verify which reading dispatch actually applies.
TESTABLE_FLAGS = frozenset({"ia_rated", "foreign_government"})


@dataclass
class SupervisionVars:
    """The variables supervision rules contribute to the model."""

    triggers: dict[tuple[str, str], cp_model.IntVar] = field(default_factory=dict)
    group_met: dict[tuple[str, str, int], cp_model.IntVar] = field(default_factory=dict)
    #: Violations of an OVERHEAD_REQUIRED rule, only created under policy relaxation.
    relaxed_violations: dict[tuple[str, str], cp_model.IntVar] = field(default_factory=dict)
    #: Unmet RECOMMENDED rules, which become objective penalties.
    unmet_recommended: dict[tuple[str, str], cp_model.IntVar] = field(default_factory=dict)


def _flag_value(aircraft: object, flag_name: str) -> bool | None:
    if flag_name not in TESTABLE_FLAGS:
        raise ValueError(f"supervision rules may not test {flag_name!r}")
    return getattr(aircraft, flag_name)


def _build_trigger(
    model: cp_model.CpModel,
    ctx: SolveContext,
    rule: SupervisionRule,
    incident_id: str,
    x: dict[tuple[str, str], cp_model.IntVar],
    sup: dict[tuple[str, str], cp_model.IntVar],
) -> cp_model.IntVar | None:
    """A literal that is true exactly when ``rule`` fires for this incident.

    Returns ``None`` when the rule cannot possibly fire, so no variable is created.
    """
    incident = ctx.scenario.incident(incident_id)
    trigger = rule.trigger
    name = f"trig_{rule.rule_id}_{incident_id}"

    def assigned_literals(predicate) -> list[cp_model.IntVar]:
        literals = []
        for (aircraft_id, inc_id), var in x.items():
            if inc_id != incident_id:
                continue
            if predicate(ctx.state(aircraft_id).aircraft):
                literals.append(var)
        return literals

    match trigger.kind:
        case TriggerKind.CATEGORY_ASSIGNED:
            literals = assigned_literals(lambda a: a.aircraft_category is trigger.category)
            if not literals:
                return None
            var = model.NewBoolVar(name)
            model.AddMaxEquality(var, literals)
            return var

        case TriggerKind.AIRCRAFT_FLAG:
            literals = assigned_literals(
                lambda a: _flag_value(a, trigger.flag_name or "") is trigger.flag_value
            )
            if not literals:
                return None
            var = model.NewBoolVar(name)
            model.AddMaxEquality(var, literals)
            return var

        case TriggerKind.SUPERVISION_REQUESTED_BY_NONEMPTY:
            if not incident.supervision_requested_by:
                return None
            # Gated on operations actually being conducted. CA_CISRM_2026 p.88 defines
            # Required as "shall be over the incident WHEN AIR TACTICAL OPERATIONS ARE
            # CONDUCTED" -- so a request for supervision cannot demand a supervisor over an
            # incident no aircraft are working.
            literals = assigned_literals(lambda a: True)
            if not literals:
                return None
            var = model.NewBoolVar(name)
            model.AddMaxEquality(var, literals)
            return var

        case TriggerKind.CONGESTED_WUI_RETARDANT:
            if not incident.congested_or_wui:
                return None
            from tankerline.domain.enums import MissionCapability

            literals = assigned_literals(
                lambda a: MissionCapability.RETARDANT_DROP in a.mission_capabilities
            )
            if not literals:
                return None
            var = model.NewBoolVar(name)
            model.AddMaxEquality(var, literals)
            return var

        case TriggerKind.WEATHER_COMPLEXITY:
            from tankerline.domain.enums import VisibilityCondition

            marginal = incident.visibility_condition in {
                VisibilityCondition.MARGINAL,
                VisibilityCondition.POOR,
            }
            if not (marginal or incident.turbulence_or_weather_complexity):
                return None
            literals = assigned_literals(lambda a: True)
            if not literals:
                return None
            var = model.NewBoolVar(name)
            model.AddMaxEquality(var, literals)
            return var

        case TriggerKind.DROP_IN_LOWLIGHT_BAND:
            band = ctx.params.low_light_band_minutes
            light = ctx.light_windows[incident_id]
            literals = []
            for (aircraft_id, inc_id), var_x in x.items():
                if inc_id != incident_id:
                    continue
                aircraft = ctx.state(aircraft_id).aircraft
                if aircraft.aircraft_category is not trigger.category:
                    continue
                capacity = ctx.capacity(aircraft_id, incident_id)
                if capacity is None:
                    continue
                if any(light.is_in_low_light_band(t, band) for t in capacity.drop_times):
                    literals.append(var_x)
            if not literals:
                return None
            var = model.NewBoolVar(name)
            model.AddMaxEquality(var, literals)
            return var

        case TriggerKind.AIRCRAFT_COUNT_AT_LEAST:
            threshold = trigger.threshold or 0
            # Counts AIRCRAFT, crewed only, and includes supervision when the rule says so.
            counted = [
                v
                for (aircraft_id, inc_id), v in x.items()
                if inc_id == incident_id and ctx.state(aircraft_id).aircraft.is_manned
            ]
            if trigger.count_supervision_aircraft:
                counted += [v for (_, inc_id), v in sup.items() if inc_id == incident_id]
            if len(counted) < threshold:
                return None
            var = model.NewBoolVar(name)
            model.Add(sum(counted) >= threshold).OnlyEnforceIf(var)
            model.Add(sum(counted) <= threshold - 1).OnlyEnforceIf(var.Not())
            return var

        case TriggerKind.LEVEL_2_SEAT_WITH_OTHER_TACTICAL:
            threshold = trigger.threshold or 0
            seat_literals = []
            for (aircraft_id, inc_id), var_x in x.items():
                if inc_id != incident_id:
                    continue
                aircraft = ctx.state(aircraft_id).aircraft
                if (
                    aircraft.aircraft_category is not AircraftCategory.SINGLE_ENGINE_AIRTANKER
                    or aircraft.seat_level is not SeatLevel.LEVEL_2
                ):
                    continue

                # Other TACTICAL aircraft only: supervision is excluded here, unlike the
                # general count rule above.
                others = [
                    v
                    for (other_id, other_inc), v in x.items()
                    if other_inc == incident_id
                    and other_id != aircraft_id
                    and ctx.state(other_id).aircraft.is_tactical_resource
                ]
                if len(others) < threshold:
                    continue

                seat_trigger = model.NewBoolVar(f"{name}_{aircraft_id}")
                # seat_trigger => this SEAT assigned AND enough other tactical aircraft
                model.AddImplication(seat_trigger, var_x)
                model.Add(sum(others) >= threshold).OnlyEnforceIf(seat_trigger)
                # and the converse, so the trigger cannot be left false to dodge the rule
                both = model.NewBoolVar(f"{name}_{aircraft_id}_enough")
                model.Add(sum(others) >= threshold).OnlyEnforceIf(both)
                model.Add(sum(others) <= threshold - 1).OnlyEnforceIf(both.Not())
                model.AddBoolOr([var_x.Not(), both.Not(), seat_trigger])
                seat_literals.append(seat_trigger)

            if not seat_literals:
                return None
            var = model.NewBoolVar(name)
            model.AddMaxEquality(var, seat_literals)
            return var

    return None


def add_supervision_constraints(
    model: cp_model.CpModel,
    ctx: SolveContext,
    x: dict[tuple[str, str], cp_model.IntVar],
    sup: dict[tuple[str, str], cp_model.IntVar],
) -> SupervisionVars:
    """Add every in-model supervision rule and return the variables created.

    ORDER_REQUIRED rules are deliberately absent: they produce action items after the
    solve and must never constrain it.
    """
    vars_ = SupervisionVars()
    if not ctx.scenario.supervision_constraints_enabled:
        return vars_

    relaxing = ctx.scenario.allow_policy_relaxation

    for incident in ctx.scenario.incidents:
        night = incident.night_ops_authorized
        applicable = ctx.ruleset.applicable_to(night_ops_authorized=night)

        for rule in applicable:
            if rule.is_action_item_only:
                continue

            trigger = _build_trigger(model, ctx, rule, incident.incident_id, x, sup)
            if trigger is None:
                continue
            key = (rule.rule_id, incident.incident_id)
            vars_.triggers[key] = trigger

            met_literals: list[cp_model.IntVar] = []
            for index, group in enumerate(rule.requirement.all_of):
                eligible = [
                    sup[(resource.supervision_resource_id, incident.incident_id)]
                    for resource in ctx.supervision_resources
                    if (resource.supervision_resource_id, incident.incident_id) in sup
                    and group.is_satisfied_by(
                        resource.supervision_role,
                        resource.endorsements,
                        ctx.ruleset.role_satisfaction,
                    )
                ]
                met = model.NewBoolVar(f"met_{rule.rule_id}_{incident.incident_id}_{index}")
                if eligible:
                    model.AddMaxEquality(met, eligible)
                else:
                    # Nothing in the scenario could satisfy this group.
                    model.Add(met == 0)
                vars_.group_met[(rule.rule_id, incident.incident_id, index)] = met
                met_literals.append(met)

            if rule.severity is Severity.OVERHEAD_REQUIRED:
                if relaxing:
                    violation = model.NewBoolVar(f"relaxed_{rule.rule_id}_{incident.incident_id}")
                    vars_.relaxed_violations[key] = violation
                    for met in met_literals:
                        # trigger and not met => violation
                        model.AddBoolOr([trigger.Not(), met, violation])
                else:
                    for met in met_literals:
                        model.AddBoolOr([trigger.Not(), met])

            elif rule.severity is Severity.RECOMMENDED:
                unmet = model.NewBoolVar(f"unmet_{rule.rule_id}_{incident.incident_id}")
                vars_.unmet_recommended[key] = unmet
                for met in met_literals:
                    model.AddBoolOr([trigger.Not(), met, unmet])

    return vars_
