"""The expert replay harness, and the one property it exists to protect.

Most of these tests check that a judgment kind scores the way it says it does. The ones
that matter more are the authorship tests: a replay set full of judgments written by the
person who built the solver must never produce a number that reads as expert validation.
That is not a stylistic preference. It is the difference between "a wildfire aviation SME
agrees with 90% of these plans" and "the author agrees with his own code", and a reader
skimming a README cannot tell those apart unless the code refuses to conflate them.
"""

from __future__ import annotations

import pytest

from tankerline.domain.enums import AircraftCategory, SupervisionRole
from tankerline.generator.synthetic import generate_scenario
from tankerline.replay.case import (
    Authorship,
    Condition,
    ConditionKind,
    DraftingMethod,
    Judgment,
    JudgmentKind,
    ReplayCase,
    ReviewStatus,
    ScenarioRef,
    load_cases,
)
from tankerline.replay.report import NOT_MEASURED, format_report
from tankerline.replay.score import Outcome, run_replay, score_judgment
from tankerline.run import run_allocation

SEED = 13


@pytest.fixture(scope="module")
def scenario():
    return generate_scenario(SEED)


@pytest.fixture(scope="module")
def result(scenario):
    return run_allocation(scenario)


#: A stand-in for the recorded SME message that author=SME now requires.
#:
#: Judgment demands that a directly-authored expert rationale be a verbatim span of a real
#: message, so every SME fixture needs one. Supplied here rather than in each test: the rule
#: is about real attribution, and making twenty fixtures restate it would say nothing. The
#: guard itself is covered by its own tests further down, which construct the failure cases
#: explicitly instead of going through this helper.
FIXTURE_SME_MESSAGE = "test fixture -- a recorded message for provenance fixtures"


def judgment(kind: JudgmentKind, author: Authorship = Authorship.ENGINEER, **fields) -> Judgment:
    if author is Authorship.SME and "sme_quote" not in fields:
        fields.setdefault("sme_quote", FIXTURE_SME_MESSAGE)
        fields.setdefault("sme_date", "2026-01-01")
    return Judgment(kind=kind, author=author, rationale="test fixture", **fields)


# ------------------------------------------------------------------ authorship


def test_no_expert_rate_is_reported_when_no_expert_has_judged():
    """The property the whole module exists for."""
    case = ReplayCase(
        id="engineer-only",
        scenario=ScenarioRef(seed=SEED),
        situation="test",
        judgments=(judgment(JudgmentKind.NO_LAWFUL_PLAN),),
    )

    report = run_replay((case,))

    assert report.expert_agreement_rate is None
    assert report.bucket(Authorship.ENGINEER).decided == 1

    text = format_report(report)
    assert "NOT YET MEASURED" in text
    assert NOT_MEASURED in text


def test_the_engineer_bucket_is_never_folded_into_the_expert_bucket():
    """Two authors, one case. The counts must stay apart."""
    case = ReplayCase(
        id="mixed",
        scenario=ScenarioRef(seed=SEED),
        situation="test",
        judgments=(
            judgment(JudgmentKind.NO_LAWFUL_PLAN, author=Authorship.ENGINEER),
            judgment(JudgmentKind.NO_LAWFUL_PLAN, author=Authorship.SME),
        ),
    )

    report = run_replay((case,))

    assert report.bucket(Authorship.ENGINEER).decided == 1
    assert report.bucket(Authorship.SME).decided == 1
    # Both judgments are identical and both are wrong for this scenario, so the expert
    # rate is 0% -- and 0% is a measured number, not the absence of one.
    assert report.expert_agreement_rate == 0.0

    headline = next(
        line for line in format_report(report).splitlines() if line.startswith("HEADLINE")
    )
    # Counts, not a percentage: one scenario cannot carry a rate. See
    # test_a_small_sample_reports_counts_and_no_percentage.
    assert "agrees on 0 of 1 judgments" in headline
    assert "%" not in headline
    assert NOT_MEASURED not in headline


def test_an_empty_bucket_yields_no_rate_rather_than_zero():
    """A rate of 0.0 means the expert disagreed. None means nobody judged."""
    report = run_replay(())
    assert report.expert_agreement_rate is None
    assert report.bucket(Authorship.SME).agreement_rate is None


# ------------------------------------------------------------------ scoring


def test_aircraft_assigned_to_scores_both_ways(scenario, result):
    assigned = result.optimized_plan.assignments[0]

    agreed, _ = score_judgment(
        judgment(
            JudgmentKind.AIRCRAFT_ASSIGNED_TO,
            aircraft_id=assigned.aircraft_id,
            incident_id=assigned.incident_id,
        ),
        scenario,
        result,
    )
    assert agreed is Outcome.AGREED

    disagreed, _ = score_judgment(
        judgment(
            JudgmentKind.AIRCRAFT_NOT_ASSIGNED_TO,
            aircraft_id=assigned.aircraft_id,
            incident_id=assigned.incident_id,
        ),
        scenario,
        result,
    )
    assert disagreed is Outcome.DISAGREED


def test_category_assigned_to_reads_the_scenario_not_the_assignment(scenario, result):
    assigned = result.optimized_plan.assignments[0]
    category = scenario.aircraft_by_id(assigned.aircraft_id).aircraft_category

    outcome, observed = score_judgment(
        judgment(
            JudgmentKind.CATEGORY_ASSIGNED_TO,
            aircraft_category=category,
            incident_id=assigned.incident_id,
        ),
        scenario,
        result,
    )
    assert outcome is Outcome.AGREED
    assert category.value in observed


def test_incident_receives_at_least_counts_aircraft(scenario, result):
    incident_id = result.optimized_plan.assignments[0].incident_id
    count = len(result.optimized_plan.assignments_for(incident_id))

    at_count, _ = score_judgment(
        judgment(
            JudgmentKind.INCIDENT_RECEIVES_AT_LEAST,
            incident_id=incident_id,
            minimum_aircraft=count,
        ),
        scenario,
        result,
    )
    assert at_count is Outcome.AGREED

    over_count, _ = score_judgment(
        judgment(
            JudgmentKind.INCIDENT_RECEIVES_AT_LEAST,
            incident_id=incident_id,
            minimum_aircraft=count + 1,
        ),
        scenario,
        result,
    )
    assert over_count is Outcome.DISAGREED


def test_prioritised_over_compares_delivered_gallons(scenario, result):
    plan = result.optimized_plan
    by_gallons = sorted(
        (i.incident_id for i in scenario.incidents),
        key=plan.total_deliverable_gallons,
    )
    least, most = by_gallons[0], by_gallons[-1]
    if plan.total_deliverable_gallons(least) == plan.total_deliverable_gallons(most):
        pytest.skip("this scenario delivers equally everywhere; nothing to order")

    outcome, _ = score_judgment(
        judgment(
            JudgmentKind.INCIDENT_PRIORITISED_OVER,
            incident_id=most,
            over_incident_id=least,
        ),
        scenario,
        result,
    )
    assert outcome is Outcome.AGREED

    reversed_outcome, _ = score_judgment(
        judgment(
            JudgmentKind.INCIDENT_PRIORITISED_OVER,
            incident_id=least,
            over_incident_id=most,
        ),
        scenario,
        result,
    )
    assert reversed_outcome is Outcome.DISAGREED


def test_supervision_required_reads_the_rule_evaluation(scenario, result):
    fired = [e for e in result.optimized_plan.rule_evaluations if e.status.value != "NOT_TRIGGERED"]
    if not fired:
        pytest.skip("no supervision rule fired in this scenario")

    outcome, observed = score_judgment(
        judgment(
            JudgmentKind.SUPERVISION_REQUIRED,
            rule_id=fired[0].rule_id,
            incident_id=fired[0].incident_id,
        ),
        scenario,
        result,
    )
    assert outcome is Outcome.AGREED
    assert fired[0].status.value in observed


