# Phase 0 status — 2026-09-26

Where the project actually is. Every figure below is measured by something in CI, or it says
plainly that it is not measured.

**CI:** [run 36220075192](https://github.com/Frogman2745/tankerline/actions/runs/36220075192)
— 565 passed, 0 skipped, exit 0. The source PDFs are fetched and checksum-verified on the
runner, and the container is built and its contract checked without a daemon.

---

## Done, and proven in CI

| Capability | How it is proven |
|---|---|
| Deterministic allocation — CP-SAT, no LLM in the loop | `tests/test_solver_*`, `num_workers: 1` for reproducibility |
| A second, independently written engine | `tests/test_capacity_agreement.py` — exact agreement across 40 seeds |
| Validator re-derives every plan from the scenario | `tests/test_validator_*`, `validation/recompute.py` shares no arithmetic with the solver |
| 10 supervision rules as data, each citing its own page | `tests/test_sop_rule_provenance.py` — 12 of 12 anchors found in the source PDF |
| Severity decides mechanism: hard constraint / action item / penalty | `tests/test_supervision.py` |
| Supervision reach = the SME fuel-budget model, and only that | `tests/test_supervision_reach.py` — 26 tests, incl. a guard that a second reach model cannot return |
| A No Divert aircraft can be **held** rather than killing the board | `tests/test_held_aircraft.py` — 10 tests; 22 of 120 scenarios recovered, 60 fire-coverages |
| Assisted judgments cannot reach the expert headline | `tests/test_replay_eval.py` — unconstructable combination, plus a report that prints every bucket |
| Every parameter has a live consumer | `tests/test_parameter_consumers.py` — found and removed 5 parameters nothing read, one of them *sourced* |
| No interview-sourced value used as a specification | `tests/test_provenance_and_config.py`, with a planted violation proving the walk works |
| Night fuel reserve floor for airplanes (14 CFR 91.151(a)(2)) | `tests/test_supervision_reach.py`; rotorcraft correctly excluded under 91.151(b) |
| Wind modelled in both engines and on supervision reach | `tests/test_wind.py` |
| Wheels-down, not last drop, bounds the day | `tests/test_recovery.py` |
| NL constraint parsing: 0 hallucinations, 0 leaks, 0 over-extractions | `scripts/eval_nl_parser.py` — 50/51 exact, offline stub only |
| SOP citation retrieval: page@5 100%, MRR 0.873 | `scripts/eval_sop_retrieval.py` |
| Container builds and runs | CI job "Build and run the image" |
| README's own claims match the code | a test compares the placeholder count to `scripts/todo_sme.py` |

**Repo is private.** Nothing is deployed; there is no live URL.

---

## Open engineering — mine, not blocked on anyone

| Item | Why it matters |
|---|---|
| `CA_LOW_LIGHT_MULTI_ENGINE` fires 0 times in 120 scenarios | Traced and arithmetic, not a thin corpus — but it means 9 of 10 supervision rules are exercised, not 10. Unblocking it needs the sunset cutoff answer below, not code |
| Corpus generates no ATCO and no HLCO | Both are named in California requirement groups, so those branches are untested. Adding them re-rolls every seed, including the two judged boards, so it is sequenced rather than skipped |
| Rotorcraft 20-minute reserve not modelled | Nothing to apply it to while no HLCO is generated. Follows the item above |
| `route_factor` for rotor wing is my extrapolation from a fixed-wing answer | 28% of plans. Not an SME question yet because nobody was asked |
| Sweep score is not monotone in band width | `wind · AIR_TACTICAL` rose on a narrower band. Untraced, and recorded as untraced, so small differences in that table should not yet be read as meaningful |
| Real-base scenarios covered on 3 seeds, not the corpus | `tests/test_sites.py` |
| Engineer-authored replay cases are stale | They pin plans from before the decision window, the fuel budget and the held state landed, so 5 of 6 now disagree. They are harness cases and touch no expert figure, but they no longer pin much. Rewriting them to match current output would make them tautological, so they need re-deriving from the rules instead |
| **Supervision is modelled as REQUIRED, never as WARRANTED** | 28 of 270 worked fires run at 20 kt or more with nobody overhead and no rule asking for anybody. All compliant. The SME would want a Lead to assess the drop first; the chart does not say so and inventing a threshold would be inventing an operational number |
| Wind holds no gust, forecast-trend or terrain data | A value under the limit means "not refused", never "feasible". Marginal band proposed, not implemented |
| Unreported wind refuses new capacity | An aircraft already committed to the incident keeps working it, because its crew is observing conditions the model has no figure for; anything else is refused. SME-endorsed 2026-09-29 as seed 109 judgment 3; the supporting rationale was relayed by the SME, not written by them. Worked rate 68% -> 24% |
| **Objective does not price overshoot** | 159 fire-assignments deliver more than the cap, worst 5.8x. Needs a price for overshoot that nobody has given |
| **No concept of too many aircraft over one fire** | Up to 7 observed. The one count mechanism never fires, and it is dispatcher-supplied rather than an airspace limit |
| **Delivery has no minimum useful contribution** | 95 of 507 assignments deliver under 10% of the fire's cap. Supervision has a 60-minute floor; delivery has none |

---

## Blocked on SME input, with measured influence

Percentages are the share of 50 seeded scenarios whose plan changes when that value is varied
across a stated band. Method and bands: [SENSITIVITY.md](SENSITIVITY.md). Questions:
[SME_QUEUE.md](SME_QUEUE.md).

| # | Question | Influence |
|---|---|---:|
| 1 | **Lead Plane and non-OV-10 ASM endurance.** Everything without a named airframe borrows the conservative OV-10 figure | **70%** |
| 2 | Sustained-wind limit for a multi-engine airtanker. No published category-wide limit found in either primary source | 58% |
| 3 | Multi-engine airtanker cruise speed | 50% |
| 4 | Sustained-wind limits for AIR_TACTICAL and LEAD_PLANE | 48% |
| 5 | Is there a real limit on how far a helicopter is sent to a fire — distance, flight time, or a fuel calculation? Its own comment claims it "bites rarely"; it binds 46% of the time | 46% |
| 6 | Sustained-wind limit for a SEAT | 42% |
| 7 | Reload and ramp time for a multi-engine airtanker | 40% each |
| 8 | How long must a supervisor be usefully overhead for the trip to be worth making? | 38% |
| 9 | How far before sunset does the official cutoff fall? A **placeholder blocking a sourced rule** — it is what makes `CA_LOW_LIGHT_MULTI_ENGINE` unreachable | 20% |
| 10 | Does agency policy set a fuel reserve above the federal floor, and does it change day to night? | not swept — a regulatory floor, answered in words not a band |
| 11 | How much further than the nearest compatible base before an aircraft recovers to the nearer one? | 26% |
| 12 | How much of a dispatch day is decided before start-up? | not swept — a clock hour has no plausible multiplier band |

**71 of 103 parameters are still unestablished.** The OV-10 endurance figures are supplied but
their spot-check is pending, so they count as unestablished rather than done.

### The one thing that is not a parameter

**Expert replay agreement is NOT MEASURED.** Two boards are checked into `docs/` —
[seed 13](seed13_situation.txt) and [seed 118](seed118_situation.txt) — and the harness scores
judgments against plans, with a test proving the set contains a disagreement so it cannot return
`AGREED` unconditionally. What is missing is judgments from a real air base manager. They cannot
come from an AI: agreement with the model is the only thing the replay eval measures that
nothing else does, and generating both halves would measure nothing at all.

---

## Before a public release

1. **The OV-10 spot-check.** Someone reads CAL FIRE's OV-10 page and records who and when. The
   catalog record is `UNVERIFIED` until then, and the README says so.
2. **Question 1 above**, the 70% item. A public repository whose most influential number is
   borrowed from an aircraft it is not should say that in the README — it does — but it is worth
   fixing first.
3. **Seed 118 judgments**, so the headline stops reading NOT MEASURED.
4. Re-run the sweep after 1–3, because fixing the most influential parameter changes which of
   the rest matter.
5. A licence decision is already made (MIT) and the Limitations section is already honest about
   every item above, so neither blocks.

## Before a live deployment

6. **Nothing is deployed and the image has never run anywhere but CI.** The container contract
   is checked without a daemon, which is not the same as having served a request in an
   environment nobody controls.
7. **No language model has ever been run.** Every parsing figure comes from an offline keyword
   stub, so cost and latency for the real provider are unmeasured. The README's cost and latency
   numbers cover the deterministic path only.
8. **No authentication, rate limiting or request budget** on the HTTP API.
9. **A deployed demo invites operational use, and this model is not fit for it.** Every plan
   would need the same not-for-operational-use banner the UI already carries, and the
   deployment should be read-only against synthetic scenarios.

---

## What would change my confidence most

Not a parameter. **An SME disagreeing with a plan for a reason the model cannot represent at
all** — the way the supervision-radius question turned out to be a fuel budget, and the way the
return leg turned out to go somewhere other than home. Both were structural errors that no
amount of tuning would have found, and both came from one person saying "that is not how it
works".
