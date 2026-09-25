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


# `scaled_value_at_risk` used to live here, multiplying by a configured fixed-point
# denominator. Nothing called it, and the denominator was 1, so wiring it up would have
# changed no number -- which is why the disconnection went unnoticed. solver/context.py
# rounds this score inline, as solver/model.py does for gallons.