def test_a_rule_that_was_never_evaluated_is_unscoreable_not_a_disagreement(scenario, result):
    """A missing evaluation is a gap in the case, and saying "disagreed" would be a lie."""
    outcome, observed = score_judgment(
        judgment(
            JudgmentKind.SUPERVISION_REQUIRED,
            rule_id="NO_SUCH_RULE",
            incident_id=scenario.incidents[0].incident_id,
        ),
        scenario,
        result,
    )
    assert outcome is Outcome.UNSCOREABLE
    assert "never evaluated" in observed


def test_an_unknown_aircraft_is_unscoreable(scenario, result):
    outcome, observed = score_judgment(
        judgment(
            JudgmentKind.AIRCRAFT_ASSIGNED_TO,
            aircraft_id="NOPE-999",
            incident_id=scenario.incidents[0].incident_id,
        ),
        scenario,
        result,
    )
    assert outcome is Outcome.UNSCOREABLE
    assert "no such aircraft" in observed


def test_unscoreable_judgments_do_not_move_either_rate():
    case = ReplayCase(
        id="broken",
        scenario=ScenarioRef(seed=SEED),
        situation="test",
        judgments=(
            judgment(
                JudgmentKind.AIRCRAFT_ASSIGNED_TO,
                aircraft_id="NOPE-999",
                incident_id="ALSO-NOPE",
            ),
        ),
    )

    report = run_replay((case,))

    assert report.unscoreable == 1
    assert report.bucket(Authorship.ENGINEER).decided == 0
    assert report.bucket(Authorship.ENGINEER).agreement_rate is None


# ------------------------------------------------------------------ case validation


def test_a_judgment_missing_its_operands_is_rejected():
    """A half-specified judgment cannot be scored, so it must not load."""
    with pytest.raises(ValueError, match="requires 'incident_id'"):
        Judgment(
            kind=JudgmentKind.UNMET_DEMAND,
            author=Authorship.SME,
            rationale="no incident named",
            sme_quote="no incident named",
            sme_date="2026-01-01",
        )

    with pytest.raises(ValueError, match="requires 'minimum_aircraft'"):
        Judgment(
            kind=JudgmentKind.INCIDENT_RECEIVES_AT_LEAST,
            author=Authorship.ENGINEER,
            rationale="no minimum named",
            incident_id="SYN-INC-00",
        )


def test_every_judgment_kind_is_covered_by_the_validator():
    """A new kind with no operand rule would silently accept anything."""
    from tankerline.replay.case import Judgment as J

    # The validator's table is built inside the method; exercise every kind through it.
    for kind in JudgmentKind:
        try:
            J(kind=kind, author=Authorship.ENGINEER, rationale="x")
        except ValueError as error:
            assert "requires" in str(error), f"{kind} failed for an unexpected reason"
        except KeyError:  # pragma: no cover - this is the failure we are preventing
            pytest.fail(f"{kind} has no entry in the operand table")


# ------------------------------------------------------------------ the shipped set


def test_the_shipped_replay_set_loads():
    cases = load_cases()
    assert cases, "evals/data/expert_replays.jsonl has no cases"


def test_the_shipped_replay_set_has_no_broken_cases():
    """A case naming something the scenario lacks is a data bug, and would skew nothing
    but would quietly shrink the denominator."""
    report = run_replay(load_cases())
    assert report.unscoreable == 0


def test_the_shipped_report_matches_what_the_shipped_data_supports():
    """Whatever is in the file, the headline must not overclaim.

    This holds either way: while the set is engineer-only the headline says so, and once
    an SME has authored judgments it reports their rate and nothing else.
    """
    report = run_replay(load_cases())
    text = format_report(report)

    sme_judgments = len(report.bucket(Authorship.SME).scored)
    if sme_judgments == 0:
        assert "NOT YET MEASURED" in text
        assert report.expert_agreement_rate is None
    else:
        assert report.expert_agreement_rate is not None
        assert "NOT YET MEASURED" not in text


def test_the_scorer_can_reach_every_outcome():
    """WHAT THIS REPLACED, and why the replacement is stronger rather than weaker.

    This test used to assert that the shipped case set contained at least one disagreement,
    on the grounds that a set where everything agrees cannot distinguish a working harness
    from one that returns AGREED unconditionally. That reasoning was right, and the proxy was
    wrong.

    The disagreements it was relying on came from STALENESS: the engineer cases had been
    transcribed from plans, the model moved, and 5 of 6 broke. Re-deriving every case from
    the rules made them all agree -- which is what a correct model and a correct set look
    like, and is no longer evidence of anything about the scorer.

    So the property is tested directly, and harder: each outcome must be reachable on a
    hand-built plan. If the scorer ever returns AGREED unconditionally, this fails, and it
    fails without depending on the case set being broken.
    """
    from tankerline.domain.enums import RequirementStatus, Severity, SolverStatus
    from tankerline.domain.plan import (
        AllocationResult,
        Assignment,
        AssignmentPlan,
        ValidationReport,
    )
    from tankerline.domain.provenance import Citation
    from tankerline.domain.supervision import RuleEvaluation
    from tankerline.replay.case import (
        Authorship,
        Condition,
        ConditionKind,
        Judgment,
        JudgmentKind,
    )
    from tankerline.replay.score import Outcome, score_judgment

    scenario = generate_scenario(141)
    incident = scenario.incidents[0].incident_id
    aircraft = scenario.aircraft[0].aircraft_id
    citation = Citation(source_id="CA_CISRM_2026", page="89-90")

    def plan_with(*, assigned: bool, rule_status: RequirementStatus) -> AssignmentPlan:
        assignments = ()
        if assigned:
            assignments = (
                Assignment(
                    aircraft_id=aircraft,
                    incident_id=incident,
                    distance_nm=10.0,
                    estimated_departure_at=scenario.decision_time,
                    estimated_arrival_at=scenario.decision_time,
                    sorties_in_window=1,
                    deliverable_gallons=1000.0,
                ),
            )
        return AssignmentPlan(
            plan_label="fixture",
            scenario_id=scenario.scenario_id,
            decision_time=scenario.decision_time,
            solver_status=SolverStatus.OPTIMAL,
            assignments=assignments,
            rule_evaluations=(
                RuleEvaluation(
                    rule_id="CA_VLAT",
                    incident_id=incident,
                    severity=Severity.OVERHEAD_REQUIRED,
                    status=rule_status,
                    citation=citation,
                ),
            ),
        )

    def result_for(plan: AssignmentPlan) -> AllocationResult:
        empty = ValidationReport(plan_label="fixture")
        return AllocationResult(
            scenario_id=scenario.scenario_id,
            decision_time=scenario.decision_time,
            baseline_plan=plan,
            optimized_plan=plan,
            baseline_validation=empty,
            optimized_validation=empty,
        )

    conditional = Judgment(
        kind=JudgmentKind.AIRCRAFT_NOT_ASSIGNED_TO,
        author=Authorship.ENGINEER,
        aircraft_id=aircraft,
        incident_id=incident,
        unless=Condition(kind=ConditionKind.SUPERVISION_SATISFIED, rule_id="CA_VLAT"),
        rationale="RULE: fixture",
    )

    # Not assigned -> the prohibition holds.
    outcome, _ = score_judgment(
        conditional,
        scenario,
        result_for(plan_with(assigned=False, rule_status=RequirementStatus.SATISFIED)),
    )
    assert outcome is Outcome.AGREED

    # Assigned WITH the exception met -> allowed. This is the row the conditional exists for.
    outcome, _ = score_judgment(
        conditional,
        scenario,
        result_for(plan_with(assigned=True, rule_status=RequirementStatus.SATISFIED)),
    )
    assert outcome is Outcome.AGREED

    # Assigned WITHOUT the exception met -> breached. If this ever returns AGREED, the
    # conditional form has become a way of recording a judgment that can never fail.
    outcome, observed = score_judgment(
        conditional,
        scenario,
        result_for(plan_with(assigned=True, rule_status=RequirementStatus.REQUIRED_ON_SCENE)),
    )
    assert outcome is Outcome.DISAGREED, (
        f"an aircraft assigned with its supervision requirement unmet scored {outcome.value} "
        f"({observed}); the exception is being treated as always satisfied"
    )

    # And an unconditional judgment naming something the scenario lacks is UNSCOREABLE.
    outcome, _ = score_judgment(
        Judgment(
            kind=JudgmentKind.AIRCRAFT_ASSIGNED_TO,
            author=Authorship.ENGINEER,
            aircraft_id="SYN-AC-NOPE",
            incident_id=incident,
            rationale="RULE: fixture",
        ),
        scenario,
        result_for(plan_with(assigned=False, rule_status=RequirementStatus.SATISFIED)),
    )
    assert outcome is Outcome.UNSCOREABLE

    # SCOPE_AMBIGUOUS: a well-formed ceiling whose scope has two readings.
    ambiguous, observed = score_judgment(
        judgment(
            JudgmentKind.AT_MOST_N_AIRCRAFT_ON,
            incident_id=incident,
            maximum_aircraft=1,
            aircraft_categories=(
                AircraftCategory.MULTI_ENGINE_AIRTANKER,
                AircraftCategory.VLAT,
            ),
            alternative_aircraft_categories=(AircraftCategory.VLAT,),
        ),
        scenario,
        result_for(plan_with(assigned=True, rule_status=RequirementStatus.SATISFIED)),
    )
    assert ambiguous is Outcome.SCOPE_AMBIGUOUS
    assert "reading A" in observed and "reading B" in observed

    assert {
        Outcome.AGREED,
        Outcome.DISAGREED,
        Outcome.UNSCOREABLE,
        Outcome.SCOPE_AMBIGUOUS,
    } == set(Outcome), "a new Outcome exists that this test does not exercise"


