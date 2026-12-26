# Design decisions

One entry per decision that could reasonably have gone the other way, with the reasoning
that settled it. Entries are not revised when a decision is superseded; a later entry
supersedes an earlier one, and both stay.

---

## D-001 — The solver allocates; it does not schedule

**Decision.** Phase 0 produces an allocation snapshot at a single decision time. Sortie
counts are *derived constants* computed before the model is built, not decision variables.

**Alternatives.** A pure assignment model that ignores time entirely; a full multi-period
model scheduling each sortie as an interval with NoOverlap and cumulative base capacity.

**Why.** Pure assignment would leave most of `ops_parameters.yaml` inert — turnaround,
reload and duty limits would be declared and unused, and the plan would say nothing about
how much retardant actually lands. Full sortie scheduling is the honest long-term model but
an order of magnitude larger, much harder to verify independently, and a near-certain route
to Phase 0 never finishing. Deriving sortie capacity from distance, duty, light and
turnaround makes those parameters load-bearing while keeping the model boolean. The 120-
scenario suite runs in under four seconds as a direct result.

**Cost.** The plan cannot express "this tanker works fire A then fire B". Deferred to
Phase 5.

---

## D-002 — Legality is hard; coverage is soft

**Decision.** Hard constraints govern the legality of assignments the plan makes. Leaving
an incident short is reported as unmet demand, never as a violation.

**Why.** In initial attack there is routinely not enough to go round. Had "every incident
is covered" been a hard constraint, nearly every realistic scenario would return INFEASIBLE
and the headline test — zero violations across 120 scenarios — would be satisfied by a
solver that never produced a plan at all. Making legality the hard part gives the test
content: it asserts that every assignment made is one that could actually be flown.

**Consequence.** INFEASIBLE is reserved for genuinely contradictory inputs, which is
exactly the case the infeasibility tests target.

---

## D-003 — The validator re-implements what it checks

**Decision.** `tankerline.validation` shares no code with the solver, the capacity
derivation, the routing rules or the baseline planner. It re-derives all of them. The
boundary is enforced by `test_independence`, which walks the import graph.

**Alternatives.** Import the reference implementations and check consistency; or assert the
boundary in a comment.

**Why.** A validator that imported `tankerline.capacity` could only ever confirm that the
solver had applied its own arithmetic consistently. It could never catch the arithmetic
being *wrong*, which is the failure that matters. Two implementations that agree are
evidence; one implementation checked against itself is not.

The duplication is roughly 150 lines. It paid for itself on the first run: the reference
routing fell back to "whatever the aircraft can carry" when an incident requested a drop
the aircraft could not make, so the baseline sent water-only helicopters to retardant-only
incidents. The validator disagreed. The validator was right.

`test_capacity_agreement` cross-checks the two implementations across 40 scenarios, so
drift surfaces as a test failure rather than as a plan claiming capacity it does not have.

---

## D-004 — Severity selects the enforcement mechanism

**Decision.** A supervision rule's severity determines which of three mechanisms enforces
it, and the three are genuinely different:

| Severity | Mechanism | Can cause INFEASIBLE? |
|---|---|---|
| `RECOMMENDED` | objective penalty | no |
| `ORDER_REQUIRED` | post-solve action item | **no** |
| `OVERHEAD_REQUIRED` | hard reified CP-SAT constraint | yes |

**Why.** CISRM p.88 distinguishes *Required* (shall be over the incident) from *Ordered*
(shall be ordered; operations may continue while it is en route, on order, or unavailable).
Modelling an ordered resource as a constraint would refuse plans that policy explicitly
permits. Of eleven chart rows, seven reach the solver, one becomes a penalty and two become
action items — so the model stays small and the rules stay editable in YAML.

---

## D-005 — Requirements nest; they do not flatten

**Decision.** A requirement is `all_of` a list of `any_of` groups, with an optional
`fallback`.

**Why.** Two chart rows cannot be expressed otherwise. *Requested* and *Weather* both
demand "Lead/ATCO/ASM **and** ATGS" — a conjunction of disjunctions. And the congested-area
row's "ATGS may be used if no Lead" is a preference with a permitted substitute, not a
four-way disjunction; flattening it would lose the ordering the action item has to
communicate, so "order a Lead; an ATGS may be used if none is available" would collapse
into "order a Lead or an ATGS".

---

## D-006 — The two counting rules count different things

**Decision.** The general three-or-more rule counts *aircraft*, supervision included. The
Level 2 SEAT rule counts *other tactical aircraft*, supervision excluded. Both are `Trigger`
fields, not branching logic.

**Why.** PMS 505 separates aerial supervision resources from tactical resources, naming
helicopters, airtankers and water scoopers as examples of the latter. If supervision
counted as tactical, assigning a supervisor to satisfy one rule could trip another — a
requirement generating a further requirement. Rules are evaluated against the completed
assignment set, so a supervisor may contribute to the general count *and* satisfy it
without recursion.

---

## D-007 — Supervision binds only when operations are conducted

**Decision.** The two constant triggers (supervision requested, marginal weather) are gated
on at least one aircraft being assigned to the incident.

