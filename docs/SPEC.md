# Tankerline — Specification

Version 0.1 (Phase 0) · 2026-09-23

> **Not for operational use.** Tankerline is a portfolio, training, pre-season planning
> and after-action analysis tool. It does not dispatch aircraft, and it is not connected
> to any live dispatch or resource-status system.

---

## 1. Objective

Given a set of concurrent wildfire incidents and a set of available aerial resources at a
single decision time, produce a **constraint-satisfying aircraft allocation plan** that a
human dispatcher reviews and approves.

The unit of work is an **Initial Aircraft Allocation Snapshot (t=0)** — not a "dispatch
day". Tankerline answers one question: *given what is on the board right now, which
aircraft should go where?* It does not sequence sorties through time, re-plan on events,
or model a shift.

Every run produces **two plans**:

1. A **closest-resource baseline**, reflecting standard initial-attack practice.
2. An **optimized plan**, maximising value-at-risk-weighted deliverable capacity.

…plus a **deviation report** naming every divergence between them and why it occurred.
The deviation report is the product. A tool that emits only its own answer is
unfalsifiable; one that emits the standard-practice answer beside it, with each
divergence explained, is a training and after-action instrument.

---

## 2. Architecture principle (non-negotiable)

**The LLM never makes assignments.**

| Component | Responsibility |
|---|---|
| Deterministic CP-SAT solver | Produces **all** assignments. |
| Independent validator | Machine-checks every hard constraint. Shares no code with the solver. |
| Human dispatcher | Approves every plan. Nothing is actioned without approval. |
| LLM (Phase 1+) | Parses natural-language dispatcher constraints into **validated structured constraints**. |
| LLM (Phase 2+) | Answers SOP questions via **retrieval with citations**. |
| LLM (Phase 3+) | **Explains** solver output in prose. |

The LLM is a translator and a narrator. It is never an allocator. If the LLM is removed
entirely, Tankerline still produces correct plans; it simply becomes harder to talk to.

This boundary is enforced structurally, not by convention: `tankerline.solver` has no
dependency on any LLM provider, and Phase 0 contains no LLM code at all.

---

## 3. Scope

### In scope for v1

- Single-decision-time allocation of aerial resources across concurrent incidents.
- California interagency policy profile (`CALIFORNIA_CISRM_2026`).
- Aerial supervision requirements as **editable data**, evaluated against the plan.
- Reload/refill routing honouring real base-compatibility codes.
- Value-at-risk-weighted objective with an explicit, sourced demand cap.
- Closest-resource baseline and deviation reporting.
- Field-level provenance on every operationally meaningful value.
- Machine-checked evaluation: hard-constraint violations, NL→constraint parsing accuracy,
  retrieval citation accuracy, expert scenario replays.

### Non-goals

- **No autonomous dispatch.** Tankerline produces proposals. A human approves every plan.
  There is no execution path, no ordering integration, no radio or CAD interface.
- **No real-time data feeds in v1.** Scenarios are static inputs. No live aircraft
  positions, no live weather, no live incident feeds.
- **No internal agency data.** Public sources and synthetic data only: CISRM, NWCG
  publications, public FAA datasets, public aircraft specifications, NIFC/WFIGS public
  incident data. No internal CAL FIRE or interagency material of any kind.
- **No operational use.** Not certified, not validated against operations, not connected
  to anything that dispatches aircraft.
- No terrain, airspace, TFR or routing modelling.
- No density-altitude or load-calculation payload derivation.
- No sortie sequencing or full duty accounting (deferred to Phase 5).

---

## 4. Phased roadmap

### Phase 0 — Domain model + solver MVP

Pydantic v2 domain model, all operational limits externalised to
`config/ops_parameters.yaml`, CP-SAT allocation model, closest-resource baseline,
deviation report, seeded synthetic scenario generator, and an **independent**
`validate_plan()`. Tests prove zero hard-constraint violations across 100+ generated
scenarios, and prove that infeasible scenarios return a clear explanation rather than a
degraded plan.