def test_describe_prints_the_situation_and_not_the_plan():
    """Showing an expert the answer before asking for their judgment anchors them."""
    from tankerline.replay.describe import describe

    text = describe(SEED)
    assert "INCIDENTS" in text
    assert "AIRCRAFT" in text
    for forbidden in ("assigned", "solver", "objective", "deviation"):
        assert forbidden not in text.lower(), f"describe leaks the plan: {forbidden!r}"


def test_categories_in_the_shipped_set_are_real():
    """A typo'd category would load as a validation error, but check the set explicitly."""
    for case in load_cases():
        for item in case.judgments:
            if item.aircraft_category is not None:
                assert item.aircraft_category in set(AircraftCategory)


# ------------------------------------------------------------------ the README


def test_the_readme_does_not_outlive_the_data_it_describes():
    """The README says expert agreement is not measured. Keep that true, or change it.

    The failure this prevents is quiet: an SME authors cases, the headline becomes a real
    number, and the README goes on saying "not measured" until somebody notices. It fails
    in the direction that costs least -- a stale claim of *less* validation than exists is
    embarrassing, and a stale claim of more is dishonest -- but a reader cannot tell which
    kind of stale they are looking at, so neither is allowed to persist.
    """
    from pathlib import Path

    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    report = run_replay(load_cases())

    claims_unmeasured = "no SME has authored a case" in readme

    if report.expert_agreement_rate is None:
        assert claims_unmeasured, "no SME has judged anything, but the README no longer says so"
    else:
        assert not claims_unmeasured, (
            "an SME has authored judgments; the README still says none has. Update the "
            "status table and the Measured results section with the real rate."
        )


# ------------------------------------------------------------------ sample size


def test_a_small_sample_reports_counts_and_no_percentage():
    """A rate over a handful of judgments on one scenario overstates what is known.

    The danger is not the arithmetic, it is the company the number keeps: a percentage
    sits in a README beside retrieval and parsing figures drawn from twenty-odd
    independent items, and reads as comparable. Counts do not.
    """
    from tankerline.replay.report import MIN_SCENARIOS_FOR_A_PERCENTAGE

    case = ReplayCase(
        id="one-scenario",
        scenario=ScenarioRef(seed=SEED),
        situation="test",
        judgments=(
            judgment(JudgmentKind.NO_LAWFUL_PLAN, author=Authorship.SME),
            judgment(
                JudgmentKind.INCIDENT_RECEIVES_AT_LEAST,
                author=Authorship.SME,
                incident_id="SYN-INC-00",
                minimum_aircraft=1,
            ),
        ),
    )

    report = run_replay((case,))
    text = format_report(report)

    assert "judgments, 1 scenario" in text
    assert "%" not in text, "a percentage was printed for a one-scenario sample"
    assert str(MIN_SCENARIOS_FOR_A_PERCENTAGE) in text


def test_the_scenario_count_drives_the_threshold_not_the_judgment_count():
    """Ten judgments about one fire is one observation with ten opinions attached."""
    from tankerline.replay.report import _scenarios_for

    case = ReplayCase(
        id="single",
        scenario=ScenarioRef(seed=SEED),
        situation="test",
        judgments=tuple(
            judgment(JudgmentKind.NO_LAWFUL_PLAN, author=Authorship.SME) for _ in range(12)
        ),
    )

    report = run_replay((case,))
    assert _scenarios_for(report.bucket(Authorship.SME)) == 1
    assert "%" not in format_report(report)


def test_describe_gives_the_judge_what_a_decision_actually_needs():
    """The first version printed a status for every aircraft and no position.

    Distance is the governing standard for initial attack (CISRM p.77 dispatches the
    resource with the shortest distance that reaches the incident), so a situation report
    without positions asks an expert to decide the one thing it has withheld. Wind was
    missing too, and the model now enforces it -- a judge who cannot see 38 kt over the
    fire will disagree with a plan for a reason that is not a judgment.
    """
    from tankerline.replay.describe import describe

    text = describe(SEED)
    for needed in (
        "DISTANCE FROM EACH AIRCRAFT",
        "DISTANCE FROM EACH SUPERVISION RESOURCE",
        "wind:",
        "can absorb:",
        "missions requested:",
        "start-up",
    ):
        assert needed in text, f"describe no longer shows {needed!r}"

    # Every aircraft and every supervision resource says where it is.
    scenario = generate_scenario(SEED)
    for identifier in [a.aircraft_id for a in scenario.aircraft] + [
        r.supervision_resource_id for r in scenario.supervision_resources
    ]:
        assert identifier in text
    assert "position not resolvable" not in text, (
        "something in the corpus cannot be placed, which the distance table cannot paper over"
    )


def test_describe_reports_unreported_wind_as_unreported():
    """`None` means NOT REPORTED, not calm, and a judge must not read it as calm.

    A blank wind line would be read as "no wind worth mentioning". The model treats an
    absent figure as one no limit can be applied to, which is a different thing and the
    judge needs to know which one they are looking at.
    """
    from tankerline.replay.describe import describe

    quiet = next(
        seed
        for seed in range(40)
        if any(i.sustained_wind_knots is None for i in generate_scenario(seed).incidents)
    )
    assert "NOT REPORTED" in describe(quiet)


def _situation_seeds():
    """The seeds the script itself writes, so this cannot fall behind when one is added."""
    import sys
    from pathlib import Path as _Path

    sys.path.insert(0, str(_Path(__file__).resolve().parents[1] / "scripts"))
    from write_situations import SEEDS

    return SEEDS


