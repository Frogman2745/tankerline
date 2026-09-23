"""Post-solve supervision reporting, from the solver's point of view.

This turns the solved plan into per-rule states and action items. It is NOT the validator:
``tankerline.validation`` re-derives all of this from scratch, and a property test asserts
the two agree. If both sides shared this module, the validator would be confirming the
solver's reasoning rather than checking it, and the zero-violations result would mean
nothing.
"""

from __future__ import annotations

from tankerline.domain.enums import RequirementStatus, Severity
from tankerline.domain.plan import ActionItem, Assignment, SupervisionAssignment
from tankerline.domain.supervision import RuleEvaluation, SupervisionRule
from tankerline.solver.context import SolveContext
from tankerline.solver.trigger_eval import rule_fires_for


def _satisfying_resources(
    ctx: SolveContext,
    rule: SupervisionRule,
    group_index: int,
    incident_id: str,
    supervision_assignments: list[SupervisionAssignment],
) -> tuple[str, ...]:
    group = rule.requirement.all_of[group_index]
    satisfying = []
    for placed in supervision_assignments:
        if placed.incident_id != incident_id:
            continue
        resource = ctx.scenario.supervision_resource(placed.supervision_resource_id)
        if group.is_satisfied_by(
            resource.supervision_role, resource.endorsements, ctx.ruleset.role_satisfaction
        ):
            satisfying.append(resource.supervision_resource_id)
    return tuple(satisfying)


def _fallback_satisfied(
    ctx: SolveContext,
    rule: SupervisionRule,
    incident_id: str,
    supervision_assignments: list[SupervisionAssignment],
) -> tuple[str, ...]:
    fallback = rule.requirement.fallback
    if fallback is None:
        return ()
    satisfying = []
    for placed in supervision_assignments:
        if placed.incident_id != incident_id:
            continue
        resource = ctx.scenario.supervision_resource(placed.supervision_resource_id)
        if fallback.is_satisfied_by(
            resource.supervision_role, resource.endorsements, ctx.ruleset.role_satisfaction
        ):
            satisfying.append(resource.supervision_resource_id)
    return tuple(satisfying)


def evaluate_rules_against_plan(
    ctx: SolveContext,
    assignments: list[Assignment],
    supervision_assignments: list[SupervisionAssignment],
) -> tuple[list[RuleEvaluation], list[ActionItem]]:
    """Report each rule's state under this plan, and raise the action items it implies."""
    evaluations: list[RuleEvaluation] = []
    action_items: list[ActionItem] = []

    if not ctx.scenario.supervision_constraints_enabled:
        return evaluations, action_items

    for incident in ctx.scenario.incidents:
        incident_id = incident.incident_id
        applicable = ctx.ruleset.applicable_to(
            night_ops_authorized=incident.night_ops_authorized
        )

        for rule in applicable:
            fires = rule_fires_for(ctx, rule, incident_id, assignments, supervision_assignments)

            if not fires:
                evaluations.append(
                    RuleEvaluation(
                        rule_id=rule.rule_id,
                        incident_id=incident_id,
                        severity=rule.severity,
                        status=RequirementStatus.NOT_TRIGGERED,
                        citation=rule.citation,
                    )
                )
                continue

            satisfied_by: list[str] = []
            unmet_groups: list[str] = []
            for index, group in enumerate(rule.requirement.all_of):
                found = _satisfying_resources(
                    ctx, rule, index, incident_id, supervision_assignments
                )
                if found:
                    satisfied_by.extend(found)
                else:
                    unmet_groups.append(group.describe())

            fallback_used = ()
            if unmet_groups and rule.requirement.fallback is not None:
                fallback_used = _fallback_satisfied(
                    ctx, rule, incident_id, supervision_assignments
                )

            if not unmet_groups:
                status = RequirementStatus.SATISFIED
            elif rule.severity is Severity.ORDER_REQUIRED:
                status = RequirementStatus.ORDER_REQUIRED
            elif rule.severity is Severity.OVERHEAD_REQUIRED:
                status = RequirementStatus.REQUIRED_ON_SCENE
            else:
                status = RequirementStatus.ORDER_REQUIRED

            evaluations.append(
                RuleEvaluation(
                    rule_id=rule.rule_id,
                    incident_id=incident_id,
                    severity=rule.severity,
                    status=status,
                    citation=rule.citation,
                    satisfied_by=tuple(dict.fromkeys(satisfied_by + list(fallback_used))),
                    unmet_groups=tuple(unmet_groups),
                    action_item=None,
                )
            )

            if rule.severity is Severity.ORDER_REQUIRED and unmet_groups:
                action_items.append(
                    ActionItem(
                        incident_id=incident_id,
                        rule_id=rule.rule_id,
                        text=_order_text(rule, incident_id, unmet_groups, bool(fallback_used)),
                        severity=rule.severity,
                        citation=rule.citation,
                    )
                )

    return evaluations, action_items


def _order_text(
    rule: SupervisionRule,
    incident_id: str,
    unmet_groups: list[str],
    fallback_in_use: bool,
) -> str:
    """Wording for an ORDER_REQUIRED action item.

    The fallback's ordering matters here: 'order a Lead, or use the ATGS already overhead'
    says something different from 'order a Lead or an ATGS', and the congested-area rule
    means the former.
    """
    needed = " and ".join(unmet_groups)
    base = f"Order {needed} for {incident_id}"
    if rule.requirement.fallback is not None:
        substitute = rule.requirement.fallback.describe()
        if fallback_in_use:
            return (
                f"{base}. {substitute} is currently covering it as the permitted "
                "substitute; the primary resource remains ordered."
            )
        return f"{base}. {substitute} may be used if none is available."
    return f"{base}."
