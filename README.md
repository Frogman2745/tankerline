# Tankerline

**An initial-attack aerial resource allocation copilot.**

Given concurrent wildfire incidents and available aircraft at a single decision time,
Tankerline produces a constraint-satisfying allocation plan for a human dispatcher to
approve — alongside the plan standard practice would have produced, and a report of every
place the two differ and why.

> ### Not for operational use
>
> Tankerline is a portfolio, training, pre-season planning and after-action analysis tool.
> It does not dispatch aircraft. It is not certified, not validated against operations, and
> not connected to any live dispatch, resource-status or ordering system. Every operational
> figure in it is a placeholder awaiting expert verification — see
> [Limitations](#limitations).

---

## The architecture principle

**The LLM never makes assignments.**

| Component | Responsibility |
|---|---|
| Deterministic CP-SAT solver | Produces **all** assignments |
| Independent validator | Machine-checks every hard constraint, sharing no code with the solver |
| Human dispatcher | Approves every plan |
| LLM *(Phase 1+)* | Parses dispatcher prose into **validated structured constraints** |
| LLM *(Phase 2+)* | Answers SOP questions via **retrieval with citations** |
| LLM *(Phase 3+)* | **Explains** solver output |

The LLM is a translator and a narrator, never an allocator. Phase 0 contains no LLM code at
all: remove the language model entirely and Tankerline still produces correct plans; it
just becomes harder to talk to.

---

## Status: Phases 0 and 1 complete

| Measure | Result |
|---|---|
| Hard-constraint violations across 120 seeded scenarios, **independently checked** | **0** |
| …checked on the optimized plan | 0 |
| …checked on the closest-resource baseline | 0 |
| Solver/validator capacity agreement across 40 scenarios | exact |
| Infeasible scenarios returning named contradicting constraints | 100% |
| Supervision rules exercised by the corpus | **10 of 10** |
| Baseline/solver disagreements on feasibility | 0 |
| Test suite | 302 tests, 5.8 s |
| Operational parameters awaiting SME verification | **59 of 74** |
| NL parsing: hallucinated references / assignment leaks / over-extractions | **0 / 0 / 0** |
| NL parsing: exact match *(offline provider only -- see below)* | 47/48 |

**The parsing accuracy figure above was produced by a deterministic keyword stub, not by a
language model.** No Anthropic API key was available, so no model has been run against the
labeled set. That number measures the harness; it is not a claim about how well Tankerline
understands dispatcher language. The safety figures (zero hallucinated references, zero
assignment leaks, zero over-extraction) come from the grounding layer rather than the
model, and hold regardless of provider.

Latency and cost arrive in Phase 4, when there is something to measure.

---

## What Phase 0 does

1. **Domain model** — incidents, aircraft, sites, supervision resources, dispatcher
   constraints, plans and audit records, in Pydantic v2 with field-level provenance.
2. **Every operational limit externalised** to `config/ops_parameters.yaml`, each marked
   either `todo_sme: true` or carrying a source citation.
3. **Aerial supervision as editable data** — all eleven rows of the CISRM supervision chart
   in `config/supervision_rules.yaml`, each citing its own page.
4. **CP-SAT allocation model** — boolean assignment over (aircraft, incident) and
   (supervisor, incident) pairs, with capacity derived beforehand.
5. **Closest-resource baseline** — a separate greedy implementation, so validating it is a
   second genuine exercise of the checker.
6. **Deviation report** — every divergence between the two plans, with a reason.
7. **Independent `validate_plan()`** — re-derives capacity, routing and supervision from
   scratch. Its independence is enforced by a test that walks the import graph.
8. **Seeded synthetic generator** — reproducible and explicitly flagged; optionally
   runs on the **real CISRM base network** positioned by FAA coordinates.

### Phase 1

9. **Swappable LLM provider interface** whose entire vocabulary is *constraint
   proposals*. No shape in it can express an assignment.
10. **Grounded constraint parsing** — every reference must resolve to something real;
    ambiguous and invented references are rejected with a reason, never guessed.
11. **Parsing eval** — 48 labeled examples with precision/recall plus hard safety gates.

---

## Quick start

```bash
uv venv --python 3.12 .venv
uv pip install -e ".[dev]"
```

`uv.toml` sets `system-certs = true`, so uv reads TLS roots from the operating system
store. That is required behind a TLS-inspecting proxy, where uv otherwise cannot download
the 3.12 interpreter at all, and harmless everywhere else.

Base coordinates are already ingested. To refresh them from a newer NASR cycle:

```bash
python scripts/ingest_faa_apt.py path/to/APT_CSV.zip
```

```bash
python -m pytest
```

```bash
python scripts/todo_sme.py
```

```bash
python scripts/eval_nl_parser.py
```

```python
from tankerline.generator.synthetic import generate_scenario
from tankerline.run import run_allocation

result = run_allocation(generate_scenario(seed=42))

print(result.optimized_plan.solver_status)
print(len(result.optimized_plan.assignments), "assignments")
print(result.optimized_validation.is_clean, "— zero hard-constraint violations")

for deviation in result.deviations:
    print(deviation.incident_id, deviation.reason.value, deviation.explanation)
```

Parse a dispatcher's instruction into constraints the solver must honour:

```python
from tankerline.nl.parser import ConstraintParser, apply_to_scenario
from tankerline.nl.providers.pattern_provider import PatternProvider

result = ConstraintParser(PatternProvider()).parse(
    "Put TANKER 910 on Hobo, and keep SEAT 820 off Ridge.", scenario
)

for constraint in result.constraints:
    print(constraint.describe())
for rejection in result.rejections:
    print("REJECTED:", rejection)

constrained = apply_to_scenario(scenario, result)   # only valid constraints attach
```

Run against the real California base network — incidents and aircraft stay synthetic,
airtanker and reload bases come from CISRM p.107 with FAA coordinates:

```python
run_allocation(generate_scenario(seed=42, use_real_bases=True))
```

---

## Data sources

Public sources and synthetic data only. No internal agency material of any kind.

| Source | Status |
|---|---|
| `CA_CISRM_2026` — 2026 California Interagency Standards for Resource Mobilization | **Verified** by project SME, 2026-09-23 |
| `NWCG_PMS_505_2025` — NWCG Standards for Aerial Supervision | **Verified** by project SME, 2026-09-23 |
| `FAA_NASR_APT_BASE_2026_09_03` — FAA 28-Day NASR airport data | **Verified** by project SME, 2026-09-23 |
| `NIFC_RED_BOOK_2026` | **UNVERIFIED** — confirm page |
| `NWCG_S270_HELICOPTER_OPERATIONS` | **UNVERIFIED** — confirm page |
| `CALFIRE_S70_SPEC`, `CALFIRE_UH1H_SPEC` | **UNVERIFIED** — confirm page |

An `UNVERIFIED` source may be *used*, but anything that renders its values flags them. The
author of this codebase has not personally read the CISRM or PMS 505 documents; those
entries record who verified them so a transcription is never mistaken for an independent
reading.

Base coordinates come from the FAA NASR `APT_BASE` dataset (effective 2026-09-03) via
`scripts/ingest_faa_apt.py`, joined on `ARPT_ID` — never `ICAO_ID` alone, because Chester
(O05) carries no ICAO identifier in that dataset and an ICAO join would silently drop it.
**All 24 CISRM identifiers resolve.** The 8 MB archive is redistributable only from the
FAA so it is not committed; the resulting `data/sites/faa_coordinates.json` (16 KB) is.

---

## Limitations

Stated at Phase 0 rather than deferred to a release that might never arrive.

### The numbers are not real yet

**59 of 74 operational parameters are placeholders.** Speeds, turnaround times, mobilization
times, response radii, wind limits and every value-at-risk weight are invented figures that
exist so the model runs. They are wrong until the subject-matter expert replaces them. Run
`python scripts/todo_sme.py` for the current inventory.

The value-at-risk weights matter most: they encode what the tool considers worth
protecting, and nothing in this repository qualifies its author to set them.

### What the model does not represent

- **No terrain, airspace, TFRs or routing.** Distance is great-circle, optionally scaled by
  a configured route factor that currently defaults to 1.0.
- **No sortie sequencing.** The plan says an aircraft works an incident; it cannot say
  "this tanker works fire A then fire B". *(Phase 5)*
- **No full duty accounting.** One check is enforced: the first sortie must fit inside
  remaining duty. *(Phase 5)*
- **No weather evolution.** Conditions are static across the evaluation window.
- **No density-altitude or load-calculation payload derivation.**
- **No scoopers, foam or gel.** Present as enum values only, deliberately unmodelled.
- **No fuel or maintenance siting.** Site types exist; no constraints use them.
- **Only the California profile.** `FEDERAL_PMS_505_2025` is declared and deliberately
  refuses to load — its congested-area handling differs materially, and approximating one
  jurisdiction with another would produce plausible, wrong, confident output.

### Where judgement was exercised rather than sourced

Each of these is a reading that could reasonably have gone the other way. They are recorded
here and in `docs/DECISIONS.md` rather than buried:

- **Unknown IA rating does not trigger the not-IA-rated rule.** Treating unknown as unrated
  would demand supervision on the basis of missing data rather than of a stated fact.
  Neither reading is free. `TODO(SME)`.
- **ASM satisfies Lead and ATGS requirements.** From CISRM p.90's statement that an ASM
  performs both duties simultaneously. Expressed as a configurable table. `TODO(SME)`.
- **RELOADING, REFUELING and CREW_CHANGE roll up to COMMITTED** rather than UNAVAILABLE.
  `TODO(SME)`.
- **Supervision resource speeds** are mapped from role to an aircraft category's cruise
  profile. `TODO(SME)`.
- **"Closest resource" is implemented as earliest feasible arrival**, with distance retained
  and divergences reported. See D-009.

### What the zero-violations result does and does not mean

It means: across 120 seeded synthetic scenarios, an independently-written checker found no
assignment that broke a hard constraint *as this repository models those constraints*.

It does not mean the plans are operationally sound. The constraints are modelled from a
spec, with placeholder limits, against fabricated scenarios. `test_validator_catches_violations`
exists so the result is not a claim about a blind checker — it hands the validator
deliberately illegal plans and asserts the specific violation comes back — but no amount of
that substitutes for expert review.

### The parser has not been run against a language model

The provider interface, grounding, validation and eval harness are complete and tested,
but every number in this README came from the offline keyword stub. Until
`python scripts/eval_nl_parser.py --provider anthropic` is run with a real key, the
parsing accuracy of the *system* is unmeasured. The stub is deliberately not tuned to the
labeled set, and it does not attempt anaphora ("do not send TANKER 910 *there*"), so its
one failure is honest rather than papered over.

The labeled set itself is a limitation: **48 examples written by this codebase's author,
not by a dispatcher.** It is a plausible-sounding starting point for what radio traffic
looks like, and it needs SME review before any accuracy figure derived from it means
much.

### Known rough edges

- Deviation reasons are inferred heuristically. `UNEXPLAINED` is a real outcome, and
  preferred to asserting a cause the evidence does not support.
- The SEAT sunset+30 deadline never binds in day operations, because the official cutoff
  is always earlier. It is enforced and independently checked, but the sweep exercises it
  only through night-authorised incidents.
- The 120-scenario sweep runs on synthetic bases. Real-base scenarios are covered by
  `tests/test_sites.py` on three seeds, not across the whole sweep.
- Base `available_materials` is inferred from site type: CISRM p.107 lists which aircraft
  a base admits, never what it stocks. Every real site carries
  `AVAILABLE_MATERIALS_ASSUMED_FROM_SITE_TYPE`.
- Dip sites and helibases are always synthetic. CISRM p.107 covers airtanker and reload
  bases only, and there is no public table to draw real ones from.
- The astronomical light-times fallback is deliberately unimplemented: it raises with an
  explanation instead. An unflagged approximation of a policy value would be worse than a
  refusal.

---

## Layout

```
config/ops_parameters.yaml      every operational limit, each sourced or flagged TODO(SME)
config/supervision_rules.yaml   the CISRM supervision chart, as data
data/sources/catalog.yaml       source records with verification status
data/sites/cisrm_bases.yaml     CISRM p.107/p.108 base tables, transcribed verbatim
docs/SPEC.md                    objective, architecture principle, scope, roadmap
docs/DECISIONS.md               design decisions and their rationale
src/tankerline/domain/          Pydantic domain model
src/tankerline/solver/          CP-SAT model, infeasibility explanation
src/tankerline/baseline/        closest-resource greedy planner
src/tankerline/validation/      the independent checker (imports none of the above)
src/tankerline/generator/       seeded synthetic scenarios
scripts/ingest_faa_apt.py       FAA NASR coordinate ingest
scripts/todo_sme.py             generated TODO(SME) inventory
```

---

## Roadmap

| Phase | Scope |
|---|---|
| **0** ✅ | Domain model, CP-SAT solver, baseline, deviation report, independent validator |
| **1** ✅ | NL → constraint parser behind a provider interface, with parsing accuracy measured |
| 2 | SOP hybrid retrieval (BM25 + dense + RRF + rerank), with citation accuracy measured |
| 3 | FastAPI service, map UI, Docker, deploy |
| 4 | Expert replay evals; README reporting cost, p50/p95 latency and failure modes |
| 5 | Rolling-horizon event-driven re-planning, sortie sequencing, full duty accounting |