@pytest.mark.parametrize("seed", _situation_seeds())
def test_the_committed_situation_files_match_what_describe_prints(seed):
    """Boards are checked into docs/ for an SME to judge from, one per seed in SEEDS.

    A text file generated once and committed is a claim about current behaviour that
    nothing keeps true. They exist so the judgments can be written away from a terminal,
    which means a drift between file and code would have an expert reasoning about a
    scenario the model no longer produces -- and their judgment would be recorded as a
    disagreement about operations.

    The count is not written down here on purpose. This docstring said "two boards" while
    four were committed, which is the same stale-claim failure the README count test exists
    to catch; the parametrisation reads SEEDS, so it cannot drift again.

    Regenerate with `python scripts/write_situations.py`. Edit the code, not the files.
    """
    from pathlib import Path

    from tankerline.replay.describe import describe

    path = Path(__file__).resolve().parents[1] / "docs" / f"seed{seed}_situation.txt"
    assert path.exists(), f"{path.name} is missing"
    assert path.read_text(encoding="utf-8").strip() == describe(seed).strip(), (
        f"{path.name} no longer matches what describe prints for seed {seed}; regenerate it "
        "rather than editing it by hand"
    )


def test_an_assistant_drafted_judgment_is_not_counted_as_expert_agreement():
    """The headline must exclude judgments an expert approved rather than wrote.

    Expert agreement is the one figure here that nothing else substitutes for, and it is only
    worth something if the judgment was formed independently of the system being judged. An
    assistant drafting a fluent sentence and an expert saying "yes, that's right" is weaker
    evidence than the expert saying it unprompted: the phrasing carries the assistant's model
    of the domain, and approving a sentence is easier than forming a judgment.

    Recorded rather than refused, because rejection of a drafted judgment IS strong evidence.
    But it may never reach the headline, and before this test nothing stopped it -- the
    exclusion held only because `expert_agreement_rate` happens to read one bucket.
    """
    from tankerline.replay.case import (
        DraftingMethod,
        Judgment,
        JudgmentKind,
        ReviewStatus,
    )
    from tankerline.replay.score import Authorship, Outcome, ReplayReport, ScoredJudgment

    def scored(author: Authorship, outcome: Outcome) -> ScoredJudgment:
        assisted = author is Authorship.SME_VIA_ASSISTANT
        return ScoredJudgment(
            case_id="SYN-000118",
            judgment=Judgment(
                kind=JudgmentKind.NO_LAWFUL_PLAN,
                author=author,
                drafting_method=(
                    DraftingMethod.ASSISTANT_DRAFTED
                    if assisted
                    else DraftingMethod.WRITTEN_BY_AUTHOR
                ),
                review_status=(ReviewStatus.SME_APPROVED if assisted else ReviewStatus.UNREVIEWED),
                sme_quote=None if assisted else FIXTURE_SME_MESSAGE,
                sme_date=None if assisted else "2026-01-01",
                rationale="fixture",
            ),
            outcome=outcome,
            observed="fixture",
        )

    report = ReplayReport()
    assert report.expert_agreement_rate is None, "an empty report claims a rate"

    assisted = report.bucket(Authorship.SME_VIA_ASSISTANT)
    assisted.scored.extend(scored(Authorship.SME_VIA_ASSISTANT, Outcome.AGREED) for _ in range(4))
    assert assisted.agreed == 4, "the fixture did not register"
    assert report.expert_agreement_rate is None, (
        "four assistant-drafted judgments produced an expert agreement rate; the headline "
        "cannot be fed by wording the expert only approved"
    )

    real = report.bucket(Authorship.SME)
    real.scored.append(scored(Authorship.SME, Outcome.AGREED))
    real.scored.append(scored(Authorship.SME, Outcome.DISAGREED))
    assert report.expert_agreement_rate == 0.5, (
        "the headline stopped responding to genuine SME judgments, so the exclusion above "
        "proves nothing"
    )


def test_every_authorship_value_says_what_it_means_in_the_report():
    """A bucket with no caveat is a number someone will quote without one."""
    from tankerline.replay.report import MEANING
    from tankerline.replay.score import Authorship

    missing = [a.value for a in Authorship if a not in MEANING]
    assert not missing, f"{missing} would print with no explanation of what they mean"
    for author, meaning in MEANING.items():
        assert len(meaning) > 20, f"{author.value} has no meaning worth printing"


def test_an_assisted_judgment_cannot_be_recorded_as_a_direct_sme_one():
    """The guard the provenance block exists for.

    Without it the fields are decoration: record author=SME with
    drafting_method=ASSISTANT_DRAFTED, the provenance is faithfully stored, and the judgment
    feeds the headline anyway. The headline is the one figure here nothing else substitutes
    for, so the incoherent combination has to be unconstructable rather than discouraged.
    """
    import pytest as _pytest

    from tankerline.replay.case import (
        Authorship,
        DraftingMethod,
        Judgment,
        JudgmentKind,
        ReviewStatus,
    )

    with _pytest.raises(ValueError, match="cannot be author=SME and ASSISTANT_DRAFTED"):
        Judgment(
            kind=JudgmentKind.NO_LAWFUL_PLAN,
            author=Authorship.SME,
            drafting_method=DraftingMethod.ASSISTANT_DRAFTED,
            rationale="smuggled",
            sme_quote="smuggled",
            sme_date="2026-01-01",
        )

    # An assistant draft nobody approved is not an expert judgment at all.
    with _pytest.raises(ValueError, match="approved the draft"):
        Judgment(
            kind=JudgmentKind.NO_LAWFUL_PLAN,
            author=Authorship.SME_VIA_ASSISTANT,
            drafting_method=DraftingMethod.ASSISTANT_DRAFTED,
            review_status=ReviewStatus.UNREVIEWED,
            rationale="unapproved",
        )

    # And SME_VIA_ASSISTANT must say how it was drafted rather than keeping the default.
    with _pytest.raises(ValueError, match="assistant-drafted"):
        Judgment(
            kind=JudgmentKind.NO_LAWFUL_PLAN,
            author=Authorship.SME_VIA_ASSISTANT,
            review_status=ReviewStatus.SME_APPROVED,
            rationale="mislabelled",
        )


def test_the_assisted_bucket_reports_under_its_own_metric_category():
    """Reported only as SME_REVIEWED_ASSISTED_JUDGMENTS, never in a direct-SME headline."""
    from tankerline.replay.case import (
        SME_REVIEWED_ASSISTED_JUDGMENTS,
        Authorship,
        DraftingMethod,
        Judgment,
        JudgmentKind,
        ReviewStatus,
    )

    assisted = Judgment(
        kind=JudgmentKind.NO_LAWFUL_PLAN,
        author=Authorship.SME_VIA_ASSISTANT,
        drafting_method=DraftingMethod.ASSISTANT_DRAFTED,
        review_status=ReviewStatus.SME_APPROVED,
        rationale="approved draft",
    )
    assert assisted.metric_category == SME_REVIEWED_ASSISTED_JUDGMENTS
    assert not assisted.counts_as_direct_unassisted_sme_judgment

    direct = Judgment(
        kind=JudgmentKind.NO_LAWFUL_PLAN,
        author=Authorship.SME,
        rationale="written unprompted",
        sme_quote="written unprompted, in a real message",
        sme_date="2026-01-01",
    )
    assert direct.metric_category == "SME"
    assert direct.counts_as_direct_unassisted_sme_judgment, (
        "a judgment written by the SME unprompted no longer counts as direct, so the "
        "headline can never be fed at all"
    )