**Why.** CISRM p.88 defines *Required* as "shall be over the incident **when air tactical
operations are conducted**". Ungated, those rules demanded a supervisor over incidents no
aircraft were working, which made otherwise ordinary scenarios infeasible for no
operational reason. Found while building the generator; the gate applies in all three
implementations (CP-SAT, solver reporting, validator).

---

## D-008 — Missing demand is an error, not a default

**Decision.** An incident with no demand cap raises `DEMAND_CAP_REQUIRED`. A cap is resolved
by priority: requested gallons, requested aircraft by category, maximum delivery aircraft,
explicit scenario cap. A cap is never derived from acreage or incident level.

**Why.** A value-weighted objective is unbounded per incident: the forty-thousandth gallon
on the highest-value fire scores exactly as much as the first, so an uncapped optimizer
concentrates every resource there. The two tempting escapes are both wrong. Leaving it
uncapped produces artificial concentration; inferring gallons from fire size invents a
delivery standard no source states. Refusing is the only option that neither fabricates nor
misbehaves. The synthetic generator therefore supplies its own explicit, flagged cap.

**Implementation note.** A cap in gallons saturates the objective via `AddMinEquality`. A
cap in aircraft or sorties becomes a hard count constraint instead — converting those into
gallons would require a payload assumption the cap's source never made.

---

## D-009 — Closest resource means earliest feasible arrival, and distance is kept anyway

**Decision.** The baseline selects by earliest feasible arrival
(`max(decision_time, available_at) + mobilization + travel`) and retains `distance_nm`,
recording whether the selected resource was also the closest by distance and, when not, why.

**Why.** CISRM p.77 speaks of the resource with the shortest distance reaching the incident
first, and the same section requires availability and delivery time to be weighed. Those
readings can disagree: a nearer aircraft that is not yet available arrives later. Choosing
one and discarding the other would silently redefine a policy term, so both survive in the
audit and the divergence is reported.

---

## D-010 — Deviation from the baseline carries no penalty

**Decision.** Nothing in the objective penalises differing from the closest-resource
baseline. A test asserts no such weight exists.

**Why.** The deviation report is the product. A tool that only emitted its own answer would
be unfalsifiable; one that emits the standard-practice answer beside it, with every
divergence named, is a training and after-action instrument. Penalising deviations would
suppress exactly the output the system exists to produce.

---

## D-011 — A blank source cell is its own value

**Decision.** Bishop's blank approved-aircraft cell is recorded as `SOURCE_UNSPECIFIED`,
distinct from an empty approved set. Routing refuses to use the site and reports the reason.

**Why.** Reading a blank cell as "nothing approved" invents a restriction the source does
not state. Reading it as "everything approved" invents a permission. Both fabricate an
operational fact. Admitting the gap is the only reading that adds nothing.

---

## D-012 — Requirement state and resource movement are separate enums

**Decision.** `RequirementStatus` (NOT_TRIGGERED, ORDER_REQUIRED, REQUIRED_ON_SCENE,
SATISFIED, WAIVED_WITH_MITIGATION) is distinct from `ResourceStatus` (AVAILABLE_AT_BASE,
COMMITTED, ORDERED, EN_ROUTE, ON_SCENE, UNAVAILABLE). `ordered_en_route` is derived from the
pair and never stored.

**Why.** The original single enum folded a requirement's state together with a resource's
movement, which is what made `ORDERED_EN_ROUTE` ambiguous — it asserted two independent
facts in one value. Splitting them keeps both halves meaningful and lets a Phase 0 snapshot
represent an already-ordered resource without the optimizer generating time-based
transitions.

The detailed 13-value `AircraftStatus` is kept for display and audit, with a documented
rollup to the coarse `ResourceStatus`. The solver reads neither: `resolve.py` is the only
module that touches `AircraftStatus`, and everything downstream sees
`ResolvedAircraftState`, which carries no status field at all.

---

## D-013 — Placeholders are a field, not a comment

**Decision.** Every placeholder parameter carries `todo_sme: true`. Values transcribed from
a verified source carry a citation instead and are deliberately *not* marked TODO.

**Why.** Placeholders were originally marked with YAML comments, which the parser discards —
so `scripts/todo_sme.py` found 4 of 58. An inventory that exists to surface unverified
figures is worse than useless when it silently misses most of them. Marking sourced figures
as TODO would be the opposite failure: it would bury the values that genuinely need
attention under ones that do not.

---

## D-014 — Policy profiles refuse to approximate each other

**Decision.** `PolicyProfile.FEDERAL_PMS_505_2025` is declared but not implemented. A
scenario requesting it is rejected, and `RuleSet.load` refuses a rule file whose profile
does not match.

**Why.** The federal congested-area handling differs materially from California's — PMS 505
lists ASM/LPIL as ordered and ATGS/ASM as required, where CISRM orders Lead/ATCO/ASM with
ATGS as a permitted fallback. Running federal scenarios through California's rules would
produce plausible, wrong, confidently-labelled output. Refusing is the smaller failure.

---

## D-015 — Verified means someone is named

**Decision.** A `SourceRecord` with `verification_status: VERIFIED` must carry `verified_by`
and `verified_on`, enforced by a model validator.

