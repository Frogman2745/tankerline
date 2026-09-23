"""Value at risk.

This module encodes what Tankerline considers worth protecting, which makes it the single
most consequential file for the subject-matter expert to review. Every weight is a
placeholder in ops_parameters.yaml. None of them has a public basis, and the author of
this codebase is not qualified to supply one.

An incident that carries its own ``value_at_risk_score`` uses it directly; the attribute
formula is only a fallback for scenarios that do not state one.
"""

from __future__ import annotations

from tankerline.config.parameters import OpsParameters
from tankerline.domain.enums import AttackPhase
from tankerline.domain.incident import Incident


def value_at_risk(incident: Incident, params: OpsParameters) -> float:
    """The weight the objective applies to capacity delivered to this incident."""
    if params.prefer_explicit_value_at_risk and incident.value_at_risk_score > 0:
        return incident.value_at_risk_score

    score = params.value_at_risk_weight("base")

    # Lower incident_priority means higher priority, so the multiplier is divided by it.
    score += params.value_at_risk_weight("priority_multiplier") / max(1, incident.incident_priority)

    if incident.congested_or_wui:
        score += params.value_at_risk_weight("congested_or_wui_bonus")

    if incident.attack_phase is AttackPhase.INITIAL_ATTACK:
        score += params.value_at_risk_weight("initial_attack_bonus")

    return score


def scaled_value_at_risk(incident: Incident, params: OpsParameters) -> int:
    """Integer-scaled value at risk.

    CP-SAT does not do floating point, so weights become fixed-point integers. The
    denominator lives in ops_parameters.yaml rather than being written here as a literal.
    """
    return int(round(value_at_risk(incident, params) * params.value_weight_scale))