def test_the_report_prints_every_authorship_bucket():
    """A bucket the report cannot print is a measurement nobody sees.

    `format_report` iterated a hardcoded `(SME, ENGINEER)`. When SME_VIA_ASSISTANT was added,
    the first assisted case loaded correctly, scored correctly, and then did not appear in the
    report at all -- and the omission looked exactly like "no such judgments exist". The
    earlier test only checked that every value had a MEANING entry, which it did.
    """
    from tankerline.replay.case import (
        Authorship,
        DraftingMethod,
        Judgment,
        JudgmentKind,
        ReviewStatus,
    )
    from tankerline.replay.report import format_report
    from tankerline.replay.score import Outcome, ReplayReport, ScoredJudgment

    report = ReplayReport()
    for author in Authorship:
        assisted = author is Authorship.SME_VIA_ASSISTANT
        report.bucket(author).scored.append(
            ScoredJudgment(
                case_id="SYN-000118",
                judgment=Judgment(
                    kind=JudgmentKind.NO_LAWFUL_PLAN,
                    author=author,
                    drafting_method=(
                        DraftingMethod.ASSISTANT_DRAFTED
                        if assisted
                        else DraftingMethod.WRITTEN_BY_AUTHOR
                    ),
                    review_status=(
                        ReviewStatus.SME_APPROVED if assisted else ReviewStatus.UNREVIEWED
                    ),
                    sme_quote=None if assisted else FIXTURE_SME_MESSAGE,
                    sme_date=None if assisted else "2026-01-01",
                    rationale="fixture",
                ),
                outcome=Outcome.AGREED,
                observed="fixture",
            )
        )

    text = format_report(report)
    for author in Authorship:
        assert author.value in text, (
            f"{author.value} scored judgments but does not appear in the report, so the "
            "measurement is invisible"
        )
    assert "SME_REVIEWED_ASSISTED_JUDGMENTS" in text


def test_the_assisted_bucket_never_becomes_the_headline():
    """Printed prominently, and still not the headline. Both at once."""
    from tankerline.replay.case import (
        Authorship,
        DraftingMethod,
        Judgment,
        JudgmentKind,
        ReviewStatus,
    )
    from tankerline.replay.report import format_report
    from tankerline.replay.score import Outcome, ReplayReport, ScoredJudgment

    report = ReplayReport()
    report.bucket(Authorship.SME_VIA_ASSISTANT).scored.append(
        ScoredJudgment(
            case_id="SYN-000118",
            judgment=Judgment(
                kind=JudgmentKind.NO_LAWFUL_PLAN,
                author=Authorship.SME_VIA_ASSISTANT,
                drafting_method=DraftingMethod.ASSISTANT_DRAFTED,
                review_status=ReviewStatus.SME_APPROVED,
                rationale="fixture",
            ),
            outcome=Outcome.AGREED,
            observed="fixture",
        )
    )
    text = format_report(report)
    assert "NOT YET MEASURED" in text, (
        "an assisted judgment moved the headline off NOT YET MEASURED, which is exactly "
        "what the separate bucket exists to prevent"
    )


def test_a_draft_in_the_expert_voice_is_kept_apart_from_one_they_adopted():
    """PENDING_SME_ADOPTION is weaker than SME_APPROVED, and must not be merged with it.

    An approved draft has at least been read by someone qualified to reject it. A pending one
    has the expert's VOICE and none of their assent -- first person, operational register,
    reading exactly as though they wrote it. That is the combination with the widest gap
    between how it reads and what it is worth, and the one most likely to be mistaken for a
    direct judgment weeks later by someone skimming a file.
    """
    from tankerline.replay.case import (
        PENDING_SME_ADOPTION_JUDGMENTS,
        SME_REVIEWED_ASSISTED_JUDGMENTS,
        Authorship,
        DraftingMethod,
        Judgment,
        JudgmentKind,
        ReviewStatus,
    )

    def judgment(drafting, review):
        return Judgment(
            kind=JudgmentKind.NO_LAWFUL_PLAN,
            author=Authorship.SME_VIA_ASSISTANT,
            drafting_method=drafting,
            review_status=review,
            rationale="fixture",
        )

    pending = judgment(
        DraftingMethod.ASSISTANT_DRAFTED_IN_SME_VOICE, ReviewStatus.PENDING_SME_ADOPTION
    )
    approved = judgment(DraftingMethod.ASSISTANT_DRAFTED, ReviewStatus.SME_APPROVED)

    assert pending.metric_category == PENDING_SME_ADOPTION_JUDGMENTS
    assert approved.metric_category == SME_REVIEWED_ASSISTED_JUDGMENTS
    assert pending.metric_category != approved.metric_category, (
        "a draft nobody has adopted reports in the same bucket as one an expert approved, "
        "which loses the only difference that matters between them"
    )
    assert not pending.counts_as_direct_unassisted_sme_judgment
    assert not approved.counts_as_direct_unassisted_sme_judgment


def test_the_expert_voice_cannot_be_attributed_directly_to_the_expert():
    """The three incoherent pairings, each unconstructable.

    Text written in the expert's voice is designed to read as theirs. If it can also be
    LABELLED as theirs, the label stops carrying information at exactly the moment it matters
    most.
    """
    import pytest as _pytest

    from tankerline.replay.case import (
        Authorship,
        DraftingMethod,
        Judgment,
        JudgmentKind,
        ReviewStatus,
    )

    def attempt(**kwargs):
        return Judgment(kind=JudgmentKind.NO_LAWFUL_PLAN, rationale="fixture", **kwargs)

    with _pytest.raises(ValueError, match="ASSISTANT_DRAFTED_IN_SME_VOICE at once"):
        attempt(
            author=Authorship.SME,
            drafting_method=DraftingMethod.ASSISTANT_DRAFTED_IN_SME_VOICE,
        )

    with _pytest.raises(ValueError, match="both"):
        attempt(author=Authorship.SME, review_status=ReviewStatus.PENDING_SME_ADOPTION)

    # And an assisted judgment must say which of the two it is.
    with _pytest.raises(ValueError, match="pending adoption"):
        attempt(
            author=Authorship.SME_VIA_ASSISTANT,
            drafting_method=DraftingMethod.ASSISTANT_DRAFTED,
            review_status=ReviewStatus.UNREVIEWED,
        )


# ------------------------------------------------- ceilings and supervision assignments
#
# Both kinds were added after scoring ten SME judgments showed the vocabulary could not
# state them. Seed 13 is no use here: it assigns nobody supervision and never mixes
# aircraft categories on one fire, so every test below would pass vacuously. Seeds 109 and
# 141 do both, and each test asserts the shape it depends on before trusting the outcome.


@pytest.fixture(scope="module")
def seed109():
    scenario = generate_scenario(109)
    return scenario, run_allocation(scenario)


@pytest.fixture(scope="module")
def seed141():
    scenario = generate_scenario(141)
    return scenario, run_allocation(scenario)


def test_at_most_n_aircraft_on_scores_both_ways(seed109):
    scenario, result = seed109
    incident_id = "SYN-INC-00"
    count = len(result.optimized_plan.assignments_for(incident_id))
    assert count > 1, "this test is vacuous unless the fire is actually stacked"

    at_ceiling, observed = score_judgment(
        judgment(
            JudgmentKind.AT_MOST_N_AIRCRAFT_ON,
            incident_id=incident_id,
            maximum_aircraft=count,
        ),
        scenario,
        result,
    )
    assert at_ceiling is Outcome.AGREED
    assert str(count) in observed

    over_ceiling, _ = score_judgment(
        judgment(
            JudgmentKind.AT_MOST_N_AIRCRAFT_ON,
            incident_id=incident_id,
            maximum_aircraft=count - 1,
        ),
        scenario,
        result,
    )
    assert over_ceiling is Outcome.DISAGREED


def _a_mixed_fire_with_a_vlat():
    """The first fire in the corpus carrying a VLAT alongside something else.

    SEARCHED RATHER THAN HARD-CODED because the first version of this test pinned seed 109
    INC-00, and the unreported-wind rule later removed the VLAT from that fire -- the test
    then failed on its own vacuity guard rather than on the behaviour it covers. The guard
    did its job; pinning a second incident would only queue up the same failure.
    """
    for seed in range(40):
        scenario = generate_scenario(seed)
        result = run_allocation(scenario)
        for incident in scenario.incidents:
            here = result.optimized_plan.assignments_for(incident.incident_id)
            vlats = [
                a
                for a in here
                if scenario.aircraft_by_id(a.aircraft_id).aircraft_category is AircraftCategory.VLAT
            ]
            if 0 < len(vlats) < len(here):
                return scenario, result, incident.incident_id, len(vlats)
    raise AssertionError("no mixed fire with a VLAT anywhere in 40 seeds")