**Why.** The CISRM and PMS 505 content in this repository was verified against document
text by the project's subject-matter expert. The author of this codebase has not personally
read either document. Recording the verifier keeps a transcription from being mistaken for
an independent reading — which matters most precisely when the citations look most
authoritative.

---

## D-016 — `system-certs` is committed, not remembered

**Decision.** `uv.toml` sets `system-certs = true`, and `.python-version` pins 3.12.

**Why.** On a machine behind a TLS-inspecting proxy, uv fails every network operation with
`invalid peer certificate: UnknownIssuer` — including the interpreter download, which makes
the project's own Python 3.12 pin unsatisfiable. The fix was originally a flag to remember
on every command, which is the kind of setup step that silently becomes tribal knowledge.
Committing it moves the knowledge into the repository.

**Why it is safe to commit.** The OS trust store is a superset of uv's bundled webpki roots
on any ordinary machine, so the setting costs nothing where it is not needed. This is a
change in where trust roots are read from, not a relaxation of verification — certificates
are still validated.

---

## D-017 — One airport can be two sites

**Decision.** Each row of the CISRM p.107 tables becomes its own `Site`, keyed
`CISRM:ATB:<id>` or `CISRM:RLD:<id>`. Redding therefore appears twice, sharing one
coordinate.

**Alternatives.** One `Site` per airport with the two rows' approved codes unioned.

**Why.** The two Redding rows disagree: as an airtanker base RDD admits SEATs (`S`), as a
reload base it does not. Unioning the codes would silently grant SEATs a reload they are not
listed for — inventing a permission out of a data-modelling convenience. Keeping them
separate preserves exactly what each row states.

**Cost.** Routing considers both records at such an airport. Harmless while Phase 0 does not
model base capacity as a constraint; when it does, capacity must be attached to the airport
rather than to each row.

---

## D-018 — The MAFFS table contributes remarks, not sites

**Decision.** CISRM p.108 rows annotate the matching p.107 site with their remarks
(`R`/`H`/`F`) instead of becoming sites of their own.

**Why.** All ten MAFFS operating bases already appear in the p.107 tables, and p.108 prints
no approved-aircraft codes and no FAA identifiers. Creating separate records would produce
ten duplicates whose compatibility was `SOURCE_UNSPECIFIED` — routing would then report
"compatibility unknown" for bases that are in fact fully specified one page earlier, which
is worse than useless.

**Guarding the assumption.** `maffs_bases_not_in_p107()` returns any MAFFS base absent from
p.107, and a test asserts it is empty. If a future edition lists a standalone MAFFS base,
that fails loudly rather than the base being dropped by a loader that only reads p.107.

---

## D-019 — Real bases, synthetic everything else

**Decision.** `generate_scenario(..., use_real_bases=True)` swaps in the CISRM base network
while incidents, aircraft and supervision stay fabricated. The scenario's
`default_field_source` remains `SYNTHETIC_SCENARIO`; the real sites carry per-record source
overrides naming `CA_CISRM_2026` and the FAA dataset.

**Why.** A mixed scenario is the case field-level provenance exists for. Real geography
makes the VLAT reload restriction bite the way it does operationally — a VLAT near Hemet
must reload at San Bernardino, not at the field next door — while nothing fabricated
inherits a real source by accident. A test asserts that separation holds in both
directions.

---

## D-020 — Coverage is measured, not assumed

**Decision.** `tests/test_rule_coverage.py` asserts that every supervision rule fires in
the corpus, that the generator still produces each rule's trigger conditions, and that
diverts and varied deviation reasons occur.

**Why.** "Zero hard-constraint violations across 120 scenarios" is a claim about the rules
the corpus actually *fires*. When the claim was first made, **three of ten rules had never
fired once** — MAFFS, foreign-government airtankers and low-light multi-engine drops were
all untested by a result that appeared to cover them. A violations-only suite is
structurally blind to this: a rule that never triggers contributes zero violations and
looks indistinguishable from a rule that always passes.

The generator gained MAFFS and foreign-government aircraft, night operations, declared
supervision groups, pre-committed aircraft, and a varying `decision_hour`. The last was the
subtle one: a corpus decided only at midday can never place a drop inside the low-light
band either side of sunset, so that rule was unreachable no matter what aircraft existed.

**What it bought immediately.** The richer corpus exposed two real defects within minutes —
see D-021 and the night-gate fix in `validation/recompute.py`.

---

## D-021 — The two engines must agree on whether a scenario is answerable

**Decision.** When the baseline cannot supervise an aircraft it is not permitted to remove,
it returns INFEASIBLE with an explanation instead of a plan. A test asserts the baseline
and the solver never disagree about feasibility.

**What went wrong.** The baseline's No Divert pass assigned protected aircraft without
checking the supervision their presence demands, so a VLAT committed under an IC No Divert
was kept with no VLAT-endorsed Lead overhead. 17 of 120 scenarios produced a non-compliant
baseline. The solver had been right all along: it proved those scenarios INFEASIBLE through
an unsatisfiable hard constraint.

**Why it is INFEASIBLE rather than a flagged plan.** An aircraft the IC has protected is on
a fire whose required supervision cannot reach it. No allocation decision changes either
fact, so there is no lawful plan to offer — and offering one anyway would put a dispatcher
in front of a proposal that breaches policy without saying so.

