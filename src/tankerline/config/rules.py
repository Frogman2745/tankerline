"""Loading the supervision rule set.

Rules are data. This module turns the YAML into validated ``SupervisionRule`` objects and
refuses anything whose profile does not match the one requested -- applying one
jurisdiction's supervision chart under another's name is a policy error, not a
convenience.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from tankerline.domain.enums import PolicyProfile, Severity, SupervisionRole
from tankerline.domain.supervision import (
    DEFAULT_ROLE_SATISFACTION,
    SupervisionRule,
)
from tankerline.paths import config_dir

DEFAULT_RULES_PATH = config_dir() / "supervision_rules.yaml"


class ProfileNotImplementedError(ValueError):
    """A jurisdictional profile was selected that has no rule set behind it.

    A distinct type so callers can catch exactly this and tests can assert it, rather than
    matching on the text of a generic ValueError. Subclasses ValueError so existing
    handlers keep working.
    """


class RuleSet:
    """The supervision rules in force for one policy profile."""

    def __init__(
        self,
        rules: tuple[SupervisionRule, ...],
        role_satisfaction: dict[SupervisionRole, frozenset[SupervisionRole]],
        policy_profile: PolicyProfile,
    ) -> None:
        self.rules = rules
        self.role_satisfaction = role_satisfaction
        self.policy_profile = policy_profile

    @classmethod
    def load(
        cls,
        path: Path | None = None,
        *,
        policy_profile: PolicyProfile = PolicyProfile.CALIFORNIA_CISRM_2026,
    ) -> RuleSet:
        raw = yaml.safe_load((path or DEFAULT_RULES_PATH).read_text(encoding="utf-8"))

        file_profile = PolicyProfile(raw["policy_profile"])
        if file_profile is not policy_profile:
            # Say "not implemented", not "file mismatch". The old wording read as though
            # the caller needed a different rule file, when in fact no federal rule set
            # exists anywhere in this repository. The distinction matters: a plan made
            # under an unimplemented profile would pass every supervision check by having
            # no checks to pass, and a reader chasing a missing file would not learn that.
            raise ProfileNotImplementedError(
                f"policy profile {policy_profile.value} is NOT IMPLEMENTED. Only "
                f"{file_profile.value} has a rule set in this repository "
                f"(config/supervision_rules.yaml). Supervision rules are not portable "
                f"between jurisdictions -- PMS 505 p.41 and CISRM pp.89-90 differ on "
                f"congested-area and marginal-weather handling -- so no plan can be "
                f"produced under this profile. See docs/GAP_ANALYSIS.md."
            )

        rules = tuple(SupervisionRule.model_validate(entry) for entry in raw["rules"])

        mismatched = [r.rule_id for r in rules if r.policy_profile is not policy_profile]
        if mismatched:
            raise ValueError(
                f"rules {mismatched} declare a policy profile other than {policy_profile.value}"
            )

        satisfaction = {
            SupervisionRole(role): frozenset(SupervisionRole(s) for s in satisfies)
            for role, satisfies in raw.get("role_satisfaction", {}).items()
        } or dict(DEFAULT_ROLE_SATISFACTION)

        return cls(rules, satisfaction, policy_profile)

    # ------------------------------------------------------------------ selection

    def applicable_to(self, *, night_ops_authorized: bool) -> tuple[SupervisionRule, ...]:
        """Rules in force for an incident.

        Night aviation operations are a separate branch, not a relaxed version of the day
        chart (CA_CISRM_2026 p.90 footnote), so when the night gate is open no rule that
        excludes night ops is instantiated at all.
        """
        if not night_ops_authorized:
            return self.rules
        return tuple(r for r in self.rules if r.applies_to_night_ops)

    def hard_rules(self, *, night_ops_authorized: bool = False) -> tuple[SupervisionRule, ...]:
        """Rules that become hard constraints in the CP-SAT model."""
        return tuple(
            r for r in self.applicable_to(night_ops_authorized=night_ops_authorized) if r.is_hard
        )

    def penalty_rules(self, *, night_ops_authorized: bool = False) -> tuple[SupervisionRule, ...]:
        """Rules that become objective penalties."""
        return tuple(
            r
            for r in self.applicable_to(night_ops_authorized=night_ops_authorized)
            if r.severity is Severity.RECOMMENDED
        )

    def action_item_rules(
        self, *, night_ops_authorized: bool = False
    ) -> tuple[SupervisionRule, ...]:
        """Rules evaluated after the solve, which never constrain it."""
        return tuple(
            r
            for r in self.applicable_to(night_ops_authorized=night_ops_authorized)
            if r.is_action_item_only
        )

    def by_id(self, rule_id: str) -> SupervisionRule:
        for rule in self.rules:
            if rule.rule_id == rule_id:
                return rule
        raise KeyError(f"unknown rule_id {rule_id!r}")