### Phase 1 — NL constraint parser + parsing eval

An LLM behind a provider interface (Anthropic default, swappable) converts dispatcher
prose — "keep the VLAT off the Ridge Fire", "T-101 is no-divert" — into validated
`DispatcherConstraint` objects. Parsing accuracy is measured against a hand-labeled set.
Anything that fails validation is rejected, never guessed at.

### Phase 2 — SOP retrieval + citation eval

Retrieval over public SOP corpora, with answers carrying citations. **Citation accuracy is
measured**, not asserted.

**What was planned:** hybrid BM25 + dense retrieval with reciprocal rank fusion, plus a
reranker.

**What shipped, and why it differs.** BM25, a dense index and RRF were all built and
measured against 21 labelled questions. The hybrid scored *worse* than BM25 alone (MRR
0.575 against 0.773), because RRF weights a weak dense ranking equally with a strong
lexical one. The default is therefore BM25, and a test asserts the default is whichever
retriever measures best. See D-032.

The reranker was **not built**. With no embedding or cross-encoder model available, a
lexical reranker over BM25 output would mostly re-sort by the signal that already produced
the ranking — motion without information. It belongs with the real dense index, behind the
same `Embedder` swap point.

This divergence is recorded rather than quietly absorbed: the plan said hybrid, the
measurement said otherwise, and the measurement won.

### Phase 3 — FastAPI service + map UI + Docker + deploy

HTTP API over the solver, a map view of incidents/bases/assignments, containerisation,
and a live demo deployment.

### Phase 4 — Expert replay evals + honest README

Expert-authored scenario replays scored against SME judgment. README reports real
numbers: cost per run, p50/p95 latency, every eval result, and documented failure modes.

*Status: the harness, the latency and cost measurements, and the failure-mode
documentation are done. The expert judgments are not: every case in the shipped set was
written by this codebase's author, so expert agreement remains unmeasured and the report
says so rather than reporting the engineer's bucket. See D-038 and D-039.*

### Phase 5 — Deferred

Rolling-horizon event-driven re-planning, sortie sequencing, full duty accounting,
density-altitude payload, fuel/maintenance siting, multi-jurisdiction rule engine,
scoopers/foam/gel modelling.

---

## 5. Evaluation is a feature

Evaluation is built alongside the system, not bolted on:

| Measure | Target | Phase |
|---|---|---|
| Hard-constraint violations, independently checked | **0** | 0 |
| Solver/validator capacity agreement (property test) | total | 0 |
| Infeasible scenarios returning a named explanation | 100% | 0 |
| NL→constraint parsing accuracy vs. hand-labeled set | measured | 1 |
| NL parsing: hallucinated references / assignment leaks | **0** | 1 |
| Supervision rules verified against the primary source PDF | **all anchors** | 2 |
| Retrieval citation accuracy (page) | measured | 2 |
| Retrieval citation *support* (passage contains the claim) | measured | 2 |
| Expert scenario replay scores | measured | 4 |

---

## 6. Source and provenance policy

1. Every operationally meaningful value identifies its source or is explicitly flagged as
   an assumption.
2. Sources carry a `verification_status`. **An `UNVERIFIED` source is never presented as
   authoritative** — its values may be used, but output flags them.
3. No operational figure is stated as fact in code or documentation. All live in
   `config/ops_parameters.yaml`, each marked `# TODO(SME): verify`.
4. A home-base record is never proof of current availability there.
5. A model assumption is never silently substituted for missing operational data.

Source verification status is recorded in `data/sources/catalog.yaml`. CISRM 2026 and
NWCG PMS 505 were verified against document text by the project's SME on 2026-09-23. The
author of this codebase has **not** independently read those documents; provenance records
state this.

---

## 7. Known limitations at Phase 0

See `README.md` § Limitations. They are stated there rather than here because a reader
who only ever opens the README must still encounter them.