def test_a_scoped_ceiling_counts_only_the_scoped_categories():
    """The scope must do work, or a ceiling on LARGE aircraft is just a ceiling on aircraft."""
    scenario, result, incident_id, vlats = _a_mixed_fire_with_a_vlat()

    scoped, observed = score_judgment(
        judgment(
            JudgmentKind.AT_MOST_N_AIRCRAFT_ON,
            incident_id=incident_id,
            maximum_aircraft=vlats,
            aircraft_categories=(AircraftCategory.VLAT,),
        ),
        scenario,
        result,
    )
    assert scoped is Outcome.AGREED
    assert "VLAT" in observed

    # Same ceiling, no scope: now every airframe counts and the plan busts it.
    unscoped, _ = score_judgment(
        judgment(
            JudgmentKind.AT_MOST_N_AIRCRAFT_ON,
            incident_id=incident_id,
            maximum_aircraft=vlats,
        ),
        scenario,
        result,
    )
    assert unscoped is Outcome.DISAGREED


def test_a_ceiling_of_zero_says_nothing_goes_there(seed141):
    """Zero is a real ceiling, not a missing operand -- hence ge=0 rather than ge=1."""
    scenario, result = seed141
    plan = result.optimized_plan
    empty = next(
        i.incident_id for i in scenario.incidents if not plan.assignments_for(i.incident_id)
    )
    worked = next(i.incident_id for i in scenario.incidents if plan.assignments_for(i.incident_id))

    left_alone, _ = score_judgment(
        judgment(JudgmentKind.AT_MOST_N_AIRCRAFT_ON, incident_id=empty, maximum_aircraft=0),
        scenario,
        result,
    )
    assert left_alone is Outcome.AGREED

    stacked, _ = score_judgment(
        judgment(JudgmentKind.AT_MOST_N_AIRCRAFT_ON, incident_id=worked, maximum_aircraft=0),
        scenario,
        result,
    )
    assert stacked is Outcome.DISAGREED


def test_supervisor_assigned_to_matches_a_named_resource(seed109):
    scenario, result = seed109
    plan = result.optimized_plan
    incident_id = "SYN-INC-00"
    here = {
        s.supervision_resource_id
        for s in plan.supervision_assignments
        if s.incident_id == incident_id
    }
    elsewhere = {
        s.supervision_resource_id
        for s in plan.supervision_assignments
        if s.incident_id != incident_id
    } - here
    assert here and elsewhere, "needs a supervisor here and a different one elsewhere"

    named, observed = score_judgment(
        judgment(
            JudgmentKind.SUPERVISOR_ASSIGNED_TO,
            incident_id=incident_id,
            supervision_resource_id=sorted(here)[0],
        ),
        scenario,
        result,
    )
    assert named is Outcome.AGREED
    assert sorted(here)[0] in observed

    wrong_one, _ = score_judgment(
        judgment(
            JudgmentKind.SUPERVISOR_ASSIGNED_TO,
            incident_id=incident_id,
            supervision_resource_id=sorted(elsewhere)[0],
        ),
        scenario,
        result,
    )
    assert wrong_one is Outcome.DISAGREED


def test_supervisor_assigned_to_matches_any_resource_of_a_role(seed141):
    """Seed 141's INC-04 asks for an ATGS by name and the solver sends an ASM.

    The role form is what makes that visible: the bare form agrees because somebody is
    there, and only the role form disagrees.
    """
    scenario, result = seed141
    plan = result.optimized_plan
    incident_id = "SYN-INC-04"
    roles = {
        scenario.supervision_resource(s.supervision_resource_id).supervision_role
        for s in plan.supervision_assignments
        if s.incident_id == incident_id
    }
    assert roles == {SupervisionRole.ASM}, "the fixture this test reads has changed"

    present, observed = score_judgment(
        judgment(
            JudgmentKind.SUPERVISOR_ASSIGNED_TO,
            incident_id=incident_id,
            supervision_role=SupervisionRole.ASM,
        ),
        scenario,
        result,
    )
    assert present is Outcome.AGREED
    assert "ASM" in observed

    absent, _ = score_judgment(
        judgment(
            JudgmentKind.SUPERVISOR_ASSIGNED_TO,
            incident_id=incident_id,
            supervision_role=SupervisionRole.ATGS,
        ),
        scenario,
        result,
    )
    assert absent is Outcome.DISAGREED


def test_the_bare_supervision_form_separates_covered_from_uncovered(seed141):
    """Not vacuous: on this seed three of six fires have nobody overhead."""
    scenario, result = seed141
    plan = result.optimized_plan
    covered = {s.incident_id for s in plan.supervision_assignments}
    uncovered = {i.incident_id for i in scenario.incidents} - covered
    assert covered and uncovered, "needs one of each for the bare form to mean anything"

    yes, _ = score_judgment(
        judgment(JudgmentKind.SUPERVISOR_ASSIGNED_TO, incident_id=sorted(covered)[0]),
        scenario,
        result,
    )
    assert yes is Outcome.AGREED

    no, observed = score_judgment(
        judgment(JudgmentKind.SUPERVISOR_ASSIGNED_TO, incident_id=sorted(uncovered)[0]),
        scenario,
        result,
    )
    assert no is Outcome.DISAGREED
    assert "nobody" in observed


def test_a_supervision_judgment_cannot_name_both_a_resource_and_a_role():
    with pytest.raises(ValueError, match="not both"):
        Judgment(
            kind=JudgmentKind.SUPERVISOR_ASSIGNED_TO,
            author=Authorship.ENGINEER,
            rationale="x",
            incident_id="SYN-INC-00",
            supervision_resource_id="SYN-SUP-00",
            supervision_role=SupervisionRole.ATGS,
        )


def test_a_ceiling_scope_cannot_ride_on_another_kind():
    """A scope nothing reads would make a judgment look narrower than it is scored."""
    with pytest.raises(ValueError, match="aircraft_categories"):
        Judgment(
            kind=JudgmentKind.INCIDENT_RECEIVES_AT_LEAST,
            author=Authorship.ENGINEER,
            rationale="x",
            incident_id="SYN-INC-00",
            minimum_aircraft=1,
            aircraft_categories=(AircraftCategory.VLAT,),
        )


# ------------------------------------------------- attributing words to the expert
#
# These exist because I credited the expert with a sentence they did not write. They
# relayed a rationale their advisor's AI produced and I recorded it as "in their own
# words" -- in the judgment, in capacity.py and in the README. The structured provenance
# was correct the whole time; the PROSE beside it was not, and a reader believes the prose.


def test_a_rationale_claiming_expert_authorship_needs_a_recorded_message():
    """The exact defect, reconstructed."""
    with pytest.raises(ValueError, match="records no sme_quote"):
        Judgment(
            kind=JudgmentKind.UNMET_DEMAND,
            author=Authorship.SME_VIA_ASSISTANT,
            drafting_method=DraftingMethod.ASSISTANT_DRAFTED_IN_SME_VOICE,
            review_status=ReviewStatus.SME_APPROVED,
            incident_id="SYN-INC-00",
            rationale="Adopted by the SME, in their own words: the wind was never checked.",
        )


def test_a_claimed_quote_must_actually_appear_in_the_rationale():
    """A recorded message that says something else is not evidence for the claim."""
    with pytest.raises(ValueError, match="does not contain the recorded message"):
        Judgment(
            kind=JudgmentKind.UNMET_DEMAND,
            author=Authorship.SME_VIA_ASSISTANT,
            drafting_method=DraftingMethod.ASSISTANT_DRAFTED_IN_SME_VOICE,
            review_status=ReviewStatus.SME_APPROVED,
            incident_id="SYN-INC-00",
            rationale="In their own words: the wind was never checked.",
            sme_quote="I would hold that aircraft until somebody reports the wind.",
            sme_date="2026-09-29",
        )


