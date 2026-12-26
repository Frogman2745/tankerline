# Tankerline

[![CI](https://github.com/Frogman2745/tankerline/actions/workflows/ci.yml/badge.svg)](https://github.com/Frogman2745/tankerline/actions/workflows/ci.yml) [![Live site check](https://github.com/Frogman2745/tankerline/actions/workflows/live.yml/badge.svg)](https://github.com/Frogman2745/tankerline/actions/workflows/live.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**An initial-attack aerial resource allocation copilot.**

Given concurrent wildfire incidents and available aircraft at a single decision time,
Tankerline produces a constraint-satisfying allocation plan for a human dispatcher to
approve — alongside the plan standard practice would have produced, and a report of every
place the two differ and why.

**Live demo: <https://tankerline.fly.dev>** — the same container CI builds, public and
read-only, with no credential required. Built by **Nick Marnocha**, former CAL FIRE air
base manager — [LinkedIn](https://www.linkedin.com/in/nicholas-m-a36726260/).

[![The Tankerline allocation schematic: fires, aircraft routes, and the solver's plan beside standard practice](src/tankerline/api/static/og.png)](https://tankerline.fly.dev)

> **The demo is kept running** (`min_machines_running = 1` in `fly.toml`, about $7/month)
> so a first visit loads immediately. Set it to 0 to scale to zero instead; the first
> request after an idle period then pays for the machine starting — **5.6 s measured from
> a stopped machine, 0.11 s once warm.**
>
> **It is checked from outside every six hours.** `.github/workflows/live.yml` runs the
> browser suite and `scripts/verify_deployment.py` against the live URL; a failed run
> emails the repository owner. The expert-replay endpoint once returned 500 in production
> for a month with nothing noticing, which is why this exists.

> ### Not for operational use
>
> Tankerline is a portfolio, training, pre-season planning and after-action analysis tool.
> It does not dispatch aircraft. It is not certified, not validated against operations, and
> not connected to any live dispatch, resource-status or ordering system. Every operational
> figure in it is a placeholder awaiting expert verification — see
> [Limitations](#limitations).
>
> **Scope: the California CISRM 2026 profile only.** The federal PMS 505 profile is
> declared in the enum and **deliberately disabled** — selecting it raises
> `ProfileNotImplementedError` rather than producing a plan. A partly-populated federal
> ruleset would pass supervision checks it does not actually contain, which is the same
> false assurance as an empty one. See the proposed rule set in
> [docs/GAP_ANALYSIS.md](docs/GAP_ANALYSIS.md).
>
> Licensed MIT, which includes a disclaimer of warranty. That disclaimer is not a
> formality here: nothing in this repository has been validated for operational use, and
> the licence should not be read as an invitation to try.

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

## Status: Phases 0-4

| Measure | Result |
|---|---|
| Hard-constraint violations across 120 seeded scenarios, **independently checked** | **0** |
| …checked on the optimized plan | 0 |
| …checked on the closest-resource baseline | 0 |
| Solver/validator capacity agreement across 40 scenarios | exact |
| Infeasible scenarios returning named contradicting constraints | 100% |
| Supervision rules exercised by the corpus | **9 of 10** &mdash; the tenth is blocked by a placeholder, see Known rough edges |
| Baseline/solver disagreements on feasibility | 0 |
| Test suite | **572 passed, 0 skipped in CI** — the source PDFs are fetched and checksum-verified on the runner |
| Operational parameters awaiting SME verification | **72 of 104** |
| NL parsing: hallucinated references / assignment leaks / over-extractions | **0 / 0 / 0** |
| NL parsing: exact match *(offline provider only -- see below)* | 50/51 |
| Supervision rules verified against the primary source PDF | **12 of 12 anchors** |
| SOP citation: page accuracy @5 / MRR / support @5 | **100% / 0.873 / 100%** |
| SOP citation: answered from the wrong document | **0%** *(was 23.8%)* |
| Plan latency, p50 / p95 *(4 incidents, 10 aircraft)* | **6.7 ms / 14.5 ms** |
| Model calls per plan | **at most 1**, never during solving |
| Unestablished parameters that change a plan | **48 of 67 swept**; top mover is the *conservative* OV-10 endurance default at 70% &mdash; it outranks both published figures, because everything without a named airframe borrows it |
| **Expert replay: agreement with SME judgment** | **agrees on 1 of 3 judgments, 1 scenario** *(counts, not percentages, below 10 scenarios &mdash; 1 scenario is a start, not a result)* |

**The parsing accuracy figure above was produced by a deterministic keyword stub, not by a
language model.** No Anthropic API key was available, so no model has been run against the
labeled set. That number measures the harness; it is not a claim about how well Tankerline
understands dispatcher language. The safety figures (zero hallucinated references, zero
assignment leaks, zero over-extraction) come from the grounding layer rather than the
model, and hold regardless of provider.

**What the project is waiting on** is in [docs/SME_QUEUE.md](docs/SME_QUEUE.md): two
questions about how a SEAT recovers after its last drop, and the ten placeholder values
that most often change the plan. Both are domain judgments, not engineering work.

**The expert replay eval has a harness and no expert.** Phase 4 specifies scenario
replays scored against SME judgment. The harness is built, tested and running, and as of
2026-09-29 it has **three judgments written by a wildfire aviation SME on one scenario, of
which the plan matches one**. That is a start and not a result, and the report says so
rather than printing a percentage. Most judgments in the file are still the codebase
author's, or an assistant's wording the SME endorsed; the code treats those as first-class
distinctions rather than caveats, scoring them into buckets that are never summed. See
[Measured results](#measured-results).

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
11. **Parsing eval** — 51 labeled examples with precision/recall plus hard safety gates.

### Phase 2

12. **Real SOP corpus** — the actual CISRM and PMS 505 PDFs, chunked with printed-page
    citations recovered from each page's own header.
13. **Every supervision rule verified against the source** — each carries the phrases
    that justify it, checked against the real PDF at the page it cites.
14. **BM25 + dense (LSA) + reciprocal rank fusion**, with a citation eval that measures
    page accuracy and *support* separately.

### Phase 3

15. **HTTP service** — plan, parse and SOP endpoints. No approve endpoint, no mutating
    verb, and the disclaimer travels in every payload.
16. **Map UI** — one page, no framework, no build step, no CDN. Renders with zero
    network egress: the California boundary and the IBM Plex webfonts are committed
    assets in the image, fetched once by `scripts/fetch_basemap.py` and
    `scripts/fetch_fonts.py`, never requested at runtime.
17. **Container** — two-stage, non-root, read-only root filesystem, healthcheck.

### Phase 4

18. **Expert replay eval** — scenarios plus expert judgments, scored. Every judgment
    carries an author, and engineer-authored judgments never count toward the expert
    number.
19. **Benchmark** — p50/p95 latency and the model-call count that bounds cost.
20. **Numbers in this README** — everything below is output from a command in this
    repository, and every command is named.

---

## Quick start

```bash
uv venv --python 3.12 .venv
uv pip install -e ".[dev]"
python scripts/fetch_sources.py           # public SOP PDFs, SHA-256 verified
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

```bash
python scripts/fetch_sources.py && python scripts/eval_sop_retrieval.py --retriever all
```

Run the service and open <http://localhost:8010>:

```bash
uvicorn tankerline.api.app:app --port 8010
```

```bash
docker compose up --build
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

constrained = apply_to_scenario(scenario, result)  # only valid constraints attach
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
| `NWCG_PMS_505_2026` — NWCG Standards for Aerial Supervision, December 2026 | **Verified** against the text by an AI assistant, 2026-12-25; SME spot-check pending |
| `FAA_NASR_APT_BASE_2026_09_03` — FAA 28-Day NASR airport data | **Verified** by project SME, 2026-09-23 |
| `NIFC_RED_BOOK_2026` | **UNVERIFIED** — confirm page |
| `NWCG_S270_HELICOPTER_OPERATIONS` | **UNVERIFIED** — confirm page |
| `CALFIRE_S70_SPEC`, `CALFIRE_UH1H_SPEC` | **UNVERIFIED** — confirm page |

An `UNVERIFIED` source may be *used*, but anything that renders its values flags them. The
author of this codebase has not personally read the CISRM or PMS 505 documents; those
entries record who verified them so a transcription is never mistaken for an independent
reading.

The CISRM and PMS 505 PDFs are fetched by `scripts/fetch_sources.py` and not
committed — public-domain works of government, but 5 MB of source document does not
belong in a repository. Every supervision rule's citation is checked against them.

Base coordinates come from the FAA NASR `APT_BASE` dataset (effective 2026-09-03) via
`scripts/ingest_faa_apt.py`, joined on `ARPT_ID` — never `ICAO_ID` alone, because Chester
(O05) carries no ICAO identifier in that dataset and an ICAO join would silently drop it.
**All 24 CISRM identifiers resolve.** The 8 MB archive is redistributable only from the
FAA so it is not committed; the resulting `data/sites/faa_coordinates.json` (16 KB) is.

---

## Before this is exposed

An allocator behind an open HTTP endpoint is a CPU-bound solver anyone can run as often as
they like. Three guards run before any request reaches a route, in
[`api/limits.py`](src/tankerline/api/limits.py), with no new runtime dependency — the
container contract forbids one, so the counters are standard-library and in-process.

**Read-only endpoints are public, and the budgets carry the posture.** That is a decision,
not a default. The guard first shipped requiring a bearer token or loopback, which made the
page unusable on any public deployment: it calls the API from the visitor's browser, so the
only options were to ship the token in JavaScript — which is not a token — or to accept that
the page was decoration. Every route here is a pure computation over synthetic data that
reaches nothing: no ordering integration, no notification, no persistence, no approval
endpoint. The exposure is CPU, and CPU is what the budgets bound.

**The token path still works and is re-enablable by configuration.** Set
`TANKERLINE_REQUIRE_AUTH=1` with a `TANKERLINE_API_TOKEN` and every `/api/` route except
`/api/health` needs `Authorization: Bearer <token>` again, compared in constant time, with
no code change. Asking for auth without a token **refuses to start** rather than falling
back to public — a service that believes itself closed while being open is worse than either
honest state.

**A write endpoint would keep the token whatever the mode.** `WRITE_PATHS` is empty today,
and that is a claim rather than an oversight: none of the six routes has an effect outside
the process, and `/plan` and `/parse` are POSTs because they carry a body. A test enumerates
the router and fails if a route appears in neither list, so a future write endpoint cannot
inherit public access by being forgotten.

### Two tiers, and the status code says which one you hit

| | Per client | All clients | Env var |
|---|---|---|---|
| Requests per minute | **60** | **600** | `TANKERLINE_RATE_PER_MINUTE`, `TANKERLINE_GLOBAL_RATE_PER_MINUTE` |
| Plan solves per hour | **120** | — | `TANKERLINE_PLANS_PER_HOUR` |
| Plan **seconds** per hour | — | **600** | `TANKERLINE_GLOBAL_SOLVE_SECONDS_PER_HOUR` |
| Request body | **64 KiB** | — | `TANKERLINE_MAX_BODY_BYTES` |
| Time to send it | **5 seconds** | — | `TANKERLINE_MAX_BODY_SECONDS` |
| Dispatcher message | **2,000 characters** | — | — |
| SOP question | **300 characters** | — | — |

A per-client limit bounds one caller and says nothing about a thousand of them, which is the
whole difference between a private service and a public one — hence the global tier. The
global plan budget is denominated in **seconds of work, not solves**, because a solve is not
a fixed unit: a six-fire board costs several times a three-fire one, and counting solves
would advertise a bound the next scenario generator could quietly multiply. It is charged
after each request with the time it actually took, not reserved up front against a guess,
and the clock starts once the whole request body has arrived, so a slow upload costs the
caller their own wait rather than everybody's planning time. The 64 KiB body limit is
counted as the bytes arrive as well as checked against the declared length.

**Hitting a per-client limit returns `429` with `Retry-After`.** You asked for too much;
slow down.

**Hitting a global limit returns `503` with `Retry-After`.** You did nothing wrong and
slowing down will not help — the instance is saturated. Collapsing both into 429 would tell
a well-behaved caller to throttle itself when throttling changes nothing. The global check
runs *first*, so a well-behaved client is not charged its own allowance to discover that
somebody else filled the service. The global minute is *charged* last, and only for a request
that is let through, so a caller refused for its own rate cannot spend everybody else's.

**Running out of planning time does not take the page down.** The solve budget gates
`/api/plan` only; `/api/meta`, `/api/scenario`, the SOP lookup and every static asset keep
serving.

### The maximum that can be consumed

Measured over the 120-scenario corpus on this machine, p50 solve **13.5 ms**, worst
**31.4 ms**:

```
ONE CLIENT, per hour        ALL CLIENTS TOGETHER, per hour
  3,600 requests              36,000 requests
    120 plan solves              600 s of planning  <- the hard ceiling
    3.8 s of planning          ~19,000 solves at the worst observed solve
    225 MiB ingress              2.2 GiB ingress
```

600 seconds of planning per hour is **17% of one core-hour**. The request rate alone would
permit roughly 1,130 seconds if every request were a plan, so the seconds budget is the
binding constraint rather than decoration.

Windows are **rolling, not fixed buckets** — a fixed bucket lets a client spend a full
allowance either side of the boundary, which is twice the advertised rate at that moment.
`X-Forwarded-For` is deliberately not trusted for client identity; honouring a
caller-supplied header would make the limit optional.

**Behind a proxy, "per client" needs the proxy's word for who the client is.** On Fly.io
every request reaches the process from Fly's proxy, and the live deployment shipped keyed on
that peer address: measured from its own access log, 98 of 100 requests arrived as
`172.16.17.186`. The per-client limits were one budget shared by the entire public — twenty
visitors in a minute locked everyone out, and the scheduled live check, which drives the
limit to 429 on purpose, refused every visitor for a minute four times a day. The fix is
`TANKERLINE_CLIENT_IP_HEADER=fly-client-ip`, set **only** in `fly.toml`: Fly's proxy sets
that header itself and the machine is reachable only through it. It is off by default, so
everywhere else the header is as forgeable as any other and buys nothing. A malformed value
falls back to the peer address rather than minting an empty budget. An IPv6 visitor is
keyed by their **/64**, not their address: a /64 is what one home or phone is given, so
keying per address let one person rotate through their own network and fill the shared
ceiling. A provider that hands out a /56 or /48 still lets a determined caller rotate
networks and fill the global ceiling, which caps the CPU they can use but locks everyone
else out while it is full (D-044).

**The counters live in one process's memory.** Correct for the single-container deployment
described here and **wrong behind a multi-replica load balancer**, where each replica would
enforce its own share. Anything multi-replica needs a shared store, and this is said here
rather than discovered later.

### Deploying

Deployed on Fly.io at <https://tankerline.fly.dev>, kept running while the demo is being
shown (see the top of this file). [docs/DEPLOY.md](docs/DEPLOY.md) has the configuration,
the platform comparison with idle costs, and the exact commands. `fly.toml` and
`render.yaml` are in the repository; Cloud Run needs no file. All three can scale to zero
when a page nobody is visiting should not cost anything.

There is deliberately **no deploy workflow and no cloud credential in any GitHub secret**: a
repository that can deploy itself is a repository whose compromise reaches production.

### When the SOP corpus is absent

The public source PDFs are fetched by `python scripts/fetch_sources.py` and are **not** in
the repository, so a fresh clone or a container built without them has no corpus. The
service starts anyway — the retriever is built lazily and its absence degrades one endpoint
rather than preventing startup.

`/api/sop/search` answers **503** with the command that fixes it. The page catches that
specific failure and renders it as a missing input rather than an error: the SOP panel
explains that citation lookup is unavailable and that **planning, supervision rules,
deviations, held aircraft and provenance are unaffected**, because those read the ruleset
and parameters rather than the PDFs. Everything else on the page keeps working.

## Measured results

Every number here is printed by a command in this repository. The command is named beside
it so you can disagree with the measurement rather than with me.

### Latency

```bash
python scripts/benchmark.py --runs 50
```

| | p50 | p95 |
|---|---|---|
| `run_allocation` — both plans, both validated | 6.7 ms | 14.5 ms |
| CP-SAT solve alone | 4.6 ms | 10.1 ms |
| Independent validator alone | 0.4 ms | 0.6 ms |
| Constraint parse, offline provider | 0.0 ms | 0.1 ms |
| `POST /api/plan`, whole round trip in process | 9.6 ms | 20.6 ms |

Measured over 50 seeded scenarios: 2–6 incidents, 5–14 aircraft, 6–11 sites, median 4
incidents and 10 aircraft. **Scenario size dominates these numbers, so a latency quoted
without it is quoting nothing.** Wall clock on one laptop; this is a measurement of a
machine, not a service level. p95 is nearest-rank, so the reported tail is an observation
rather than an interpolation between two of them.

Two things worth reading off the table. The validator costs under a tenth of the solve it
checks (0.4 ms against 5.0 ms), which is why checking every plan with a second,
independent implementation is affordable rather than aspirational. And the HTTP round trip adds ~3.5 ms over `run_allocation`,
nearly all of it response serialisation — the provenance, citations and rule evaluations
that travel with every plan are not free, and that is a deliberate trade.

### Cost

| | |
|---|---|
| Model calls per plan, no dispatcher message | **0** |
| Model calls per plan, with a dispatcher message | **1** |
| Model calls during solving | **0**, structurally |
| Cost per plan, default offline provider | **$0** |
| Cost per plan, Anthropic provider | **not measured — no API key was available** |

The architecture bounds this rather than the pricing page. The solver never calls a model,
so a harder allocation problem costs more CPU and not more tokens. The only call is the
single structured-extraction call that turns a dispatcher's message into constraints, and
it happens once, before solving. A plan is at most one model call no matter how bad the
day gets.

The dollar figure for a real model is genuinely unmeasured, and estimating it from a
published rate card would be inventing a number this README is not entitled to.

### Evals

| Eval | Command | Result |
|---|---|---|
| Hard-constraint violations, 120 scenarios | `pytest tests/test_zero_violations.py` | **0** on both plans |
| Solver/validator capacity agreement | `pytest tests/test_capacity_agreement.py` | exact across 40 |
| Supervision rule coverage | `pytest tests/test_rule_coverage.py` | 9 of 10 fire; the tenth's arithmetic is written down |
| Rule anchors vs the primary source PDF | `pytest tests/test_sop_rule_provenance.py` | 12 of 12 |
| NL parsing, exact match | `python scripts/eval_nl_parser.py` | 50/51 *(offline stub)* |
| NL parsing, safety | same | 0 hallucinations, 0 leaks, 0 over-extractions |
| SOP citation, page@5 / MRR / support@5 | `python scripts/eval_sop_retrieval.py --retriever all --precedence both` | 100% / 0.873 / 100% |
| Container contract, no daemon | `python scripts/verify_container_contract.py` | all checks pass |
| Placeholder sensitivity | `python scripts/sensitivity_sweep.py --seeds 50` | [52 of 78 move a plan](docs/SENSITIVITY.md) |
| Secret scan, tree and full history | `python scripts/scan_secrets.py` | 0 findings across 515 blobs |
| Source documents match their checksums | `python scripts/fetch_sources.py --check` | 2 of 2 verified, **and re-verified on every CI run** |
| DATA_SPEC conformance | `python scripts/check_data_spec.py` | [98/98 fields; 1 open conflict](docs/GAP_ANALYSIS.md) |
| Container build and run | [`.github/workflows/ci.yml`](.github/workflows/ci.yml) | **green** &mdash; [run 36219844113](https://github.com/Frogman2745/tankerline/actions/runs/36219844113) |
| **Expert replay** | `python scripts/eval_replay.py` | **1 of 3 SME judgments, 1 scenario** |

### Expert replay

```bash
python scripts/eval_replay.py
```

```
SME         3 judgments    agreement with operational judgment
          agrees on 1 of 3 judgments, 1 scenario

ENGINEER   14 judgments    harness only -- written by the codebase author, who is not an SME
          agrees on 14 of 14 judgments, 3 scenarios

SME_VIA_ASSISTANT  27 judgments    SME_REVIEWED_ASSISTED_JUDGMENTS -- expert APPROVED an
          assistant's wording rather than writing it; weaker evidence than SME and
          deliberately not counted in the headline
          agrees on 19 of 26 judgments, 4 scenarios
          1 excluded as SCOPE AMBIGUOUS (two readings, awaiting the expert)

HEADLINE: expert agrees on 1 of 3 judgments, 1 scenario.
No percentage is shown: 1 scenario is a start, not a result. Counts until there are 10.
```

That output is the deliverable, not a placeholder for one. A replay case is a scenario
plus a set of judgments — *this aircraft should not be going there at this hour; a MAFFS
commitment requires supervision; there is no lawful plan here and the tool should say so*
— rather than an expected assignment set. Asking an expert to write out the plan they
expect asks them to reproduce the solver by hand, and a disagreement would then be
ambiguous between "the solver is wrong" and "the expert broke a tie differently".

**Five of six is not a score.** It is the author agreeing with his own code, and the
sixth is a disagreement left in on purpose: a replay set where everything agrees cannot
distinguish a working harness from one that returns `AGREED` unconditionally.

Counts rather than a percentage, and that is enforced: below ten scenarios the report
prints no percentage at all. A rate over a handful of judgments on a few fires carries
precision the sample cannot support, and — worse — it would sit in this README beside
retrieval and parsing figures drawn from twenty-odd independent items and read as
comparable.

**Every engineer case is derived from a rule and the scenario inputs, never from a plan.** The
previous set asserted things like *"the VLAT ends up on SYN-INC-00"* — claims about what the
optimizer happened to choose. When the decision window, fuel budget and held state landed, the
plans moved and 5 of 6 broke, which looked like a model regression and was really a set of
transcribed outputs. `tests/test_replay_cases_are_rule_derived.py` re-solves every case under
perturbed objective weights and fails if any stops agreeing: a derived case cannot notice, a
transcribed one falls over. It also refuses any engineer case asserting a positive assignment,
because no rule implies one.

That test needed a board with real choice. On the original case seeds the plans are nearly
forced — 2 to 4 assignments — and five different weightings moved nothing at all, so the check
was vacuous until a supervision-scarce six-fire board was added.

**The vocabulary now carries conditionals.** `AIRCRAFT_NOT_ASSIGNED_TO(x, y) UNLESS
SUPERVISION_SATISFIED(rule)` exists because most expert knowledge is refusal-shaped and
conditional — *"never send that unsupervised"* — and an unconditional vocabulary could only
record it by dropping the condition, which would have the expert saying "never use the VLAT"
when they said the opposite. A single `unless A and B` is still not expressible; it takes two
judgments.

**And it now carries ceilings and supervision assignments.** Scoring ten expert judgments
is what found the gap. The vocabulary could say *at least N aircraft* and not *at most N* —
and two of the highest-information judgments were ceilings: *"no more than two large delivery
aircraft over one fire"*, *"I would not put a fourth delivery aircraft into the same traffic
area"*. Expert knowledge about **enough** turns out to be at least as dense as expert
knowledge about **required**, and only one of the two was representable.

`SUPERVISION_REQUIRED` was the other half of the gap: it records that a *rule fired*, and
says nothing about *where a supervisor went*. With three supervisors for six fires, which
fire each one covers is most of the decision.

- `AT_MOST_N_AIRCRAFT_ON(incident, n)` — optionally scoped by aircraft category. The scope
  travels as data on the judgment rather than being resolved against a "large aircraft"
  constant, because which airframes count as large in a traffic area is the expert's call
  and hard-coding a threshold would put my guess inside their judgment.
- `SUPERVISOR_ASSIGNED_TO(incident)` — narrowed to a named resource, or to any resource of a
  role, or left bare. The bare form was briefly forbidden on the grounds that it was vacuous;
  it is not, because the judgment is already scoped to an incident, and forbidding it would
  have forced *"my first qualified supervisor goes to INC-04"* to be rewritten as a role
  constraint the expert never stated.

**Three of the ten still cannot be expressed, and the reason is concentrated.** Two of them
ask for a *useful working window* on scene — check-in, sequencing, target confirmation, the
drop, recovery — and nothing in the vocabulary reaches inside an assignment to ask how long
an aircraft can actually work once it arrives. That is the same gap as the third unfixed
objective defect below: supervision has a 60-minute useful-on-scene floor and delivery has
none. The expert arrived at it independently. The third needs a ceiling on *supervisors* over
an incident, which only exists for aircraft.

To add a case, look at a scenario without looking at the answer first:

```bash
python -m tankerline.replay.describe 13
```

`describe` prints the situation and never the plan. Showing someone the system's answer
before asking what they expect anchors them to it, and an anchored judgment is worth
nothing as an evaluation. Write the case, set `author` to `SME`, then run the eval.

It prints incidents with their requested missions, wind and how much each can absorb;
every aircraft and supervisor with its resolved position, payload, cruise speed and
remaining duty; a distance matrix from each of them to each incident; and the official
light times. An earlier version printed a status per aircraft and no position at all,
which asked a reader to judge initial attack — where distance is the governing standard
— with the distances withheld.

**There is no fire size**, and the size line shows what the model holds instead: how much
the incident can absorb, stated per scenario. `Incident` carries no acreage because
nothing in the model may derive a demand cap from one.

---

## Limitations

Stated at Phase 0 rather than deferred to a release that might never arrive.

### The numbers are not real yet

**72 of 104 operational parameters are placeholders.** Speeds, turnaround times,
mobilization times, response radii, wind limits and every value-at-risk weight are invented
figures that exist so the model runs. They are wrong until the subject-matter expert replaces them. Run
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
- **Only the California profile.** `FEDERAL_PMS_505_2026` is declared and deliberately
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

### The container is built in CI, not on this machine, and nothing is deployed

Docker is unavailable in the environment this was developed in. Rather than install it,
[`.github/workflows/ci.yml`](.github/workflows/ci.yml) builds and runs the image on a
GitHub hosted runner. **That build is green.** Run
[36070700446](https://github.com/Frogman2745/tankerline/actions/runs/36070700446) closed
the four gaps the local script names and cannot check:

| Gap | Evidence from the CI log |
|---|---|
| The base image exists; `pip` resolves `[api]` on `python:3.12-slim` | `naming to docker.io/library/tankerline:ci done` |
| The Dockerfile's own `HEALTHCHECK` works | `health: starting … health: healthy` |
| The non-root user can read what it needs | `running as tankerline (10001)`, then all six config files `readable:` |
| The runtime sandbox holds | `root filesystem is read-only, as intended`, under `--read-only --cap-drop ALL --security-opt no-new-privileges` |

It also serves a plan from the running container — `5 assignments, approval
PENDING_HUMAN_APPROVAL` — which asserts the architecture principle against a container
rather than against the source, and confirms a build without the SOP corpus degrades one
endpoint to `503` rather than the service.

The local check is **not** retired by this, and that is a decision rather than an
oversight:

```bash
python scripts/verify_container_contract.py
```

The `__file__`-relative path bug would have passed a green container build. The image
builds, starts and answers its healthcheck regardless, because that bug only appears when
the package is installed somewhere other than its checkout. The two catch different
things. CI proved the point in the other direction too: `verify_container_contract.py`
shells out to `python -m build`, which was never declared as a dependency and worked
locally only because the venv happened to have it. A clean environment found it in
seconds.

Nothing is deployed and there is no live URL. The repository is private.

### The hybrid retriever is not the default, because it measured worse

Phase 2 was specified as hybrid BM25 + dense + RRF. It is all built and all measured:

*Measured through `SopRetriever`, the object the API actually calls. Figures published
before 2026-09-24 came from the raw index and did not include jurisdiction precedence,
which is applied above the index — so they described a code path the service does not
take.*

| retriever | page@1 | page@5 | MRR | support@1 |
|---|---|---|---|---|
| **BM25** *(default)* | **81.0%** | **100%** | **0.873** | **90.5%** |
| hybrid RRF | 61.9% | 90.5% | 0.726 | 76.2% |
| dense (LSA) | 38.1% | 71.4% | 0.494 | 61.9% |

Without jurisdiction precedence, which is the raw-index path the old figures reported:

| retriever | page@1 | page@5 | MRR | support@1 |
|---|---|---|---|---|
| BM25 | 66.7% | 90.5% | 0.773 | 85.7% |
| hybrid RRF | 52.4% | 71.4% | 0.606 | 71.4% |
| dense (LSA) | 23.8% | 57.1% | 0.365 | 47.6% |

Precedence helps every retriever, which is the better evidence that it is a real effect
and not a fit to BM25's particular failures.

RRF weights both rankings equally, so a weak dense ranking pulls correct passages down the
list. The default follows the measurement, and a test enforces that.

The dense index is **latent semantic analysis, not neural embeddings** — computed locally
with no model and no network, and named so it doesn't imply a capability it lacks. It is a
placeholder exactly as the offline parser is. `Embedder` is the swap point; the default
should be revisited with a real embedding model by *re-running the eval*, not by assuming.

21 labeled questions is too few to tune fusion weights against, so they aren't tuned.

### The parser has not been run against a language model

The provider interface, grounding, validation and eval harness are complete and tested,
but every number in this README came from the offline keyword stub. Until
`python scripts/eval_nl_parser.py --provider anthropic` is run with a real key, the
parsing accuracy of the *system* is unmeasured. The stub is deliberately not tuned to the
labeled set, and it does not attempt anaphora ("do not send TANKER 910 *there*"), so its
one failure is honest rather than papered over.

The labeled set itself is a limitation: **51 examples written by this codebase's author,
not by a dispatcher.** It is a plausible-sounding starting point for what radio traffic
looks like, and it needs SME review before any accuracy figure derived from it means
much.

### Expert agreement is measured on one scenario, which is not validation

Phase 4 asks for replays scored against SME judgment. There are now **three SME-authored
judgments on one scenario, and the plan matches one of them.** Read that as the smallest
possible amount of evidence rather than as a score. Nothing about one board generalises, the
engineer bucket's 14 of 14 means nothing about operational soundness, and the report refuses
to print a percentage until there are ten scenarios.

**The one scenario was judged blind, which is the only reason it counts at all.** Seed 100
was chosen on scenario properties alone — `generate_scenario` and never `run_allocation` —
and the SME wrote their judgment from `docs/seed100_situation.txt` before any plan was run,
described or hinted at. `describe` prints the situation and never the plan for this reason:
an expert shown the answer first is anchored to it, and an anchored judgment measures
nothing.

**Most of the file is still not that.** Of the judgments in
`evals/data/expert_replays.jsonl`, fourteen are the codebase author's and twenty-seven are
assistant wording the SME endorsed or has not yet adopted. Those score into their own
buckets and are never summed with the SME's.

This is enforced rather than disclaimed. `ReplayReport.expert_agreement_rate` returns `None`
rather than a default when no expert has judged anything; `--fail-under` refuses to fall
back to the engineer bucket; a rationale credited to the SME is rejected unless a recorded
message containing it is stored beside it; a relayed quote cannot be recorded as their
authorship; and `test_replay_eval.py` asserts all of it. A contributor cannot make this
README claim expert validation by adding data alone — they would have to delete tests that
say, in their docstrings, why they exist.

### Where the expert goes beyond what the chart requires

Seed 100's INC-03 reports **29 kt sustained** and the plan sends **two multi-engine
airtankers there with no supervisor overhead**. Nothing is violated. `CA_GENERAL_THREE_PLUS`
needs three tactical aircraft and there are two; `CA_WEATHER_COMPLEXITY` did not trigger;
29 kt is under the 35 kt multi-engine limit and only the 25 kt single-engine limit excludes
anything. Every encoded rule is satisfied, and the encoded rules are the CISRM's.

The SME's judgment was different: *"Refuse any fixed-wing drop at INC-03 before a Lead
assessment... The 29-kt sustained wind does not automatically mean a drop is impossible, but
it does mean the drop is not authorized until evaluated."* They wanted a lead-plane go/no-go
on wind direction against the proposed drop path, turbulence, escape options and retardant
drift — none of which is a number in any table here.

**This is not a defect in the ruleset, and it is not a gap the ruleset can close.** The
chart says when supervision is *required*. The expert is describing when it is *warranted*,
which is a judgment the chart does not attempt to make and this model has no representation
for. Encoding a wind threshold for "get a Lead to look at it first" would mean inventing
an operational number, which this project does not do.

What it costs, measured over the 120-scenario corpus:

```
270 fires worked.
 28 of them at 20 kt or more with NO supervisor overhead and NO supervision
    requirement triggered at all.  Worst: 33 kt, two aircraft, nobody overhead.
```

Those 28 are all compliant. A dispatcher who shares the expert's standard would want a look
at every one of them, and the plan gives them no signal to look. The honest position is that
this is the boundary of what a rules engine built from a published chart can express, and
that the expert's standard is the stricter one.

### Defects found and fixed, each with the test that pins it

**Everything in this section is fixed.** It was previously headed "failure modes", which
made fixed history read like a list of open bugs in a fire-safety tool — a fair thing to
have objected to. Open problems are in *What will still go wrong*, below.

Each entry names the guard that fails if the defect comes back. The guards were verified
by reintroducing the defect and watching them fail, not by reading them: restoring the
permissive material fallback fails three tests, and removing the baseline's supervision
pass fails two. A regression test nobody has ever seen fail is a hypothesis.

**A permissive fallback that looked like robustness.** Routing fell back to "whatever this
aircraft can carry" when a refill site did not state its material. It read as defensive
coding. It meant the solver could route a retardant-only incident through a water-only
site. The independent validator caught it — and then caught the same class of bug a second
time in the baseline, which was sending water-only helicopters to retardant-only incidents.
*What it changed:* a fallback that widens what is permitted is a bug, not a default.
*Guarded by:* `test_past_defects.py::test_routing_refuses_rather_than_substituting_a_material`,
`::test_the_validator_catches_a_material_mismatch_in_a_finished_plan`, and a sweep
invariant that checks `mission_capabilities` and `supported_materials` directly rather
than asking the function under test whether it is right.

**A compliance pass that skipped a check.** The baseline's No-Divert pass did not evaluate
supervision, so 17 of 120 scenarios produced plans the validator called non-compliant, and
the two engines disagreed about whether a scenario was feasible at all. *What it changed:*
the supervision requirement is now computed once and shared, and a test asserts the engines
never disagree on feasibility.
*Guarded by:* `test_past_defects.py::test_the_no_divert_pass_supervises_what_it_places` and
`::test_the_baseline_is_never_less_compliant_than_the_optimized_plan` — the second because
a baseline that skips a check flatters every deviation the optimized plan reports.

**Eight solver workers and a tied optimum.** A flaky test surfaced it: seed 13 returned two
different assignment sets with an identical objective value, roughly one run in six. A
fixed random seed does not fix this — with a portfolio of workers, ties are broken by
whichever worker finishes first. *What it changed:* `num_workers: 1`. The plan is now
reproducible, and it also got about three times faster (16.3 ms → 5.1 ms), because the
portfolio was spending its parallelism racing itself.

**One caller could lock everybody out.** The shared per-minute counter was charged before the
per-client check, so a request refused for its own caller's rate still spent a slot that
belonged to everyone. One address sending 600 requests in a minute was refused 540 times and
left every other visitor a `503` until the minute rolled. *What it changed:* the global tier
is still checked first, and is charged only once a request has passed every limit.
*Guarded by:*
`test_api_limits.py::test_one_caller_over_its_own_limit_cannot_lock_everyone_else_out` and
`::test_plans_refused_for_the_hourly_budget_do_not_spend_the_shared_rate`.

**A slow upload spent everyone's planning time.** The plan clock started before the request
body was read, so the time a caller took to upload was charged to the shared hour of
planning. Ten plans each trickled in over a minute used all 600 seconds, and nobody could
plan for the rest of the hour. The same code read the 64 KiB limit only from the declared
`Content-Length`, so a chunked upload, which declares none, was never measured. *What it
changed:* the guard reads the whole body first, counting bytes as they arrive, and starts
the clock after. *Guarded by:*
`test_api_limits.py::test_a_slow_upload_is_not_charged_as_planning_time` and
`::test_a_body_without_a_declared_length_is_still_held_to_the_size_limit`.

**One person could be many visitors over IPv6.** Each IPv6 address had its own budget, so
ten addresses from one subscriber's /64 at 60 a minute each filled the shared 600.
*What it changed:* IPv6 callers are keyed by their /64, and an IPv4 address written in IPv6
form is the IPv4 address. *Guarded by:*
`test_api_limits.py::test_addresses_in_one_ipv6_network_share_one_budget` and
`::test_an_ipv4_address_written_as_ipv6_is_still_the_same_visitor`.

**One message could stop the whole service.** Two of the offline parser's patterns took time in
proportion to the cube of the message length, and the parser runs inside the one event loop
that also serves the page and the health check. A message of "a to" and 1,000 spaces took
0.7 seconds, 2,000 took 5.6, and the 64 KiB body limit allowed one that would have run for
more than a day. No rate limit helps against a single request. *What it changed:* both
patterns now read the message once, and a message is limited to 2,000 characters. The old and
new patterns were compared on every short clause built from their own vocabulary and gave the
same reading each time. *Guarded by:*
`test_pattern_provider_cost.py::test_a_padded_message_is_parsed_quickly`, the two
`..._reads_every_clause_the_same_way` tests and `::test_a_message_over_the_limit_is_refused`.

**A long question held up everyone else.** The SOP search scores each word of a question against
every passage, inside the same event loop, and `/api/sop/search` had no limit on the question.
On the real documents, 16,000 characters took 1.5 seconds. The time grows in step with the
length, so this was a slowdown to repeat rather than a single fatal request. *What it changed:*
a question is limited to 300 characters, over three times the longest one in the evaluation
set, which takes about 34 ms at worst. *Guarded by:*
`test_api.py::test_a_question_over_the_limit_is_refused` and
`::test_every_evaluation_question_fits_the_limit`.

**The API planned any board a stranger sent.** `/api/plan` and `/api/parse` accepted a whole
scenario, and the domain model allows values that are harmless in our own boards and ruinous in
a stranger's. A negative reload time in a 1 KB request made 2.3 million sorties in a scaled-down
test, and the full-size version would have run the machine out of memory. 21,000 empty aircraft
took 1.8 seconds to refuse, with a 21 MB reply. *What it changed:* boards come from a seed only,
which is all the page ever used, and a refusal lists at most five problems and never repeats
what was sent. *Guarded by:* `test_api.py::test_a_supplied_scenario_is_refused`,
`::test_a_flood_of_bad_records_gets_a_short_answer` and
`::test_a_refusal_does_not_repeat_what_was_sent`.

**A caller who stopped sending was waited for.** The guard reads a request's whole body before
doing anything with it, and nothing limited how long that took. A request that declared a body
and never sent it stayed open for as long as the caller liked, and Fly passes on at most 40 at
a time. *What it changed:* a body has five seconds to arrive in full, then the answer is 408
and the connection is closed. *Guarded by:*
`test_api_limits.py::test_a_body_that_trickles_in_is_given_up_on` and
`::test_a_server_hangs_up_on_a_caller_who_stops_sending`.

**Paths that resolved beside the source.** Every resource path was `__file__`-relative,
which works in a checkout and breaks the moment the package is installed — the wheel looked
for `config/ops_parameters.yaml` inside `site-packages`. Found by installing into a clean
environment rather than by running the tests, which all passed. *What it changed:*
`paths.py`, and a container-contract script that installs the wheel before believing it.

**A corpus that could not exercise three rules.** Ten supervision rules, seven of which
ever fired across 120 scenarios. MAFFS, foreign-government and low-light never triggered,
because the generator never produced the conditions — every scenario decided at midday, so
no drop ever fell in the low-light band. The zero-violations result was silent about a
third of the chart while looking complete. *What it changed:* the generator varies
`decision_hour`, and a test asserts all ten rules fire.

**A 144 MB identity matrix.** The LSA embedder's single-document path built a full identity
projection. Harmless in the eval, absurd in a container. *What it changed:* that path now
sets no projection at all.

**A retriever with no idea which document governs.** Two of the three citation failures
were California supervision questions answered from the national standard. The correct
CISRM pages were not missing — they sat at ranks 6 and 7, under PMS 505 wording that
scored higher lexically. A citation to a real page of the wrong document for the
jurisdiction is this retriever's worst failure, because it looks right. *What it changed:*
`config/source_precedence.yaml`, applied as a stable demotion above the index — never a
filter, because a filter can lose the only document that answers. Wrong-document rate
23.8% → 0%, page@5 90.5% → 100%, MRR 0.773 → 0.873, and it improves the dense and hybrid
retrievers too. *Guarded by:* `test_source_precedence.py` (nine tests, most of them
asserting what demotion must *not* do) and
`test_sop_retrieval.py::test_jurisdiction_precedence_earns_its_place`.

Finding that one also exposed a second problem: the citation eval called the raw indexes
directly rather than going through `SopRetriever`, so it was measuring a code path the
service does not take and could not have seen this rule at all. An eval that does not
exercise the shipped path is measuring a different program.

### What will still go wrong

Known, unfixed, and not going to be fixed by more code:

- **Wind is modelled, but only as a single sustained speed over the incident.** There is
  no gust, no direction, no terrain and no altitude effect, and one figure governs the
  whole incident. It is a hard limit per aircraft category and nothing more.
- **A wind value under the limit means "not refused", not "feasible".** The model holds one
  wind field — a single sustained figure — and no data at all for **gusts, forecast trend or
  terrain exposure**. 28 kt sustained gusting 45 is a different mission from steady 28, and
  the model cannot tell them apart; wind building through the afternoon looks identical to
  wind easing. Nothing represents a pilot in command declining a marginal mission either. The
  category limits are also unsourced — no published category-wide sustained-wind limit was
  found in either primary source. A marginal band that flags an assignment for pilot
  confirmation instead of silently approving it is **proposed and not implemented** in
  [docs/GAP_ANALYSIS.md](docs/GAP_ANALYSIS.md); lowering the limit instead would hide the
  problem rather than express it.
- **Lead and ASM endurance are not independently verified.** Quoting the specification
  verbatim, because paraphrasing a caveat is how a caveat dies:

  > Lead and ASM endurance values are not independently verified in Phase 0. They temporarily inherit the conservative OV-10 gross-endurance assumption. An ASM identified as an OV-10 may use the applicable verified OV-10A or OV-10D value. Other Lead/ASM platforms require aircraft-specific endurance data.

  Supervision reach is a **hard** constraint, so an endurance figure that is wrong does not
  degrade a plan — it forbids a legal one or permits an illegal one. `SupervisionReach`
  carries an `endurance_basis` on every decision saying which figure was used and how well
  established it is, and `describe` prints it, so a borrowed number is visible at the point
  it is relied on rather than buried in configuration.
- **The two verified figures are SME-supplied with a spot-check still pending.** OV-10A at
  330 minutes and OV-10D at 240 came from the project's SME citing CAL FIRE's published
  OV-10 page; nobody has yet read the page and recorded who and when. The catalog record is
  therefore `UNVERIFIED`, not `VERIFIED` — a figure is not verified because a knowledgeable
  person quoted it.
- **Only supervision aircraft have a fuel model at all.** Delivery aircraft are bounded by
  the wheels-down cutoff and by crew duty, with no fuel reserve term anywhere. That is a
  modelling decision rather than an oversight, and it is an asymmetry worth knowing.
- **The night fuel reserve is handled for airplanes only, and by an explicit floor.** 14 CFR
  91.151 puts an airplane at 30 minutes by day and 45 at night, and a rotorcraft at 20 with
  no night increase. The reserve was 45 for every airplane role before this change, meeting
  the night figure by *coincidence*; the specification's correct day figure of 30 would have
  silently breached the night floor, so the floor is now explicit and tested. A helicopter
  coordinator is deliberately excluded. Part 91 is a **sanity floor, not the governing
  authority** — CAL FIRE flies public aircraft operations under agency policy, which
  typically exceeds it. See [docs/GAP_ANALYSIS.md](docs/GAP_ANALYSIS.md).
- **Every operational figure is a placeholder.** 72 of 104 parameters are marked
  `TODO(SME)`, and `tests/test_provenance_and_config.py` fails if that count drifts from
  what this README claims. A plan that respects them is arithmetically consistent and
  operationally unfounded.
- **The parser does not do anaphora.** *"Cap Cedar at 2 aircraft; do not send TANKER 910
  there"* loses the second clause — the one failure in 51, and honest rather than papered
  over.
- **The jurisdiction precedence rule is unverified against its own source.** It came from
  an instruction citing *DATA_SPEC v0.2 §9*, a document not in this repository and which I
  have not read. `config/source_precedence.yaml` records `verified_against_document: false`
  and a test keeps it that way until somebody checks. The rule was also written after
  seeing which two questions failed, over 21 questions — selection on the evaluation set,
  not fixed by the result being large. What limits the risk is that it has no tunable
  parameter to fit: one jurisdiction statement, on or off.
- **Every time-of-day limit is enforced against the last drop, not the landing.** The
  model has no concept of an aircraft flying home, so a plan whose final drop lands one
  minute inside the official daylight cutoff passes the check and is then airborne for the
  whole return leg. 826 of 948 late-day assignments finish within an hour of the cutoff,
  and the tightest has 0.1 minutes of slack against a 188 nm leg back. Found during the
  DATA_SPEC gap analysis, reproducible with `python scripts/show_return_leg_gap.py`, and
  **not fixed** — the correction needs two SME answers first. See
  [docs/GAP_ANALYSIS.md](docs/GAP_ANALYSIS.md) item 3.
- **No language model has been run.** Every parsing figure comes from a keyword stub.
- **Nothing is deployed.** The image builds and runs green in CI, but it is not hosted anywhere and there is no live URL.

**Where the project actually is:** [docs/PHASE_STATUS.md](docs/PHASE_STATUS.md) — what is
done and CI-proven, what is open engineering, what is blocked on SME input with each item's
measured influence, and what is needed before a public release or a live deployment.

### Four things the objective does not do, one fixed and three named

Measured over the 120-scenario corpus. The first is fixed; the other three each need an
operational value nobody has supplied, and inventing one would be worse than the gap.

**FIXED — an unreported wind figure was the most permissive input in the model.**
`Incident.sustained_wind_knots` is `None` when nobody reported one, and a limit cannot be
evaluated against a figure nobody gave, so the gate was skipped. That was the whole of it: a
plan for a fire with no observation was indistinguishable from a plan for a fire measured at
5 kt. Fires with unreported wind received aircraft **68%** of the time against **57%** for
fires with a figure — absence of data made a fire *more* likely to be worked.

This took three attempts, and the third one is not mine.

*Blanket refusal* came first, and was reverted. It removed the bias outright, 68% to 0%, and
matched how this codebase treats other missing data — a blank approved-aircraft cell yields
`REFILL_COMPATIBILITY_UNKNOWN` and refuses. **It also grounded the protected tanker on seed
118 that an SME judgment keeps committed to its fire**, because that fire reports no wind. A
model that will not plan for a fire until someone files a weather report is wrong in a way
that gets the tool ignored.

*Flagging without refusing* came second: every worked fire with unreported wind carries an
action item saying no limit was evaluated and *this plan is not evidence the wind is within
limits*. That fixed the silence and left the permissiveness alone, deliberately.

*Committed versus launched* is the current rule, and it came from the expert rather than
from me. I considered the distinction when reverting refusal and rejected it as inventing
policy. They then stated it themselves, in seed 109 judgment 3: **"I would not LAUNCH the
largest retardant package toward it merely because the system cannot prove that the wind
exceeds a limit."** Seed 118's tanker was already overhead; seed 109's package would be
launched into a fire nobody has looked at. So an aircraft already committed to the incident
keeps working it and the plan says the wind was never evaluated; anything else is refused
with `WIND_NOT_REPORTED`.

| | unreported wind worked | reported wind worked | flagged | silent |
|---|---|---|---|---|
| gate skipped | 68% | 57% | 0 | all |
| blanket refusal | 0% | 59% | — | 0 |
| flag only | 68% | 57% | 51 of 51 | 0 |
| **committed vs launched** | **24%** | **59%** | **18 of 18** | **0** |

The bias now runs the safe way round: a fire nobody has reported wind for is worked *less*
often than one with a figure, and the fires still worked are exactly those that already have
an aircraft on them — every one of them flagged.

**The SME endorsed this on 2026-09-29**, with a supporting rationale that explains the
asymmetry better than the one that was here before: *"An aircraft already overhead has crew observing conditions; launching new capacity into unreported wind is committing blind."* The exception is not a
procedural allowance for an aircraft that happens to be committed — it is that the crew is
**there**, observing conditions the model has no figure for. That is also why it is scoped
to the aircraft's own incident: a crew overhead one fire observes that fire and no other.

**That rationale is not the SME's wording, and this README said it was.** An assistant
advising them wrote it; they relayed and endorsed it. I recorded it as their own words here,
in the code and in the eval data. Endorsing a sentence and composing one are different acts,
and conflating them inflates exactly the thing this project is careful about. The judgment
now carries `sme_quote_relayed`, and `Judgment` rejects any rationale that claims expert
authorship without a recorded message containing it — see
`_sme_authored_text_needs_a_recorded_message`.

**It does not move the headline, and it should not.** Endorsing a rule after being shown it
is not the same as judging a scenario without seeing the answer, which is the whole point of
`describe`. Expert agreement stays NOT YET MEASURED.

**NOT FIXED — the objective does not penalise delivering far beyond a fire's capacity.**
Gallons past the cap score zero, so the optimizer is *indifferent* to overshoot rather than
discouraged from it.

```
159 fire-assignments deliver more than the cap.  Median 1.5x, worst 5.8x.
  seed 111 SYN-INC-02: cap 4,000  delivered 23,000  (2 aircraft)  = 5.8x
```

Fixing it needs a price for overshoot, and there is no basis for one: is a second load on a
4,000-gallon fire wasteful, harmless, or prudent redundancy? That is an operational judgment.

**NOT FIXED — there is no concept of too many aircraft over one fire.** A count cap exists in
the domain and becomes a hard constraint, but every generated cap is in gallons, so it never
fires — and it is a dispatcher-supplied number rather than any notion of airspace saturation.

```
aircraft on one fire:  1 x163   2 x86   3 x24   4 x15   5 x4   6 x1   7 x2
```

Seven aircraft over one fire, and nothing objects. Fixing it needs a limit, and the limit is
exactly the kind of figure this project has spent eight rounds refusing to invent.

**NOT FIXED — delivery aircraft have no minimum useful contribution.** Supervision has one:
60 minutes usefully on scene, or the trip is not worth making. Delivery's only bar is "at
least one sortie".

```
95 of 507 assignments deliver under 10% of the fire's cap.
```

A fifth of all assignments are token contributions. Fixing it needs a threshold below which
sending an aircraft is not worth the airspace, which nobody has given.

### Two results that read backwards unless you know how they were produced

**A safety state the optimizer wanted to use for gain.** Fixing the No Divert defect added a
third state — a protected aircraft *held* on its incident, committed but not delivering, for
when the supervision its presence requires cannot be provided. `flying + held == 1` makes the
two states mutually exclusive but says nothing about preferring one, so with no penalty they
cost the same. The solver promptly held a 4,000-gallon protected tanker on seed 118 **so that
its supervisor could clear two other aircraft onto the same fire** — using the safety fallback
to dodge a requirement and gain delivery elsewhere.

**543 tests passed with that in place.** It was found by reading a plan, not by a red test. The
SME's rule has a condition — hold *"if required aerial supervision is unavailable"* — so
holding now carries an objective penalty that makes flying win whenever flying is possible at
all, and `tests/test_held_aircraft.py` guards it. The guard is caught only by the full-board
test: on a board reduced to one fire there is nothing to trade against, so the defect is
invisible. That is the general lesson — a mutation test is only as good as the scenario it runs
on.

**"0 infeasible scenarios" is not a quality result.** No generated scenario returns INFEASIBLE
any more, and that reflects what can force an assignment rather than the solver improving.
Every hard supervision rule is gated on aircraft actually being assigned — CA_CISRM_2026 p.88
defines Required as *"shall be over the incident when air tactical operations are
conducted"* — so once a protected aircraft can be held instead of pinned to a mission, nothing
forces an assignment and the empty plan is always lawful. Both seeds ever pinned in the tests
as "the infeasible seed" were pinned instances of the No Divert defect rather than properties
of the generator. The infeasibility machinery is now reachable only through the greedy
baseline, which commits first and checks afterwards.

### What the sensitivity sweep says about which numbers matter

Two findings from the 2026-09-26 run, both about how to read a ranking rather than about any
one value. Full method and table: [docs/SENSITIVITY.md](docs/SENSITIVITY.md).

**The most influential figure in the model is the one nobody published.** Supervision endurance
comes from an SME-supplied CAL FIRE OV-10 specification, plus a conservative default for an
unknown subtype. The default outranks both published figures by a wide margin:

| Endurance figure | Evidence | % of 50 seeded plans changed |
|---|---|---:|
| Unknown OV-10 subtype, 240 min | conservative default, **not published** | **70%** |
| OV-10D, 240 min | SME-supplied, spot-check pending | 28% |
| OV-10A, 330 min | SME-supplied, spot-check pending | 6% |

Every Lead Plane inherits the default, as does any ATGS or ASM whose record names no airframe.
So **the priority is platform-specific endurance for Lead and non-OV-10 ASM aircraft, not
confirming the OV-10 page** — the page moves 6% and 28% of plans, the borrowed figure 70%. The
OV-10A's 6% is not evidence it does not matter: at 330 minutes it is the longest endurance in
the model, so even its low band clears most missions in *this* corpus.

**Constraints mask one another, and a ranking cannot see it.** In the same run, the
sustained-wind limits for AIR_TACTICAL and LEAD_PLANE rose from the high thirties to **48%**
— and nothing about wind changed. The SME fuel-budget model is less restrictive than the
formulation it replaced, so wind now binds on pairs that endurance used to refuse first. Relax
one hard constraint and another appears to grow more influential, having done nothing.

The general form is worth stating because it applies to every number in that table: a
sensitivity score measures *how often this parameter is the one that decides*, which depends on
every other constraint in the model. It is not a property of the parameter.

### A measurement defect that made part of this ranking invalid

Worth stating in full, because it is the kind of error that reads as a result.

The placeholder sensitivity sweep varies one parameter at a time and counts the scenarios
whose plan changes. For a run, it reported `cycle.default_cruise_speed_knots` at **0% for
every delivery category** — which looks like a finding, *varying this changes no plan*, and
was not one. Cruise speed had moved onto the aircraft record, so the solver read the record
and never the config; but the generator built those records by loading parameters **from
disk**, and the sweep's override lived in memory. `git grep default_cruise_knots` at that
commit returns two lines: its own definition, and the supervision path. For a delivery
aircraft the parameter had no consumer at all. The sweep was faithfully reporting the
influence of a value nothing read.

**A parameter with no consumer and a parameter with no influence produce identical output
from a sweep**, and only one of them is a finding about the model. The other is a bug, and
it is the one an SME must never be handed as though it were the first.

It was not the only one. Two more defects in the same sweep each produced a number that
reads as a result: **nineteen placeholders had no band defined and were silently skipped**,
fifteen of them supervision endurance terms feeding a hard constraint, which now hold seven
of the top ten; and a **sign bug** clamped the negative `cutoff_minutes_from_sunset` to +1,
a cutoff *after* sunset, which every scenario rejected — the sweep counted each rejection as
a changed plan and ranked it **first at 100%**, above every real result. It scores 18% with
the sign preserved. All three are written up with what each cost in
[docs/SENSITIVITY.md](docs/SENSITIVITY.md).

Two things fixed the first. `generate_scenario` now takes the parameters it is given, so a
figure that lives on a record stays inside the ranking — the multi-engine cruise speed reappeared
immediately at 52%, the highest score in the table. And
[`tests/test_parameter_consumers.py`](tests/test_parameter_consumers.py) records every
parameter read during a full run and fails if any parameter is never read, with an explicit
list of the unreachable ones and a written reason for each.

That audit then found five more parameters nothing read, including
`airtanker.vlat_requires_approved_reload_base` — **sourced** to CISRM p.91 with a citation
page, with an accessor, and with no caller. The rule itself is enforced, unconditionally, by
`site_admits` in `routing.py`; the parameter was simply not consulted. A cited value that
nothing reads is worse than an unverified one, because the citation is what persuades a
reader not to check. All five are deleted, and the statements they encoded now live in prose
beside the code that actually enforces them.

### Known rough edges

- Deviation reasons are inferred heuristically, and the ladder claims a *cause* only when
  the evidence supports one. `UNEXPLAINED` was 36 of 171 deviations across the corpus --
  21%, and three of the four on the board an SME judged -- which is honest and useless to
  read. Two rungs now report the observation those cases share: the aircraft went to, or
  came from, other fires, named. That is **0 of 171 unexplained**, with the causal rungs
  still outranking the observational one 111 to 36 and a test that fails if it starts
  swallowing them. `UNEXPLAINED` itself is no longer reachable through `build_deviations`
  and is kept as a fallback for a future rung that stops matching; a test exercises the
  branch so it cannot rot unnoticed.
- The SEAT sunset+30 deadline never binds in day operations, because the official cutoff
  is always earlier. It is enforced and independently checked, but the sweep exercises it
  only through night-authorised incidents.
- **`CA_LOW_LIGHT_MULTI_ENGINE` fires 0 times in 120 scenarios**, and the arithmetic is in
  `tests/test_rule_coverage.py`. Start-up at 08:00 closes the sunrise band, and the 19:00
  cutoff leaves the sunset band a ten-minute slice that no return leg fits inside. What
  closes it is a *placeholder* cutoff blocking a *sourced* rule, which is why it is an open
  SME question rather than an accepted gap. The corpus is deliberately not widened to force
  it: this rule once sat at zero through a hardcoded constant, and that was a real defect.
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
config/source_precedence.yaml   which document governs when two of them disagree
data/sources/catalog.yaml       source records with verification status
data/sites/cisrm_bases.yaml     CISRM p.107/p.108 base tables, transcribed verbatim
docs/SPEC.md                    objective, architecture principle, scope, roadmap
docs/DECISIONS.md               design decisions and their rationale (D-001..D-041)
docs/GAP_ANALYSIS.md            code vs DATA_SPEC, with the open timing conflict
src/tankerline/domain/          Pydantic domain model
src/tankerline/solver/          CP-SAT model, infeasibility explanation
src/tankerline/baseline/        closest-resource greedy planner
src/tankerline/validation/      the independent checker (imports none of the above)
src/tankerline/nl/              NL -> constraint parsing (Phase 1)
src/tankerline/sop/             SOP corpus, retrieval, citation checking (Phase 2)
src/tankerline/replay/          expert replay eval; authorship buckets (Phase 4)
.github/workflows/ci.yml        builds and runs the image; asserts the sandbox
src/tankerline/generator/       seeded synthetic scenarios
evals/data/                     labeled sets for parsing, citation and replay evals
scripts/benchmark.py            p50/p95 latency and model calls per plan
scripts/eval_replay.py          expert replay eval
scripts/verify_container_contract.py  the container, checked without a daemon
scripts/ingest_faa_apt.py       FAA NASR coordinate ingest
scripts/todo_sme.py             generated TODO(SME) inventory
```

---

## Roadmap

| Phase | Scope |
|---|---|
| **0** ✅ | Domain model, CP-SAT solver, baseline, deviation report, independent validator |
| **1** ✅ | NL → constraint parser behind a provider interface, with parsing accuracy measured |
| **2** ✅ | SOP retrieval over the real documents, with citation accuracy measured |
| **3** ◐ | FastAPI service, map UI, Docker &mdash; *not deployed; container unbuilt* |
| **4** ◐ | Replay eval, latency and cost measured, failure modes documented &mdash; *no SME has authored a replay case, so expert agreement is unmeasured* |
| 5 | Rolling-horizon event-driven re-planning, sortie sequencing, full duty accounting |

---

## License

MIT — see [LICENSE](LICENSE). Public sources and synthetic data only; the CISRM and
NWCG PMS 505 documents it cites are public-domain works of government and are fetched,
not redistributed, by `scripts/fetch_sources.py`.

Two assets **are** redistributed here, and both permit it:

| Asset | Source | Licence |
|---|---|---|
| `src/tankerline/api/static/basemap.js` | US Census Bureau cartographic boundary | Public domain (17 U.S.C. 105) |
| `src/tankerline/api/static/fonts/*.woff2` | IBM Plex Sans and IBM Plex Mono, latin subset | [SIL Open Font License 1.1](src/tankerline/api/static/fonts/LICENSE.txt) |

The OFL requires its text to travel with the fonts, so it sits beside them and ships in
the wheel; a test asserts it is still served.
