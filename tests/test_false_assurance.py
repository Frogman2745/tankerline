"""A plan may never claim more assurance than was actually checked.

The failure these guard against is not a wrong plan. It is a plan that is *labelled* as
having passed checks that never ran — which is worse, because a wrong plan invites review
and a falsely-reassured one does not.

Two routes existed:

1. Selecting a jurisdictional profile with no rule set behind it. This one turned out to
   be already closed — `RuleSet.load` refused — but the refusal said "rule file declares a
   different profile", which reads like a missing file rather than an unimplemented
   feature. Now it names the real problem, and these tests pin the refusal.
2. `supervision_constraints_enabled=False`, which built no supervision model, so no
   relaxation could fire, so the plan was labelled COMPLIANT with zero supervision, zero
   rule evaluations and zero violations. That one was real and is fixed here.
"""

from __future__ import annotations

import pytest

from tankerline.config.rules import ProfileNotImplementedError, RuleSet
from tankerline.domain.enums import PlanCompliance, PolicyProfile, RequirementStatus
from tankerline.generator.synthetic import generate_scenario
from tankerline.run import run_allocation

# ------------------------------------------------------------------ C3: the profile


def test_the_federal_profile_refuses_to_load() -> None:
    with pytest.raises(ProfileNotImplementedError, match="NOT IMPLEMENTED"):
        RuleSet.load(policy_profile=PolicyProfile.FEDERAL_PMS_505_2025)


def test_the_refusal_says_why_rather_than_blaming_the_file() -> None:
    """The old message sent a reader looking for a rule file that does not exist."""
    with pytest.raises(ProfileNotImplementedError) as caught:
        RuleSet.load(policy_profile=PolicyProfile.FEDERAL_PMS_505_2025)

    message = str(caught.value)
    assert "NOT IMPLEMENTED" in message
    assert "PMS 505" in message, "the message should name the standard that differs"
    assert "GAP_ANALYSIS" in message, "the message should point somewhere useful"


def test_no_federal_plan_can_be_produced_at_all() -> None:
    """The property that matters: not merely that loading fails, but that nothing
    downstream can produce a plan under this profile and call it anything."""
    scenario = generate_scenario(13).model_copy(
        update={"jurisdiction_policy_profile": PolicyProfile.FEDERAL_PMS_505_2025}
    )
    with pytest.raises(ProfileNotImplementedError):
        run_allocation(scenario)


def test_every_declared_profile_either_has_rules_or_refuses() -> None:
    """Guards the general case rather than the one known profile.

    A profile added to the enum without a rule set would otherwise be discovered the first
    time somebody selected it in production.
    """
    for profile in PolicyProfile:
        try:
            ruleset = RuleSet.load(policy_profile=profile)
        except ProfileNotImplementedError:
            continue
        assert ruleset.rules, (
            f"{profile.value} loaded successfully with an EMPTY rule set. A plan under it "
            "would pass every supervision check by having none to pass."
        )


# ------------------------------------------------------------------ unchecked != clean


@pytest.mark.parametrize("seed", [3, 13, 21])
def test_a_plan_with_supervision_disabled_is_not_labelled_compliant(seed: int) -> None:
    """The real false-assurance bug.

    `supervision_constraints_enabled=False` builds no supervision model, so no relaxation
    fires, so the old derivation concluded COMPLIANT — on a plan with zero supervision,
    zero rule evaluations and zero violations.
    """
    scenario = generate_scenario(seed).model_copy(update={"supervision_constraints_enabled": False})
    result = run_allocation(scenario)

    for label, plan in (
        ("optimized", result.optimized_plan),
        ("baseline", result.baseline_plan),
    ):
        assert plan.compliance is PlanCompliance.NONCOMPLIANT_EXPLORATORY, (
            f"seed {seed} {label}: supervision was never checked, but the plan is "
            f"labelled {plan.compliance.value}. Unchecked is not clean."
        )


def test_supervision_disabled_really_does_skip_the_checks() -> None:
    """Confirms the precondition, so the test above is not vacuous.

    If supervision still ran with the flag off, the compliance assertion would pass for
    the wrong reason.
    """
    scenario = generate_scenario(13).model_copy(update={"supervision_constraints_enabled": False})
    plan = run_allocation(scenario).optimized_plan

    assert not plan.rule_evaluations, "supervision rules were evaluated despite the flag"
    assert not plan.supervision_assignments


def test_a_normal_plan_is_still_compliant() -> None:
    """The fix must not label everything noncompliant, which would be useless."""
    result = run_allocation(generate_scenario(13))
    assert result.optimized_plan.compliance is PlanCompliance.COMPLIANT
    assert result.baseline_plan.compliance is PlanCompliance.COMPLIANT


# ------------------------------------------------------------------ C2: the states


def test_the_unsupported_waiver_state_is_gone() -> None:
    """A "waived with mitigation" state that no source supports is a way to make
    non-compliance look approved. Nothing ever produced it."""
    assert not hasattr(RequirementStatus, "WAIVED_WITH_MITIGATION")
    assert "WAIVED_WITH_MITIGATION" not in {s.value for s in RequirementStatus}


def test_the_unknown_state_exists() -> None:
    """DATA_SPEC v0.2 section 5 declares it and the code could not express it."""
    assert RequirementStatus.UNKNOWN.value == "UNKNOWN"


def test_no_code_path_produces_a_waiver_by_another_name() -> None:
    """Removing the enum value is not enough if something reintroduces the idea.

    Comments are stripped before searching. `enums.py` carries a note explaining why the
    state was removed, and that note is worth keeping — a future reader who finds the gap
    where a value used to be deserves to know it was deliberate. Matching on it would
    force the explanation out to make the test pass, which is the wrong trade.
    """
    import tokenize
    from pathlib import Path

    def code_only(path: Path) -> str:
        with path.open("rb") as handle:
            tokens = tokenize.tokenize(handle.readline)
            return " ".join(
                token.string
                for token in tokens
                if token.type not in (tokenize.COMMENT, tokenize.STRING)
            )

    source = Path(__file__).resolve().parents[1] / "src"
    offenders = [
        path.relative_to(source).as_posix()
        for path in source.rglob("*.py")
        if "WAIVED" in code_only(path)
    ]
    assert not offenders, f"a waiver state reappeared in executable code: {offenders}"

    # And the explanation must survive, so the removal stays legible.
    enums = (source / "tankerline" / "domain" / "enums.py").read_text(encoding="utf-8")
    assert "REMOVED: WAIVED_WITH_MITIGATION" in enums, (
        "the note explaining why the waiver state was removed has been deleted"
    )