def test_a_claim_backed_by_the_real_message_is_accepted():
    """The guard must not make honest attribution impossible."""
    quote = "I would hold that aircraft until somebody reports the wind."
    judgment = Judgment(
        kind=JudgmentKind.UNMET_DEMAND,
        author=Authorship.SME_VIA_ASSISTANT,
        drafting_method=DraftingMethod.ASSISTANT_DRAFTED_IN_SME_VOICE,
        review_status=ReviewStatus.SME_APPROVED,
        incident_id="SYN-INC-00",
        rationale=f'In their own words: "{quote}"',
        sme_quote=quote,
        sme_date="2026-09-29",
    )
    assert judgment.sme_quote == quote


def test_a_direct_sme_rationale_must_be_a_span_of_a_recorded_message():
    """author=SME means these ARE their words, so they must appear in a real message."""
    with pytest.raises(ValueError, match="verbatim span"):
        Judgment(
            kind=JudgmentKind.UNMET_DEMAND,
            author=Authorship.SME,
            drafting_method=DraftingMethod.WRITTEN_BY_AUTHOR,
            incident_id="SYN-INC-00",
            rationale="A tidied-up version of roughly what they meant.",
            sme_quote="leave it short, the wind's not reported",
            sme_date="2026-09-29",
        )


def test_a_direct_sme_judgment_with_no_message_at_all_is_refused():
    with pytest.raises(ValueError, match="records no sme_quote"):
        Judgment(
            kind=JudgmentKind.UNMET_DEMAND,
            author=Authorship.SME,
            drafting_method=DraftingMethod.WRITTEN_BY_AUTHOR,
            incident_id="SYN-INC-00",
            rationale="Leave it short.",
        )


def test_a_relay_flag_with_nothing_relayed_is_refused():
    with pytest.raises(ValueError, match="no sme_quote to relay"):
        Judgment(
            kind=JudgmentKind.UNMET_DEMAND,
            author=Authorship.SME_VIA_ASSISTANT,
            drafting_method=DraftingMethod.ASSISTANT_DRAFTED_IN_SME_VOICE,
            review_status=ReviewStatus.SME_APPROVED,
            incident_id="SYN-INC-00",
            rationale="Nothing claimed here.",
            sme_quote_relayed=True,
        )


def test_every_relayed_judgment_is_kept_out_of_the_expert_bucket():
    """A relay is evidence of what the expert ENDORSES, not of how they reason.

    THIS TEST PINNED A COUNT OF 1 and had to be rewritten, which is worth recording. It
    asserted that exactly one judgment in the whole set carried sme_quote_relayed, true when
    the unreported-wind endorsement was the only one. The seed 100 board then arrived with
    ten more, and the test failed for growth rather than for a defect. A count is the wrong
    thing to assert about a set that is meant to grow; the INVARIANT is what matters.
    """
    relayed = [j for case in load_cases() for j in case.judgments if j.sme_quote_relayed]
    assert relayed, "nothing is marked relayed, so this test proves nothing"
    for judgment in relayed:
        assert judgment.author is not Authorship.SME, (
            "a relayed rationale must never be recorded as the expert's own authorship: "
            "that is the combination that would feed the headline with somebody else's words"
        )
        assert (judgment.sme_quote or "").strip(), "relayed with nothing recorded to relay"


def test_the_unreported_wind_endorsement_is_still_recorded_as_relayed():
    """The specific judgment the relay flag was added for."""
    matches = [
        j
        for case in load_cases()
        for j in case.judgments
        if j.sme_quote_relayed and "committing blind" in (j.sme_quote or "")
    ]
    assert len(matches) == 1, "the unreported-wind endorsement is no longer recorded"
    assert matches[0].review_status is ReviewStatus.SME_APPROVED


# ----------------------------------------------------------------- ambiguous scope


def test_an_ambiguous_scope_is_counted_as_neither_agreement_nor_disagreement(seed109):
    scenario, result = seed109
    judgment_ = judgment(
        JudgmentKind.AT_MOST_N_AIRCRAFT_ON,
        incident_id="SYN-INC-00",
        maximum_aircraft=2,
        aircraft_categories=(AircraftCategory.MULTI_ENGINE_AIRTANKER, AircraftCategory.VLAT),
        alternative_aircraft_categories=(AircraftCategory.VLAT,),
    )
    outcome, observed = score_judgment(judgment_, scenario, result)

    assert outcome is Outcome.SCOPE_AMBIGUOUS
    assert "reading A" in observed and "reading B" in observed
    assert "awaiting the expert" in observed


def test_an_ambiguous_judgment_does_not_move_the_agreement_rate():
    """The point of the outcome: it must not be answered by arithmetic."""
    ambiguous = judgment(
        JudgmentKind.AT_MOST_N_AIRCRAFT_ON,
        author=Authorship.ENGINEER,
        incident_id="SYN-INC-00",
        maximum_aircraft=1,
        aircraft_categories=(AircraftCategory.MULTI_ENGINE_AIRTANKER, AircraftCategory.VLAT),
        alternative_aircraft_categories=(AircraftCategory.VLAT,),
    )
    case = ReplayCase(
        id="ambiguous-only",
        scenario=ScenarioRef(seed=109),
        situation="test",
        judgments=(ambiguous,),
    )

    report = run_replay((case,))
    bucket = report.bucket(Authorship.ENGINEER)

    assert bucket.scope_ambiguous == 1
    assert bucket.decided == 0
    assert bucket.agreement_rate is None, "an open question must not become a rate"
    assert report.unscoreable == 0, "ambiguous is not the same as broken"


def test_the_report_shows_the_ambiguity_rather_than_dropping_it():
    """Excluded from the counts, but it must still be on the page."""
    text = format_report(run_replay(load_cases()))
    assert "Unresolved, awaiting the expert" in text
    assert "SCOPE_AMBIGUOUS" in text
    assert "reading A" in text and "reading B" in text


def test_an_ambiguous_judgment_is_not_listed_as_a_disagreement():
    """It used to be, because the filter was everything-not-agreed."""
    report = run_replay(load_cases())
    text = format_report(report)
    header = [line for line in text.splitlines() if line.startswith("Disagreements")]
    assert header, "the disagreement section vanished"
    counted = int(header[0].split("(")[1].split(")")[0])
    disagreed = sum(b.disagreed + b.unscoreable for b in report.buckets.values())
    assert counted == disagreed, (
        f"the disagreement heading counts {counted} but there are {disagreed} "
        "disagreements and broken cases; an ambiguity has leaked into it"
    )


def test_an_alternative_scope_must_differ_from_the_primary():
    with pytest.raises(ValueError, match="identical to the primary"):
        Judgment(
            kind=JudgmentKind.AT_MOST_N_AIRCRAFT_ON,
            author=Authorship.ENGINEER,
            rationale="x",
            incident_id="SYN-INC-00",
            maximum_aircraft=2,
            aircraft_categories=(AircraftCategory.VLAT,),
            alternative_aircraft_categories=(AircraftCategory.VLAT,),
        )


def test_an_alternative_scope_cannot_ride_on_another_kind():
    with pytest.raises(ValueError, match="alternative_aircraft_categories"):
        Judgment(
            kind=JudgmentKind.INCIDENT_RECEIVES_AT_LEAST,
            author=Authorship.ENGINEER,
            rationale="x",
            incident_id="SYN-INC-00",
            minimum_aircraft=1,
            alternative_aircraft_categories=(AircraftCategory.VLAT,),
        )


# ---------------------------------- SUPERVISION_SATISFIED without a named rule
#
# The named form made the ENCODER pick the verdict. An SME wrote that a Level 2 SEAT should
# be "a supervised option, not an independent initial-attack assignment", and that scored
# AGREED under CA_NOT_IA_RATED and DISAGREED under CA_LEVEL_2_SEAT on the same plan, because
# only the first was triggered at the fire the aircraft went to. An expert saying
# "supervised" does not name a rule.