**Why the disagreement is the interesting part.** Two independent engines reaching opposite
conclusions about whether a problem is even answerable is exactly the signal the two-plan
design exists to produce. A single-engine system would have shipped the violating plan with
nothing to contradict it.

---

## D-022 — The LLM's vocabulary cannot express an assignment

**Decision.** The provider protocol returns `ConstraintProposal` and nothing else.
`ConstraintKind` contains six values, every one of which *constrains* the allocator; none
of them *is* an allocation.

**Why this rather than a prompt instruction.** "The LLM never makes assignments" is the
project's non-negotiable principle, and a principle enforced by asking a model nicely is
not enforced. Making it structural means no prompt, jailbreak, fine-tune or model error can
produce an allocation, because the type the provider returns has no field that could carry
one. `test_the_constraint_vocabulary_cannot_express_an_assignment` pins the enum so a
future kind cannot quietly widen it.

**Consequence.** Adding a genuinely new constraint kind is a deliberate act with a test to
update, which is the correct amount of friction for the one boundary that matters most.

---

## D-023 — Grounding refuses rather than resolves

**Decision.** A reference that names nothing is rejected. A reference that names more than
one thing is also rejected. Matching collapses formatting (`T-101`, `t101`, `T 101`) but
never spelling, and there is no fuzzy or edit-distance matching anywhere.

**Why no fuzzy matching.** A near-miss on an aircraft identifier is exactly the case where
guessing is most dangerous and least detectable. `TANKER-911` is one character from
`TANKER-910`, and a parser that "helpfully" resolves it produces a constraint on the wrong
aircraft that reads perfectly plausibly in the plan.

**Why ambiguity is a refusal.** Two airtankers in the eval fixture share the S-2T
designation. Resolving "the S-2T" to the first match would invent a dispatcher's intent.
The rejection names both candidates, so a human can resolve it in a second.

---

## D-024 — Rejections are output, not an error path

**Decision.** A proposal that fails validation becomes a `Rejection` on the `ParseResult`,
carrying a reason code and a human-readable detail. `apply_to_scenario` attaches only the
constraints that survived.

**Why.** A silently discarded constraint is worse than a refused one: the dispatcher
believes their instruction was understood and the plan is built without it. Surfacing the
rejection costs a line of output and prevents a whole class of quiet wrongness.

---

## D-025 — Safety metrics are separated from accuracy metrics

**Decision.** The eval reports exact match, precision and recall alongside three counters
that must be zero: hallucinated references, assignment leaks and over-extraction on
utterances that state no constraint.

**Why they are different kinds of number.** Accuracy is a property of the model and will
vary with it. The three zeros are properties of the *grounding layer* and must hold
whatever provider is plugged in. Reporting them together as one score would let a better
model mask a broken boundary, or a weak model make the boundary look broken.

**Over-extraction gets its own counter** because it is the worst failure mode. Inventing a
constraint from "what's the weather at Ridge?" silently narrows the solver on the strength
of a question.

---

## D-026 — The offline provider is a test double, and its score is labelled as one

**Decision.** `PatternProvider` is a deterministic keyword matcher, deliberately *not*
tuned to the labeled set. Genuine language problems such as anaphora are left unhandled.

**Why not tune it.** Every rule added to fit a labeled example makes the harness score less
informative. The stub exists so the pipeline, grounding and eval can run with no key and no
cost -- its number measures the apparatus, and the README says so in those words.

**Why leave the anaphora failure.** "Cap Cedar at 2 aircraft; do not send TANKER 910
*there*" needs the pronoun resolved. A keyword matcher that appeared to handle it would be
misrepresenting what it does, and one honest failure is more useful than a hidden special
case.

---

## D-027 — Sonnet by default, and the eval decides

**Decision.** `AnthropicProvider` defaults to `claude-sonnet-5`, and
`scripts/eval_nl_parser.py` takes `--model`.

**Why.** This is bounded structured extraction over a closed vocabulary with a
schema-constrained tool, not open-ended reasoning. Phase 4 reports cost and latency per
run, so the accuracy-versus-cost trade-off is precisely the kind of question the eval
harness exists to answer -- asserting a model choice without measuring it would waste the
instrument.

---

## D-028 — Citations point at printed pages, recovered from the document

**Decision.** `sop/document.py` reads the page number each page prints in its own running
header. Citations use that number; a page printing none cites `pdf:N` rather than
inventing one.

**Why.** PDF indices are not printed numbers. CISRM front matter shifts everything by two,
so the supervision chart is PDF page 91 and prints 89. A citation built on the index would
be precise, confident and wrong — and wrong in the way least likely to be noticed, because
it looks checkable.

The offset is read per page rather than computed once, because documents insert unnumbered
pages and restart numbering at appendices. Both documents reach 96% coverage; the misses
are covers and dividers, which genuinely print nothing.

---

## D-029 — Rules carry the source phrases that justify them

**Decision.** Every supervision rule lists `source_anchors`, and a test opens the real PDF
and confirms each phrase appears on the page the rule cites. 12 of 12 verify.

**Why.** A citation nobody checks is decoration, and decoration that looks authoritative —
a reader is *less* likely to verify a cited claim than an uncited one. Without this, the
citations would rot silently the first time the source is revised.

