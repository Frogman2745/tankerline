"""One allocation run, end to end.

    scenario -> context -> baseline plan
                        -> optimized plan
                        -> independent validation of BOTH
                        -> deviation report
                        -> audit record

Both plans go through the same validator. Since the baseline is greedy and the optimized
plan comes from CP-SAT, that is a genuine second exercise of the checker rather than a
rehearsal of one engine's assumptions.
"""

from __future__ import annotations

from pathlib import Path

from tankerline import __version__
from tankerline.baseline.closest_resource import build_baseline_plan
from tankerline.compare import build_deviations
from tankerline.config.parameters import DEFAULT_PARAMETERS_PATH, OpsParameters
from tankerline.config.rules import DEFAULT_RULES_PATH, RuleSet
from tankerline.domain.audit import AuditRecord, digest_of, digest_of_file
from tankerline.domain.plan import AllocationResult
from tankerline.domain.provenance import DEFAULT_CATALOG_PATH, SourceCatalog
from tankerline.domain.scenario import Scenario
from tankerline.solver.context import build_context
from tankerline.solver.model import solve
from tankerline.validation.validate import validate_plan


def run_allocation(
    scenario: Scenario,
    params: OpsParameters | None = None,
    ruleset: RuleSet | None = None,
    catalog: SourceCatalog | None = None,
) -> AllocationResult:
    """Produce both plans, validate them, and report the deviations."""
    params = params or OpsParameters.load()
    ruleset = ruleset or RuleSet.load(policy_profile=scenario.jurisdiction_policy_profile)
    catalog = catalog or SourceCatalog.load()

    ctx = build_context(scenario, params, ruleset)

    baseline = build_baseline_plan(ctx)
    optimized = solve(ctx)

    baseline_report = validate_plan(baseline, scenario, params, ruleset, catalog)
    optimized_report = validate_plan(optimized, scenario, params, ruleset, catalog)

    deviations = build_deviations(ctx, baseline, optimized)

    return AllocationResult(
        scenario_id=scenario.scenario_id,
        decision_time=scenario.decision_time,
        baseline_plan=baseline,
        optimized_plan=optimized,
        baseline_validation=baseline_report,
        optimized_validation=optimized_report,
        deviations=deviations,
    )


def audit_run(
    scenario: Scenario,
    result: AllocationResult,
    params: OpsParameters | None = None,
    catalog: SourceCatalog | None = None,
    *,
    generator_seed: int | None = None,
    parameters_path: Path | None = None,
    rules_path: Path | None = None,
    catalog_path: Path | None = None,
) -> AuditRecord:
    """Wrap a result in a record that pins exactly which inputs produced it."""
    params = params or OpsParameters.load()
    catalog = catalog or SourceCatalog.load()

    cited = set(scenario.all_cited_sources(scenario.default_field_source))
    for aircraft in scenario.aircraft:
        cited |= set(aircraft.all_cited_sources(scenario.default_field_source))
    for site in scenario.sites:
        cited |= set(site.all_cited_sources(scenario.default_field_source))

    return AuditRecord(
        scenario_id=scenario.scenario_id,
        tankerline_version=__version__,
        scenario_digest=digest_of(scenario.model_dump(mode="json")),
        ops_parameters_digest=digest_of_file(parameters_path or DEFAULT_PARAMETERS_PATH),
        supervision_rules_digest=digest_of_file(rules_path or DEFAULT_RULES_PATH),
        source_catalog_digest=digest_of_file(catalog_path or DEFAULT_CATALOG_PATH),
        solver_random_seed=params.solver_random_seed,
        generator_seed=generator_seed,
        result=result,
        unverified_sources_cited=catalog.unverified_among(sorted(cited)),
        assumptions=scenario.assumptions,
    )