ALL_REQUIREMENTS = Condition(kind=ConditionKind.SUPERVISION_SATISFIED)


def test_the_unnamed_form_describes_itself_as_every_requirement():
    assert "every requirement" in ALL_REQUIREMENTS.describe()


def test_a_blank_rule_id_is_refused_rather_than_read_as_the_broader_form():
    with pytest.raises(ValueError, match="blank"):
        Condition(kind=ConditionKind.SUPERVISION_SATISFIED, rule_id="   ")


def test_every_requirement_satisfied_lets_the_exception_apply(seed109):
    """Assigned, and every triggered requirement at that incident is satisfied."""
    from tankerline.domain.enums import RequirementStatus

    scenario, result = seed109
    plan = result.optimized_plan
    worked = [
        i.incident_id
        for i in scenario.incidents
        if plan.assignments_for(i.incident_id)
        and [
            e
            for e in plan.rule_evaluations
            if e.incident_id == i.incident_id and e.status is RequirementStatus.SATISFIED
        ]
        and not [
            e
            for e in plan.rule_evaluations
            if e.incident_id == i.incident_id
            and e.status not in (RequirementStatus.SATISFIED, RequirementStatus.NOT_TRIGGERED)
        ]
    ]
    assert worked, "no incident has a satisfied-and-nothing-else profile; test is vacuous"
    incident_id = worked[0]
    aircraft_id = plan.assignments_for(incident_id)[0].aircraft_id

    outcome, observed = score_judgment(
        judgment(
            JudgmentKind.AIRCRAFT_NOT_ASSIGNED_TO,
            aircraft_id=aircraft_id,
            incident_id=incident_id,
            unless=ALL_REQUIREMENTS,
        ),
        scenario,
        result,
    )
    assert outcome is Outcome.AGREED
    assert "all satisfied" in observed


def test_nothing_triggered_is_reported_as_nothing_to_satisfy(seed141):
    """A rule that did not trigger imposes no requirement, so it cannot be unsatisfied.

    Reported in words rather than silently, because "the exception applied" and "there was
    no requirement in the first place" are very different things for a reader to see. This
    is the shape of the INC-03 finding: a fire worked in 29 kt with nobody overhead and no
    rule asking for anybody.
    """
    from tankerline.domain.enums import RequirementStatus

    scenario, result = seed141
    plan = result.optimized_plan
    bare = [
        i.incident_id
        for i in scenario.incidents
        if plan.assignments_for(i.incident_id)
        and not [
            e
            for e in plan.rule_evaluations
            if e.incident_id == i.incident_id and e.status is not RequirementStatus.NOT_TRIGGERED
        ]
    ]
    if not bare:
        pytest.skip("no worked incident on this board triggers nothing")
    incident_id = bare[0]
    aircraft_id = plan.assignments_for(incident_id)[0].aircraft_id

    outcome, observed = score_judgment(
        judgment(
            JudgmentKind.AIRCRAFT_NOT_ASSIGNED_TO,
            aircraft_id=aircraft_id,
            incident_id=incident_id,
            unless=ALL_REQUIREMENTS,
        ),
        scenario,
        result,
    )
    assert outcome is Outcome.AGREED
    assert "no supervision requirement triggered" in observed


def _plan_with_evaluations(scenario, evaluations):
    """A one-assignment plan carrying exactly the rule evaluations given.

    Hand-built rather than solved, because the cases below -- a triggered-but-unsatisfied
    requirement, and no evaluation at all -- are states the generated corpus does not
    reliably produce, and a test that skips when it cannot find one covers nothing.
    """
    from tankerline.domain.enums import SolverStatus
    from tankerline.domain.plan import (
        AllocationResult,
        Assignment,
        AssignmentPlan,
        ValidationReport,
    )

    incident_id = scenario.incidents[0].incident_id
    aircraft_id = scenario.aircraft[0].aircraft_id
    plan = AssignmentPlan(
        plan_label="fixture",
        scenario_id=scenario.scenario_id,
        decision_time=scenario.decision_time,
        solver_status=SolverStatus.OPTIMAL,
        assignments=(
            Assignment(
                aircraft_id=aircraft_id,
                incident_id=incident_id,
                distance_nm=10.0,
                estimated_departure_at=scenario.decision_time,
                estimated_arrival_at=scenario.decision_time,
                sorties_in_window=1,
                deliverable_gallons=1000.0,
            ),
        ),
        rule_evaluations=tuple(evaluations),
    )
    empty = ValidationReport(plan_label="fixture")
    result = AllocationResult(
        scenario_id=scenario.scenario_id,
        decision_time=scenario.decision_time,
        baseline_plan=plan,
        optimized_plan=plan,
        baseline_validation=empty,
        optimized_validation=empty,
    )
    return aircraft_id, incident_id, result


def test_an_unsatisfied_requirement_names_which_one():
    """The disagreement has to say which requirement failed, or it is not actionable."""
    from tankerline.domain.enums import RequirementStatus, Severity
    from tankerline.domain.provenance import Citation
    from tankerline.domain.supervision import RuleEvaluation

    scenario = generate_scenario(141)
    incident_id = scenario.incidents[0].incident_id
    citation = Citation(source_id="CA_CISRM_2026", page="89-90")
    aircraft_id, incident_id, result = _plan_with_evaluations(
        scenario,
        [
            RuleEvaluation(
                rule_id="CA_GENERAL_THREE_PLUS",
                incident_id=incident_id,
                severity=Severity.OVERHEAD_REQUIRED,
                status=RequirementStatus.SATISFIED,
                citation=citation,
            ),
            RuleEvaluation(
                rule_id="CA_MAFFS",
                incident_id=incident_id,
                severity=Severity.OVERHEAD_REQUIRED,
                status=RequirementStatus.REQUIRED_ON_SCENE,
                citation=citation,
            ),
        ],
    )

    outcome, observed = score_judgment(
        judgment(
            JudgmentKind.AIRCRAFT_NOT_ASSIGNED_TO,
            aircraft_id=aircraft_id,
            incident_id=incident_id,
            unless=ALL_REQUIREMENTS,
        ),
        scenario,
        result,
    )
    assert outcome is Outcome.DISAGREED
    assert "CA_MAFFS" in observed, f"the failing rule is not named: {observed!r}"
    assert "CA_GENERAL_THREE_PLUS" not in observed, "a satisfied rule is reported as failing"


def test_no_evaluation_at_all_is_unscoreable_not_an_agreement():
    """Supervision never checked is not supervision satisfied.

    The same distinction plan_compliance makes: unchecked is not clean. Returning AGREED here
    would let a scenario with supervision switched off satisfy every conditional refusal an
    expert writes.
    """
    scenario = generate_scenario(141)
    aircraft_id, incident_id, result = _plan_with_evaluations(scenario, [])

    outcome, observed = score_judgment(
        judgment(
            JudgmentKind.AIRCRAFT_NOT_ASSIGNED_TO,
            aircraft_id=aircraft_id,
            incident_id=incident_id,
            unless=ALL_REQUIREMENTS,
        ),
        scenario,
        result,
    )
    assert outcome is Outcome.UNSCOREABLE
    assert "no supervision rule was evaluated" in observed


def test_the_level_2_seat_judgment_now_has_one_answer_instead_of_two():
    """The judgment that forced this form onto the vocabulary.

    Under CA_LEVEL_2_SEAT it scored DISAGREED and under CA_NOT_IA_RATED it scored AGREED, on
    the same plan. The encoded form must depend on neither choice.
    """
    shipped = [
        j
        for case in load_cases()
        if case.id == "sme-seed100-unanchored"
        for j in case.judgments
        if j.aircraft_id == "SYN-AC-004"
    ]
    assert len(shipped) == 1, "the Level 2 SEAT judgment is not in the shipped set"
    assert shipped[0].unless is not None
    assert shipped[0].unless.rule_id is None, (
        "the Level 2 SEAT judgment names a rule again, which picks its own verdict"
    )