**What it confirmed.** The primary source independently validates two judgment calls made
earlier from the SME's transcription. The Requested row reads "Required Required" across
both columns, which is why requirements nest rather than flatten (D-005); the
congested-area row reads "Order" and "May use if no Lead/ATCO/ASM", which is the fallback
slot rather than a four-way disjunction. Both were encoded before the PDF was ever opened.

---

## D-030 — A chunk never spans a page

**Decision.** Chunks are overlapping windows *within* a page. A requirement split across a
page break becomes two partial chunks rather than one complete chunk citing two pages.

**Why.** A chunk covering pages 89 and 90 cannot honestly cite either. Citing p.89 when
half the supporting text is on p.90 produces exactly the failure this phase exists to
prevent: a citation that looks checkable and isn't. The retrieval cost is real and
accepted.

---

## D-031 — Page accuracy and support are different numbers

**Decision.** The citation eval reports page accuracy and MRR separately from *support*: a
labelled phrase that must appear in a retrieved passage.

**Why.** Landing on the wrong page sends a reader where the claim is not. Landing on the
right page with a passage that does not support the claim is subtler and worse — the page
number checks out at a glance while the text does not say the thing. A system can score
well on the first and badly on the second, which is precisely what makes
retrieval-with-citations feel trustworthy when it is not. Combining them into one score
would hide that.

---

## D-032 — The default retriever follows the eval, not the specification

**Decision.** Phase 2 was specified as hybrid BM25 + dense + RRF. The hybrid measured
worse than BM25 alone, so BM25 is the default, and a test asserts the default is whichever
retriever measures best.

| retriever | page@1 | page@5 | MRR | support@1 |
|---|---|---|---|---|
| BM25 | 66.7% | 90.5% | 0.773 | 85.7% |
| dense (LSA) | 23.8% | 57.1% | 0.354 | 47.6% |
| hybrid RRF | 47.6% | 66.7% | 0.575 | 71.4% |

**Why.** RRF weights both rankings equally, so a weak dense ranking actively pulls correct
passages down the list. Shipping the hybrid because the roadmap promised one would be
shipping a measured regression — and the eval exists to catch that.

**What this is not.** It is not evidence that hybrid retrieval does not work. The *offline*
dense index is a placeholder, exactly as `PatternProvider` is in Phase 1: latent semantic
analysis over 1,189 chunks is a weak stand-in for an embedding model. `Embedder` is the
swap point, and the default should be revisited when a real one exists — by re-running the
eval, not by assuming.

**Why the weights are not tuned.** Twenty-one labelled questions is far too few to fit
fusion weights against without simply memorising them.

---

## D-033 — There is no approve endpoint

**Decision.** The API reports an approval state that is permanently
`PENDING_HUMAN_APPROVAL`, and no route can change it. A test asserts the route table
contains nothing named approve, dispatch, execute, order or send, and no mutating verb.

**Why not just add one.** Approving a plan is an act of authority by a qualified person,
recorded by whatever system acts on it. Tankerline does not act on plans, so an approval
stored here would look official while meaning nothing — the worst combination. It would
also make the service *appear* to be the system of record for a decision it has no part
in, which is exactly how a decision-support tool becomes mistaken for a dispatch system.

---

## D-034 — The disclaimer travels in the payload

**Decision.** Every plan, health and meta response carries `not_for_operational_use` and
the disclaimer text. The plan also carries the placeholder-parameter count.

**Why not only the UI banner.** JSON outlives the page that fetched it. A response gets
pasted into a chat, saved to a file, forwarded to somebody who never loaded the page and
never saw the README. The caveat has to be attached to the thing that travels.

---

## D-035 — Resources are found, not assumed

**Decision.** `paths.py` resolves the configuration root from `TANKERLINE_ROOT`, then the
working directory, then the checkout above the package — and names all three when it
fails.

**What went wrong.** Every resource path resolved relative to `__file__`. That works in a
development checkout and breaks the moment the package is installed, because
`site-packages/tankerline/config/` has no repository above it. The entire test suite runs
from the checkout, so nothing caught it. It surfaced only when the built wheel was
installed into a clean virtualenv — one step short of the container, where it would have
been a crash on startup with no obvious cause.

**Why the files stay outside the wheel.** Changing an operational parameter should not
require rebuilding and redeploying code. A limit buried in a wheel is a limit nobody will
edit, which defeats the point of externalising it in the first place.

---

## D-036 — The map is a schematic, and says so

**Decision.** An inline SVG with an equirectangular projection. No tile layer, no mapping
library, no CDN, no API key.

**Why.** The container then renders with no network egress, and a test asserts the page
contains no external reference. At the scale of one GACC the distortion is small, and
shipping a projection library and a tile dependency to draw thirty dots would be the wrong
trade. Calling it a schematic in the interface is cheaper and more honest than implying
survey accuracy the projection does not have.

**Cost.** No terrain, no roads, no real geography to orient against. A basemap would help a
dispatcher and is the obvious upgrade — behind a toggle, so the no-egress path survives.

## D-037 — The container is verified without a container runtime

Docker is unavailable here: no daemon, no WSL distribution, no podman. The honest
options were to ship an unverified `Dockerfile` and say so, or to verify everything
about it that does not need a daemon and say what is left.

`scripts/verify_container_contract.py` does the second. It walks the Dockerfile's own
steps in order &mdash; build the wheel, confirm the UI assets are packaged, install into
a clean environment with the `[api]` extra, reproduce the image's `/app` layout, start
the service from it, and run the healthcheck command. It prints what it did *not* check
at the end, so a passing run cannot be mistaken for a built image.

`tests/test_container.py` covers the rest: the properties of the Dockerfile and compose
file that are easy to lose in an edit and expensive to discover in production. It
asserts the runtime stage carries no build tooling, that `USER` follows the `chown`,
that every `COPY` source exists, that `.dockerignore` excludes nothing the service reads
at runtime, and that the exposed port matches both the command and the compose file.

One thing changed as a result. The runtime stage restated `fastapi>=0.115` and
`uvicorn[standard]>=0.32` alongside the wheel, duplicating constraints that
`pyproject.toml` already declares under the `[api]` extra. Two lists of version bounds
drift, and the copy in a Dockerfile is the one nobody remembers to update. The stage now
installs `"$(ls /tmp/*.whl)[api]"`, and a test asserts the versions are not restated.

This does not make the image verified. It makes the gap small and named.

## D-038 — A replay case is a set of judgments, not an expected plan

The obvious shape for an expert replay eval is: the expert writes the plan they would have
made, and the system is scored on how close it comes. That shape does not survive contact
with the problem.

Writing out an expected assignment set asks the expert to reproduce a CP-SAT model by hand,
including its tie-breaking. When the two differ, the disagreement is ambiguous between "the
solver is wrong" and "two equally good plans exist and we picked different ones". An eval
whose failures cannot be interpreted is not an eval.

So a case is a scenario plus judgments: *this aircraft should not be going there at this
hour*, *a MAFFS commitment requires supervision*, *there is no lawful plan here and the
tool should say so*. Eight kinds, a closed vocabulary, each scoring exactly. That is what
a former air base manager can assert without reproducing anything, and a disagreement
names one specific thing.

Three consequences fell out of the design.

**Unscoreable is a third outcome.** A judgment naming an aircraft the scenario does not
contain is a defect in the case, not a disagreement with the system. Folding it into the
denominator would quietly deflate the agreement rate; folding it into DISAGREED would
blame the solver for a typo. It is counted and named on its own, and the runner exits
non-zero when the shipped set contains any.

**`describe` never prints the plan.** Showing an expert the system's answer before asking
what they expect anchors them to it. `python -m tankerline.replay.describe <seed>` prints
incidents, aircraft, sites and the clock, and a test asserts the output contains none of
the plan's vocabulary.

**One case disagrees on purpose.** A replay set where everything agrees cannot distinguish
a working harness from one that returns AGREED unconditionally, and a test asserts at
least one disagreement survives.

## D-039 — Authorship is a field, and the two buckets are never summed

The Phase 4 specification asks for agreement with SME judgment. No SME has authored a case
in this repository. The engineer-authored set scores 83.3%, and reporting that under a
heading containing the word "expert" would be the single most misleading thing this
repository could do — a reader skimming a README cannot tell "a wildfire aviation SME
agrees with these plans" apart from "the author agrees with his own code".

A disclaimer in prose was not enough, because prose is what gets summarised away. So the
distinction is structural:

- `Judgment.author` is required, not optional, and there is no default.
- `ReplayReport.expert_agreement_rate` returns `None` when no SME has judged anything,
  rather than 0.0 or 1.0. A caller wanting a percentage must handle its absence.
- `format_report` prints `NOT YET MEASURED` where the figure would go.
- `--fail-under` refuses to run without an expert rate, and says explicitly that the
  engineer bucket is not a substitute.
- Each bucket prints what it actually means on the same line as its number, so the number
  is never quotable without its caveat.

Four tests cover this, including one asserting that 0.0 and `None` stay distinguishable:
an expert who disagrees with everything is a measurement, and no expert at all is not.

A future contributor cannot make this README claim expert validation by editing data
alone. They would have to delete a test whose docstring explains why it exists.

## D-040 — Jurisdiction precedence is applied by demotion, never by filtering

Two of the three citation-eval failures were California supervision questions answered
from NWCG PMS 505 rather than from the CISRM. The correct pages were not missing: they
sat at ranks 6 and 7, below national-standard passages that scored higher lexically. BM25
has no concept of which document governs, so it ranks on wording.

Three corrections were possible.

**A topic classifier** — "prefer the CISRM for supervision questions" — needs to decide
what a supervision question is. That decision would have been fitted to 21 labelled
questions, and one of them (`q-atgs-multiple-fires`) is a supervision question genuinely
governed by PMS 505. Rejected: it has knobs, and the knobs would have been set by the
test set.

**A filter** dropping the yielding source outright. Rejected on safety. A filter can
remove the only document that answers a question, and the failure is silent — the user
sees a confident answer from the wrong place, or no answer at all.

**A stable demotion**, which is what shipped. The yielding source keeps its relative order
and moves below the governing source. Nothing is dropped. The worst case is that a
correctly-governed passage loses a rank; it cannot lose the answer. Tests assert the
reorder never drops, never invents, and never disturbs order within a source.

The rule has no tunable parameter at all — one jurisdiction statement, on or off — which
is the main reason to believe the measured improvement is not an artefact of choosing the
intervention after seeing the failures. It also improves the dense and hybrid retrievers,
and a correction fitted to BM25's particular failures would not carry across three rankers.

Measured over 21 questions at the default retrieval limit:

| | off | on |
|---|---|---|
| page@1 | 66.7% | 81.0% |
| page@5 | 90.5% | 100% |
| MRR | 0.773 | 0.873 |
| wrong document | 23.8% | 0% |

Two caveats live in the config rather than only here. The rule's provenance is an
instruction citing *DATA_SPEC v0.2 §9*, a document absent from this repository, so
`verified_against_document` is false and a test holds it there. And the one federally
governed question is unaffected at limit 10 but drops two ranks from limit 15 upward,
because only then do CISRM chunks enter its pool — recorded so a maintainer raising the
limit knows where the change came from.

Finding this exposed a second defect worth naming: the citation eval called the raw
indexes directly instead of going through `SopRetriever`, so it measured a path the
service does not take and was structurally blind to anything applied above the index. An
eval that does not exercise the shipped code path is measuring a different program.

## D-041 — The image is proven in CI, and the local check is not retired

`scripts/verify_container_contract.py` ends by printing what it could not check: the base
image, `pip` on `python:3.12-slim`, the non-root user's permissions, the runtime sandbox.
`.github/workflows/ci.yml` covers exactly those four on a hosted runner that already has
Docker, so the build is proven without installing a daemon on a development machine.

The CI job deliberately does a few things the easy version would not. It runs the
container with the same flags as `docker-compose.yml` rather than a permissive ad-hoc
container, so the sandbox under test is the one that would be deployed. It waits on the
Dockerfile's own `HEALTHCHECK` via `docker inspect` rather than curling the endpoint, so
the healthcheck is the subject rather than a bystander. It asserts uid 10001 and that that
user can read every configuration file. And it asserts a plan served by the running image
still comes back `PENDING_HUMAN_APPROVAL` — the architecture principle checked against a
container rather than against the source.

**The local script is not retired by this**, and that is the decision rather than an
oversight. The `__file__`-relative path bug would have passed a green container build: the
image builds, starts, and answers its healthcheck, because the bug only appears when the
package is installed somewhere other than its checkout. The local script catches packaging
mistakes in seconds and runs where no daemon exists. The two catch different things.

Writing the workflow also surfaced a portability bug in the local script: `run()` invoked
`uv` directly, and `subprocess.run` raises `FileNotFoundError` rather than returning
non-zero when a binary is absent, so the script would have crashed on any machine without
`uv` instead of taking its own fallback path. It now falls back to the venv's `pip`.

At the time of writing the workflow has never run: this checkout has no git remote. The
README says so, and says it in the place where a reader would otherwise assume a green
build.

## D-042 — CI found a dependency that every local run had hidden

`scripts/verify_container_contract.py` shells out to `python -m build`. Nothing declared
`build` as a dependency. It passed on every local run for days because the development
venv happened to have it installed, and failed on the first clean environment that ever
ran it:

    [1/6] building the wheel
      FAIL  wheel builds
    /opt/hostedtoolcache/Python/3.12.14/x64/bin/python: No module named build

This is the third instance of the same class in this repository — `numpy` and `pypdf` were
undeclared before it, and a clean clone failed at import. The pattern is worth naming: a
dependency introduced by a *script* rather than by the package is invisible to everyone
who already has it, and the author always does. The only reliable detector is an
environment that has never been used for development, which is one of the things CI is
for and which no amount of local discipline substitutes for.

Declared in the `dev` extra, with a comment saying which script needs it, so removing the
script later removes the reason rather than leaving an orphan.

## D-043 — The green build changes what the README may claim

The container section previously said the image "has never been built" and that the
workflow "has never run". Both were true when written and both are now false. Run
[36069363450](https://github.com/Frogman2745/tankerline/actions/runs/36069363450) builds
the image, runs it under the compose security settings, waits on the Dockerfile's own
`HEALTHCHECK`, asserts uid 10001 and six readable config files, serves a plan
(`5 assignments, approval PENDING_HUMAN_APPROVAL`), and confirms the read-only root
filesystem.

The section now reports that, with the log line that evidences each claim, because a
README that understates is no more honest than one that overstates — it is simply stale in
the safer direction, and a reader cannot tell which kind of stale they are reading.

**What did not change is the local check.** `verify_container_contract.py` stays, because
the `__file__`-relative path bug would have passed a green build: the image builds, starts
and answers its healthcheck regardless, since that bug only appears once the package is
installed away from its checkout. CI proved the converse in the same run by catching the
undeclared `build` dependency that local runs had hidden. Each finds what the other
cannot.

---

## D-044 — An IPv6 visitor is a /64, not an address

**Decision.** The per-client limits key an IPv6 caller by the /64 network that holds its
address. An IPv4 address written in IPv6 form (`::ffff:198.51.100.9`) is keyed as the IPv4
address.

**Alternatives.** One budget per address, as shipped; a wider prefix such as /56 or /48.

**Why.** A /64 is the smallest network a provider assigns, so one home or one phone holds
all of it. Per address, one person could use ten of their own addresses at 60 requests a
minute each and fill the shared 600, which is the lockout the global ceiling exists to
prevent. A wider prefix would close more of that, but providers assign /56 and /48 networks
to whole buildings and businesses as well as to single subscribers, and it would put
unrelated neighbours in one budget.

**Cost.** A caller whose provider assigns a /56 or a /48 can still rotate through 256 or
65,536 networks, as can anyone with many IPv4 addresses. The global ceiling caps the CPU
such a caller can use, but filling it still locks everyone else out until the minute rolls. Closing it would need a reputation or challenge system, which a
single-process demo does not have.


---

## D-045 — A dispatcher message is at most 2,000 characters

**Decision.** `/api/parse` and `/api/plan` refuse a longer message with a 422, and the page's
text box stops at the same length.

**Alternatives.** No limit beyond the 64 KiB body; a tighter one such as 500.

**Why.** The two patterns that took cubic time are fixed, but others still take time in
proportion to the square of the message. At 2,000 characters the slowest message found took
under 10 ms. At 64 KiB a square is large enough to stall the single event loop again, and a
pattern added later could bring back worse. 2,000 is many times longer than any instruction in
the evaluation set, so a real dispatcher should not meet it.

**Cost.** A caller sending a long written briefing through the API must split it.

---

## D-046 — An SOP question is at most 300 characters

**Decision.** `/api/sop/search` refuses a longer question with a 422, and the page's search box
stops at the same length.

**Alternatives.** The 2,000 characters of D-045; scoring each distinct word once; running the
search in a thread.

**Why.** The search runs inside the single event loop, and its time grows in step with the
question. On the real corpus of 1,189 passages the slowest question found took about 34 ms at
300 characters, 190 ms at 2,000 and 1.5 s at 16,000. The longest question in the evaluation set
is 87 characters. Scoring distinct words once would help repeated words only, and a thread would
not free the interpreter lock.

**Cost.** Someone who pastes a paragraph must cut it down to the question.

---

## D-047 — The API plans generated boards only

**Decision.** `/api/plan` and `/api/parse` take a `seed` and no longer accept a `scenario`. A
refused request gets at most five problems back and none of its own input.

**Alternatives.** Bounding every field and list of a supplied scenario; refusing it inside the
route; allowing it only with a token.

**Why.** The planner's cost depends on combinations of values in a scenario: reload time against
the window, aircraft against sites, supervisors against incidents. Bounding each field would
still leave combinations nobody had thought of. Refusing it inside the route is too late, because
the framework has already validated the whole board: tested, that still took 1.8 s and sent 21 MB
back. The page has never sent a scenario.

**Cost.** A caller cannot plan their own board over HTTP. The library still can:
`run_allocation` takes any scenario. If the API ever needs to again, it should be behind a token
and with limits on the whole board, not on fields one at a time.

---

## D-048 — Move to the December 2026 edition of PMS 505

**Decision.** The federal supervision standard is pinned to its December 2026 edition, as
`NWCG_PMS_505_2026`. The December 2025 edition is no longer used.

**Alternatives.** Building without the documents, which turns the SOP lookup off; hosting a copy
of the old edition.

**Why.** NWCG replaced the file at the same address on 2026-12-09, so the checksum refused it and
no new image could be built. The two editions were compared word for word. The changes are
editorial, except that the section on Firewatch helicopters is gone, which moves everything after
p.66 back by one page. The cited passages on pp. 41 and 42 are unchanged apart from punctuation
and capitals, and the multiple-start guidance moved from p.99 to p.98. The new text adds no wind
limit by aircraft category and no dispatch distance for supervision aircraft, so the two "searched
in full, none found" notes still hold. Every rule the planner enforces cites the CISRM, which has
not changed. With the default search the
citation evaluation scores the same as before; the hybrid and dense figures moved slightly and
were updated.

A test now checks what each cited PMS 505 page says. The old one checked only that the page
existed, and would have passed with p.99 wrong.

**Cost.** The address always serves the latest edition, so this will happen again. The comparison
was made by an AI assistant; an SME spot-check of pp. 41, 42 and 98 is still pending.

---

## D-049 — A request body has five seconds to arrive

**Decision.** The guard gives a caller five seconds to send the whole body, then answers 408 and
closes the connection. `TANKERLINE_MAX_BODY_SECONDS` changes it.

**Alternatives.** No limit, trusting the proxy; a limit on each pause; a cap on how many
unfinished requests one client may have.

**Why.** Fly passes the machine at most 40 requests at once, so requests that never finish take
places from everyone else. A limit on each pause would let one byte every few seconds hold a
place for ever. Every body the page sends is under 3 KB, so five seconds is ample on a poor
connection.

**Cost.** A burst can still take places for up to five seconds, and the per-client rate allows
one address 60 a minute. A cap per client would close that and needs state the guard does not
keep today. How much of a slow body Fly's proxy absorbs by itself has not been measured.
A caller who never finishes the request headers is not covered: the web server waits for
those before this code runs. Fly's proxy reads the headers itself, so such a request should not
reach the machine, but run without a proxy the service would wait.
