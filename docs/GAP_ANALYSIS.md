# Gap analysis — code vs `docs/DATA_SPEC.md` v0.2

Reproduce the mechanical half with:

```bash
python scripts/check_data_spec.py
```

That script enumerates every field and enum value the spec declares and asks the models
whether it exists, so the field-level verdicts below are counted rather than eyeballed.
The semantic verdicts — does the code mean what the sentence means — are judged, and each
names the `file:line` it was judged from.

---

## Summary

CISRM conflicts first, as requested.

| # | Spec item | Verdict |
|---|---|---|
| **C1** | §5 SEAT daylight and the daylight cutoff | **FIXED 2026-09-24** — wheels-down is now the bound; see the regression it caused |
| **C2** | §5 Requirement states | **RESOLVED 2026-09-24** — `UNKNOWN` added, unsupported waiver removed |
| **C3** | §5 `FEDERAL` profile | **CORRECTED** — my original claim was wrong; see below. Refusal message improved |
| C4 | §5 Supervision resource `current_status` | **PARTIAL** — present as `resource_status` |
| **ND** | No Divert: reserved vs cleared to fly | **FIXED 2026-09-26** — `HeldAircraft` is the third state; shortfall via `UnmetDemand`, reason via `ActionItem`, no second coverage concept. 22 of 120 scenarios recovered, 60 fire-coverages |
| **W** | Hard-constraint table: wind | **RESOLVED 2026-09-24** — was MISSING, now modelled in both engines |
| **W2** | Wind: gusts, forecast trend, terrain exposure | **NO DATA HELD** — a value under the limit means "not refused", never "feasible"; marginal band proposed, not implemented |
| 1 | §1 Scenario fields | MATCHES — 11/11 |
| 2 | §2 Aircraft fields | MATCHES — 33/33 |
| 2b | §2 Enums (category, status, delivery, mission) | MATCHES — 38/38 values |
| 2c | §2 Airtanker ICS type bands (CISRM p.91) | MATCHES |
| 3 | §3 Site fields | MATCHES — 18/18 |
| 3b | §3 Site types | MATCHES — 13/13 |
| 3c | §3 Site-routing rules 1–8 | MATCHES |
| 4 | §4 Incident fields | MATCHES — 18/18 |
| 5 | §5 Supervision rule table, all ten severities | MATCHES — 10/10 |
| 5b | §5 Low-light band, both sunrise **and** sunset | MATCHES |
| 5c | §5 Chart does not apply to night ops | MATCHES |
| 6 | §6 Closest-resource baseline, No Divert, two plans | MATCHES |
| 6b | §6 Light times from nearest airtanker base | MATCHES |
| 7 | §7 Provenance, per-field source overrides | MATCHES |
| 9 | §9 Source precedence | **RESOLVED 2026-09-24** — provenance corrected (M5 applied) |
| 10 | §10 Phase 0 minimum | MATCHES |
| 11 | §11 Deferred | MATCHES — all deferred items absent, as intended |
| **F** | Supervision reach model | **REPLACED 2026-09-26** — SME fuel-budget specification; the old `endurance >= out + on_station + back` is deleted and a test stops it returning |
| **N** | Night fuel reserve (14 CFR 91.151) | **HANDLED for airplanes** — explicit 45 min floor; rotorcraft deliberately excluded under 91.151(b) |

No MISSING verdicts. Every field and enum value the spec declares exists in the code.

---

## C1 — SEAT daylight and the daylight cutoff: **CONFLICTS**

v0.2 settles what was previously inferred from a config note. §5:

> | SEAT daylight | SEAT | **On the ground by official sunset + 30 min** | **Hard constraint** (not a supervision rule) |

The code compares the last **drop**, not the landing, and the leg home is not modelled
anywhere:

- `src/tankerline/validation/validate.py:311` — `deadline = light.sunset + grace`
- `src/tankerline/validation/validate.py:455` — `_last_drop` = `first_arrival + cycle * (sorties - 1)`
- `src/tankerline/capacity.py:10-13` — `cycle_time` covers fire→refill→fire, and stops there

The same substitution sits in the check named `RETURN_AFTER_DAYLIGHT_CUTOFF`
(`validate.py:299`), and **that one binds constantly**:

```bash
python scripts/show_return_leg_gap.py
```

826 of 948 late-day assignments finish within an hour of the cutoff; the tightest has
**0.1 minutes** of slack against a **188 nm** return leg, and the validator reports
nothing. The SEAT half is latent only because the daylight cutoff always binds first.

Unchanged from the previous pass except that v0.2 now confirms the reading rather than
leaving it to be inferred — the spec says "on the ground", in bold, and classifies it as a
hard constraint. **Still not fixed**, per instruction. Two SME answers needed:

1. Where does an aircraft recover to — home base, last refill site, or nearest compatible?
2. Does the daylight cutoff govern the last drop or the landing? If the drop, the
   *violation code name* is what is wrong, and only the SEAT rule needs the arithmetic.

## C2 — Requirement states: **RESOLVED 2026-09-24**

§5 declares eight states. The code had five, and only `ORDER_REQUIRED` shared a name.

| Spec state | Code | Where it went |
|---|---|---|
| `NOT_REQUIRED` | `NOT_TRIGGERED` | renamed |
| `RECOMMENDED` | — | lives on `Severity`, not on the status |
| `ORDER_REQUIRED` | `ORDER_REQUIRED` | matches |
| `ORDERED_EN_ROUTE` | — | **derived**, not stored — `supervision.py:263` |
| `OVERHEAD_REQUIRED` | `REQUIRED_ON_SCENE` | renamed |
| `OVERHEAD_PRESENT` | `SATISFIED` | renamed |
| `NONCOMPLIANT` | — | lives on `PlanCompliance`, a plan-level enum |
| `UNKNOWN` | **`UNKNOWN`** | **added** |
| — | ~~`WAIVED_WITH_MITIGATION`~~ | **removed** |

The renames and relocations stay. `ordered_en_route` is derived because combining a
requirement's state with a resource's movement into one persisted enum made the value
ambiguous, and `NONCOMPLIANT` belongs to a plan rather than to one requirement. Both are
recorded decisions, and a reader of both documents needs a glossary rather than a fix.

Two things did change.

**`UNKNOWN` is added.** There was no way to express "this requirement's state could not be
determined", which is a strange gap in a system otherwise careful about unverified data.

**`WAIVED_WITH_MITIGATION` is removed.** It was declared in the enum and produced by
nothing — `grep` found exactly one occurrence, its own definition. No source in this
repository supports it. A waiver state that nothing can justify is a way to make
non-compliance look approved, and its being unreachable made it worse, not better: it
would have been available to the first person who needed a plan to look acceptable.

The related concept is real — PMS 505 p.41 line 1 says deviations "may be authorized by
the agencies through local mitigations" — but a deviation belongs at the plan level, where
`NONCOMPLIANT_EXPLORATORY` already reports it and a reader will see it, not softened at
the requirement level where it reads as a pass.

`tests/test_false_assurance.py` pins both, and asserts no waiver reappears in executable
code while requiring the comment explaining the removal to survive.

## C3 — `FEDERAL` profile: **my original claim was wrong**

I reported that `PolicyProfile.FEDERAL` "can be selected and silently yields an empty
ruleset", and called it the most dangerous finding. **It does not, and it was not.** I also
used enum names that do not exist — the values are `CALIFORNIA_CISRM_2026` and
`FEDERAL_PMS_505_2025`, and the rule file declares the former, not `CALIFORNIA_INTERAGENCY`.

What actually happens, and always did:

```python
>>> RuleSet.load(policy_profile=PolicyProfile.FEDERAL_PMS_505_2025)
ValueError: requested policy profile FEDERAL_PMS_505_2025 but the rule file declares
CALIFORNIA_CISRM_2026; rules are not portable between jurisdictions
```

`run_allocation` propagates it. No federal plan could ever be produced, let alone labelled
compliant. I should have run it before writing it up.

**What was genuinely weak** was the message. "The rule file declares …" reads as a missing
or mismatched file — something a reader would go looking for — rather than as a feature
that does not exist. It is now a typed `ProfileNotImplementedError` naming PMS 505 and
pointing here, and `test_every_declared_profile_either_has_rules_or_refuses` guards the
general case so a profile added to the enum without rules cannot be found in production.

**The real version of this bug existed elsewhere**, and the review prompted finding it:
`supervision_constraints_enabled=False` built no supervision model, so no relaxation could
fire, so the plan was labelled `COMPLIANT` with zero supervision, zero rule evaluations and
zero violations. Both engines now route through a shared `plan_compliance()` in
`solver/context.py`. Unchecked is not clean.

The spec's own TODO is still answerable without the Red Book — **PMS 505 p.41, Table 1,
row 1** states the federal 3+ rule directly. See the proposal at the end.

## C4 — Supervision resource `current_status`: **PARTIAL**

Spec §5 names `current_status`; the model calls it `resource_status`
(`domain/supervision.py:199`). Same type, same meaning. A one-word rename in either
direction, listed only because the mechanical check flags it and a reader of both documents
would trip on it.

---

## §9 Source precedence — **PARTIAL**, and it revises what I was told

I have to correct something. I was instructed that §9 says *"CISRM governs California
supervision questions over NWCG PMS 505"*, and I implemented
`config/source_precedence.yaml` on that basis, recording it honestly as unverified. Now
that the document is here: **§9 does not say that.** It is a seven-level data-provenance
hierarchy:

> 1. Current live dispatch/resource-status data
> 2. Current controlling agency or jurisdictional policy
> 3. Current interagency operational standard
> 4. Aircraft-specific approved specification or load calculation
> 5. Published nominal aircraft specification
> 6. User-provided scenario value
> 7. Explicit model assumption

The retrieval rule is **supported by** this — the CISRM is level 2 (jurisdictional policy)
and PMS 505 is level 3 (interagency standard), so the CISRM outranks it — but §9 is about
which *value* wins when two sources disagree about a field, not about how to rank search
results. Applying it to retrieval is an extension, and a reasonable one, not a quotation.

The measured effect stands (wrong-document rate 23.8% → 0%). What changes is the
provenance record, which should now say "consistent with §9's hierarchy by extension"
rather than "stated by §9". **Recommended, not yet applied** — it is a documentation
change to a rule the instruction said not to alter without approval.

The four "never" clauses of §9 are all honoured:

| §9 clause | Where |
|---|---|
| Never use a home-base record as proof of current availability | `aircraft.py:47` comment; only `AVAILABLE_AT_BASE` uses `home_base_id` |
| Never replace `effective_payload_gallons` with nominal when a load calculation exists | `payload_basis` enum, `capacity.py` |
| Never silently substitute a model assumption | `assumption_flags`, `todo_sme` markers, `scripts/todo_sme.py` |
| Never cite an UNVERIFIED source as authoritative | `catalog.unverified_among()`, surfaced in every `AuditRecord` |

---

## NWCG PMS 505 quotes, for spot-checking

Requested: the governing sentence from pp. 41, 42, 99 for each rule PMS 505 supports.
Extracted from the pinned PDF (sha256 `9990e8f8…3b17caf`), printed pages, running headers
stripped.

> **Edition note, 2026-12-25.** These quotes and the federal rule-set proposal below come from the
> December 2025 edition. The December 2026 edition replaced it (D-048, source id
> `NWCG_PMS_505_2026`, profile `FEDERAL_PMS_505_2026`). Pages 41 and 42 say the same apart from
> punctuation and capitals, and p.99 below is now p.98.

**p.42 — the definitions the whole severity→mechanism mapping rests on:**

> "**Required** — Aerial supervisory resource(s) shall be over the incident when specified
> air tactical operations are being conducted. Required aerial supervision resources shall
> be on scene before dispatching tactical resources (for example, helicopters, airtankers,
> water scoopers) during periods of marginal weather, poor visibility, or turbulence."

> "**Ordered** — Aerial supervisors shall be ordered by the unit maintaining operational
> control (for example, operations may be continued while the Aerial Supervisor is on the
> way to the incident, or if the resource is not available and assigned resource is
> notified)."

> "**Assigned** — Tactical resource allocated to an incident. The resource may be flying on
> the way to and from, or on hold at assigned airport or helibase."

> "**NA** — Not authorized or applicable to the level of supervision required for the
> mission or resource."

This is the primary-source warrant for D-004's severity mapping: *Required* becomes a hard
CP-SAT constraint because the resource shall **be over** the incident; *Ordered* becomes an
action item that never causes infeasibility because "operations may be continued while the
Aerial Supervisor is on the way."

**p.42 — night operations:**

> "Aerial supervision personnel and equipment may be used during night flying operations
> when approved by the agency having operational control."

Consistent with excluding the CISRM chart under `night_ops_authorized` (CISRM p.90
footnote): the chart does not apply, but supervision is not forbidden.

**p.41 — Table 1, the federal chart.** Rows bearing on rules this repository encodes:

> "Three or more manned aircraft over an incident, or when mixed type and kind of aircraft
> are over the incident working at the same time — **Ordered**"

> "Airtanker not IA Rated / MAFFS / VLAT — HLCO: NA, ASM/LPIL: **Required**, ATGS: NA"

> "Level 2 SEAT or single-engine scooper operating on an incident with more than one other
> tactical aircraft on scene — **Required if no ATGS** / **Required if no ASM or LPIL**"

> "Foreign government aircraft — **Required if no ATGS** / **Required if no ASM or LPIL**"

> "Congested area flight operations — HLCO: Ordered, ASM/LPIL: Ordered, ATGS: **Required**"

> "Periods of marginal weather, poor visibility, or turbulence — **Required if no ATGS,
> ASM, or LPIL** / **Required** / **Required**"

> "Deviations from this table may be authorized by the agencies through local mitigations."

Two things worth your eye. The MAFFS/VLAT row lists ATGS as **NA** — an ATGS cannot satisfy
it, only ASM/LPIL — which agrees with the CISRM encoding (`LEAD/ASM` + endorsement) and
would be a real bug if anyone ever "simplified" that rule to include ATGS. And the federal
chart makes congested-area and marginal-weather **Required**, where the California chart
makes them **Ordered**; the code follows California, which is correct for the shipped
profile but is a genuine divergence if a `FEDERAL` profile is ever enabled.

"Required if no ATGS" / "Required if no ASM or LPIL" is exactly the `any_of` construction —
either role satisfies — which is what §5 says and what `RequirementGroup` implements.

**p.99 — ATGS during multiple fire starts:**

> "An ATGS may be activated during multiple fire starts and are likely to assist with: Fire
> Detection … Incident Priorities Are Based on the Following: Threat to life and property;
> Ownership; Fire behavior — current and expected spread; Environmental sensitivity;
> Political considerations; Potential resource loss."

This supports the catalog's `atgs_multiple_fire_responsibilities`. It also bears on the
objective: the model carries **one** scalar `value_at_risk_score`, where p.99 names six
priority factors. Collapsing six into one is a modelling choice nobody has reviewed, and it
is not flagged as an assumption anywhere. Worth a `TODO(SME)`.

---

## Proposed migration — **not implemented, awaiting approval**

Ordered by what is wrong today rather than by effort.

**M1 — Model the return leg (C1).** The only live defect. Root cause is single: no concept
of an aircraft going home, so every time-of-day limit is enforced against the last drop.
Touches `capacity.py` (window end must bound last drop + return leg),
`validation/recompute.py` independently, and both violation checks. Blocked on the two SME
answers above. Expect late-day sortie counts to fall; that is the correction working.

**M2 — Reconcile the requirement-state vocabulary (C2).** Either rename the code's states
to the spec's, or amend the spec to the code's and record why. Add `UNKNOWN`, which has no
home today. Decide whether `WAIVED_WITH_MITIGATION` is sanctioned — PMS 505 p.41 line 1
supports the concept, but a waiver state that nobody specified is worth an explicit
decision. Mechanical either way; the decision is which document moves.

**M3 — Make `PolicyProfile.FEDERAL` refuse rather than return nothing (C3).** Smallest fix
here and the one with the worst failure mode. Either load federal rules from PMS 505 p.41 —
now quotable, so no longer blocked on the Red Book — or raise on selection. A profile that
silently yields an empty ruleset produces a plan with no supervision at all and calls it
compliant.

**M4 — Rename `resource_status` → `current_status` (C4).** Trivial.

**M5 — Correct the precedence provenance (§9).** Documentation only: change
`stated_by: SME_INSTRUCTION` / `spec_reference` to record that §9 supports the rule by
extension rather than stating it, and flip `verified_against_document` to reflect what the
document actually contains. Recommended now that the document is in the repository.

**M6 — Flag the single `value_at_risk_score` as an assumption.** PMS 505 p.99 names six
priority factors; the model has one scalar and no assumption flag on it.

### Ordering

M3, M4 and M5 are independent and safe. M2 needs a decision, not investigation. M1 needs
the two SME answers and should land before any expert replay case is scored — a SEAT timing
change alters plans near the daylight boundary, and a disagreement caused by C1 would be
mistaken for a disagreement about judgment.

---

## Proposal: the `FEDERAL_PMS_505_2025` rule set — **not implemented**

Everything below is quoted from **NWCG PMS 505, printed p.41, Table 1** (and p.42 for the
definitions), extracted from the pinned PDF `9990e8f8…3b17caf`. Nothing here is inferred.
The table's three columns are HLCO, ASM/LPIL and ATGS.

Table 1's own header carries a caveat that belongs in the config, not in a footnote:

> "Deviations from this table may be authorized by the agencies through local mitigations."

### The rows, as quoted

| # | Quoted situation | HLCO | ASM/LPIL | ATGS |
|---|---|---|---|---|
| F1 | "Three or more manned aircraft over an incident, or when mixed type and kind of aircraft are over the incident working at the same time" | Ordered if no ATGS *(and only helicopters)* | Ordered if no ATGS *(and only fixed wing)* | **Ordered** |
| F2 | "If manned and unmanned aircraft are operating within the same working area (WA) or area of operation (AO). If only UAS, no aerial supervision is required." | Ordered if no ATGS and only helicopters | Ordered if no ATGS and only fixed wing | **Ordered** |
| F3 | "Fixed-wing low-level operations in low light conditions" | NA | Required if no ATGS | **Required if no ASM or LPIL** |
| F4 | "Airtanker not IA Rated/ MAFFS/VLAT" | NA | **Required** | NA |
| F5 | "Muti-engine amphibious water scooping aircraft not IA carded" *(sic)* | NA | Required if no ATGS | Required if no ASM or LPIL |
| F6 | "Level 2 SEAT or single-engine scooper operating on an incident with more than one other tactical aircraft on scene" | NA | Required if no ATGS | Required if no ASM or LPIL |
| F7 | "Foreign government aircraft" | NA | Required if no ATGS | Required if no ASM or LPIL |
| F8 | "Congested area flight operations" | Ordered | Ordered | **Required** |
| F9 | "Periods of marginal weather, poor visibility, or turbulence" | Required if no ATGS, ASM, or LPIL | **Required** | **Required** |

### How each maps to the existing representation

The severity mapping is already warranted by p.42, quoted in full earlier: *Required* means
the resource "shall be over the incident", so it becomes a hard CP-SAT constraint;
*Ordered* means "operations may be continued while the Aerial Supervisor is on the way", so
it becomes an action item that never causes infeasibility. `NA` means "not authorized or
applicable" — which is **not** the same as "absent", and the current `RequirementGroup`
cannot express it.

"Required if no ATGS" / "Required if no ASM or LPIL" is the `any_of` construction the
California rules already use: either role satisfies.

### Where the federal set genuinely differs from California, and why it cannot be a copy

Three differences make this a separate rule set rather than a parameter change:

1. **Congested area (F8): federal is `Required` for ATGS; California is `ORDER_REQUIRED`
   with ATGS as a permitted fallback.** Applying California's fallback federally would
   downgrade a hard requirement to an action item — a policy error in the dangerous
   direction, and the reason `RuleSet.load` refuses rather than approximating.
2. **Marginal weather (F9): federal is `Required` on two of three columns; California
   orders it.** Same shape of error.
3. **F4 lists ATGS as `NA`.** An ATGS cannot satisfy the MAFFS/VLAT row at all. The
   California encoding already gets this right (`LEAD/ASM` + endorsement), and it would be
   a real bug if anyone "simplified" that rule to include ATGS.

Two rows have no California equivalent and would need new triggers: **F2** (manned/unmanned
in the same working area — there is no UAS concept in the model at all) and **F5**
(multi-engine amphibious scooper not IA carded — `WATER_SCOOPER` is an enum value that
Phase 0 explicitly does not model).

### What implementing it would require

- A second rules file, `config/supervision_rules_federal.yaml`, declaring
  `policy_profile: FEDERAL_PMS_505_2025`. The loader already keys on that, so no loader
  change is needed beyond removing the refusal.
- An `NA` concept in `RequirementGroup`, distinguishing "this role cannot satisfy this
  rule" from "this role is not listed". Today's representation conflates them.
- UAS presence on `Incident` for F2, and scooper modelling for F5 — or both rows marked
  explicitly unimplemented rather than silently omitted, which is the same trap as before.
- Rule-coverage tests proving each federal row fires, on the same standard as the
  California ten. A federal rule that never fires would leave the profile looking
  implemented while being partly inert.

**Recommendation:** do not enable the profile until every row above either fires in the
corpus or is explicitly marked unimplemented. A partially-populated ruleset is the same
false assurance as an empty one, just harder to notice.

---

## `CA_LOW_LIGHT_MULTI_ENGINE` fires 0 times, and the reason is now fully traced

**Closed as an open question 2026-09-26.** This section previously said the cause of a
45-minute floor on first drops "is not understood" and pointed at a
`KNOWN_UNREACHABLE` list and a `test_the_unreachable_list_does_not_grow` guard. Both the
mystery and those names are gone: the cause was found by tracing, the SME answered the
operational question behind it, and the list is now `RARE_IN_PRACTICE` with a guard that
requires a written SME-sourced reason per entry. The old text is replaced rather than
appended to, because a solved problem described as open is worse than no entry.

**What the 45-minute floor was.** The synthetic generator set start-up to sunrise + 30
through a hardcoded constant in `generator/synthetic.py`, invisible to
`scripts/todo_sme.py`. `capacity.py` departs at `max(available_at, start_up)`, so the
earliest possible drop was start-up + mobilization — after the band had already closed. It
was unreachable by construction, by about 15 minutes, and the step-by-step trace is what
found it. Nothing about `first_arrival` was wrong.

**Why it is still 0, and why that is now a finding rather than a defect.** The SME answered
both halves:

```
sunrise 06:45   start-up 08:00   cutoff 19:00   sunset 19:20
low-light band  +/- 30 min  (CA_CISRM_2026 p.89-90, SOURCED)
  sunrise half  06:45 .. 07:15   start-up is "usually around 8am" (SME 2026-09-25), so
                                 nothing is airborne inside it. Asked whether start-up can
                                 precede sunrise: "no it usually doesnt". Asked whether
                                 multi-engine tankers fly dawn IA in that half hour:
                                 "usually dont but depends".
  sunset  half  18:50 .. 19:50   the cutoff is 19:00, so the legal-and-in-band slice is
                                 18:50 .. 19:00 -- TEN MINUTES -- and a last drop must
                                 precede wheels-down by a full return leg, 15 to 30 min for
                                 a multi-engine at corpus distances. No legal drop can land
                                 in it at ANY distance.
```

**The one thing still open is a placeholder blocking a sourced rule.**
`synthetic_light_times.cutoff_minutes_from_sunset` is -20, a `MODEL_ASSUMPTION` with
`todo_sme` set, while the 30-minute band is cited to the CISRM. A cutoff nearer sunset makes
the rule reachable immediately. Asked in [SME_QUEUE.md](SME_QUEUE.md); the corpus is
deliberately **not** widened to force the rule to fire.

---

## Supervision reach: replaced by the SME fuel-budget model, 2026-09-26

The model that stood here for three days was
`endurance - reserve >= outbound + on_station + return`, with all three terms keyed by
**role** and all three `MODEL_ASSUMPTION`. The SME supplied a specification that replaces it
outright, and three things were wrong with the old form:

1. **Endurance was keyed to the role, not the airframe.** An OV-10 flying as an ASM did not
   get OV-10 endurance. The specification is explicit: "An OV-10 operating as an ASM retains
   its OV-10 platform endurance."
2. **The outbound leg was charged twice.** That assumes the aircraft returns where it
   started. The real second leg is incident to a compatible **fueling** location, which may
   be neither the origin nor the home base.
3. **Every term was invented.** Two are now published figures.

The single authoritative calculation, as specified:

```
available_on_scene_minutes = gross_endurance_minutes_before_reserve
                           - fuel_reserve_minutes
                           - outbound_flight_minutes
                           - incident_to_suitable_fuel_minutes

fuel_feasible = available_on_scene_minutes >= minimum_useful_on_scene_minutes
```

`tests/test_supervision_reach.py::test_the_fuel_budget_is_the_only_reach_model` fails if a
second reach model reappears, and enforces that the old vocabulary is absent from `src/`
entirely — including from comments, so a reader grepping for it finds nothing.

**It is markedly less restrictive, and that is the correction rather than a side effect.**
Charging the outbound leg twice over-stated the fuel a distant supervisor needs whenever
something closer could refuel it. One visible consequence: seed 1 was the pinned infeasible
scenario for the API tests and is now solvable; seed 49 is the only infeasible scenario in
0..199. Supervision scarcity is what makes a scenario unanswerable, and there is less of it.

### What is verified, and what is borrowed

| Figure | Value | Evidence |
|---|---|---|
| OV-10A gross endurance | 330 min | `CAL_FIRE_PUBLISHED_SPECIFICATION` — **SME-supplied, spot-check pending** |
| OV-10D gross endurance | 240 min | `CAL_FIRE_PUBLISHED_SPECIFICATION` — **SME-supplied, spot-check pending** |
| Unknown OV-10 subtype | 240 min | `CONSERVATIVE_OV10_SUBTYPE_DEFAULT` — the lower of the two, in the safe direction |
| Fuel reserve, day | 30 min | `FAA_14_CFR_91_151_DAY_VFR` — verified against eCFR |
| Fuel reserve, night, airplane | 45 min | `FAA_14_CFR_91_151_NIGHT_VFR` — verified against eCFR |
| Minimum useful on scene | 60 min | `MODEL_ASSUMPTION`, `todo_sme` |
| LEAD / ASM / ATGS / ATCO / HLCO endurance | inherited | `UNVERIFIED_CATEGORY_ASSUMPTION`, and `UNVERIFIED_UNLESS_PLATFORM_IS_OV10` for ASM |

The catalog record for the OV-10 page is **UNVERIFIED**, not VERIFIED. A figure is not
verified because a knowledgeable person quoted it from a web page; promoting it needs someone
to read the page and record who and when. Every reach decision carries an `endurance_basis`
naming which figure it used and how well established it is, and `describe` prints it — a
borrowed number is visible where it is relied on rather than buried in configuration.

### The interview is kept and may not be used

A 2020 FAA podcast records CAL FIRE's Tactical Air Operations Division Chief describing an
OV-10 mission as roughly four to five hours on one tank. That **corroborates** 240–330
minutes from an independent kind of source, which is worth more than the number alone — so it
is recorded rather than discarded. It is also exactly the kind of quote that becomes a
parameter if nothing stops it: "four to five hours" is a range, not a limit, and a budget
built on its upper end would authorise a sortie the aircraft cannot finish.

So `SourceRecord` carries `use_as_aircraft_specification`, a **field rather than a note**,
because a note cannot be tested. `test_no_interview_sourced_value_is_used_as_a_specification`
walks every parameter and fails if any draws its value from a record where that is false, and
a companion test proves the walk catches a planted violation.

---

## Night fuel reserve: handled for airplanes, by an explicit floor

**The tripwire the SME asked for fired on the change that created it**, which is worth
recording because it is what the tripwire is for.

The old reserve was 45 minutes for every airplane role. That met the night minimum **by
coincidence, not by rule** — nothing in the model varied the reserve by day or night. The SME
specification then set the reserve to its correct day figure of **30**, and the corpus
contains night-authorised incidents, so that correction put every night scenario below the
night floor with nothing to catch it.

The fix is a floor rather than a wrong day value left in place on purpose:
`supervision_fuel_reserve_minutes(night=..., wing=...)` returns 30 by day and at least 45 at
night **for fixed wing only**.

**What the regulation says**, from eCFR, Title 14 current as of 2026-09-24:

| 14 CFR 91.151 | Aircraft | Condition | Reserve |
|---|---|---|---|
| (a)(1) | airplane | day VFR | **30 min** |
| (a)(2) | airplane | night VFR | **45 min** |
| (b) | rotorcraft | VFR, **no day/night distinction** | **20 min** |

**HLCO is a rotorcraft, and "night means 45" would be wrong for it.** A helicopter
coordinator falls under 91.151(b): 20 minutes, with no night increase at all. Applying the
airplane night floor to a rotorcraft would be inventing a rule, so the night branch is gated
on `WingType.FIXED_WING` and a test asserts the rotor case stays at the day figure. The
rotorcraft 20-minute figure is **not** separately modelled — the corpus generates no HLCO, so
there is nothing to apply it to, and that is a corpus gap rather than a silent omission.

**PART 91 IS A SANITY FLOOR, NOT THE GOVERNING AUTHORITY.** Most CAL FIRE flying is **public
aircraft operations**, where agency policy governs and typically exceeds the federal minima.
These citations exist so a configured reserve can be checked for absurdity — a 22-minute
airplane reserve is below any plausible floor and should never have been in a sweep band. They
are not a claim that 30 or 45 minutes is the applicable rule for a CAL FIRE OV-10. The open
question is how far above the federal floor agency policy sits, and it is in
[SME_QUEUE.md](SME_QUEUE.md).

**Delivery aircraft still have no fuel model at all.** `capacity.py` and
`validation/recompute.py` contain no reserve term; a delivery aircraft is bounded by the
wheels-down cutoff and by crew duty. A modelling decision rather than an oversight, and an
asymmetry worth stating: fuel limits supervision reach and nothing else.

---

## Wind: a value under the limit means "not refused", not "feasible"

**No parameter changed here.** The 35 kt multi-engine limit stands. What follows is a
statement of what the check cannot see, because the check reads as more than it is.

`Incident` holds exactly one wind field: `sustained_wind_knots`, a single scalar, and
`domain/incident.py` notes that `None` means NOT REPORTED rather than calm. The test is
`sustained > limit -> refuse`. That is the whole of it.

**What the model holds no data for at all:**

| Absent | Why it matters |
|---|---|
| **Gusts** | 28 kt sustained gusting 45 is a different mission from steady 28, and the model cannot tell them apart. There is no gust field anywhere in the schema |
| **Forecast trend** | Wind building through the afternoon versus easing is the difference between launching and holding. Every scenario is a single instant with no direction of travel |
| **Terrain exposure** | The same 30 kt is routine over flat ground and unflyable in a narrow drainage with rotor and shear. The model has no terrain at all — `geo.py` states that Phase 0 models no terrain, no airspace and no TFRs |
| **A pilot's judgment** | The reason a marginal mission does not launch is often that the pilot in command declines it, and nothing in this model represents refusal |

So a plan that passes the wind check has established **one** thing: no reported sustained
figure exceeded a category limit that is itself unsourced — no published category-wide
sustained-wind limit was found in either primary source. It has not established that the
mission is flyable.

### Proposed, NOT implemented: a marginal band

A band below the limit where an assignment is **flagged for pilot confirmation** rather than
silently approved. Sketch, for a decision rather than for merging:

```
sustained < limit - band        -> approved as now
limit - band <= sustained < limit -> ASSIGNED, and carries a
                                     WIND_MARGINAL_REQUIRES_PILOT_CONFIRMATION action item
sustained >= limit              -> refused as now
```

It would reuse the mechanism already built for `ORDER_REQUIRED` supervision rules: an action
item attached to the plan that never causes infeasibility, because "operations may be
continued while the resource is on the way" and the same logic applies to a mission a pilot
has not yet accepted. Nothing about the solver's feasibility model would change.

**Three reasons it is not implemented.** The band width would be a new invented parameter, and
this model has just finished removing several. It would be the first thing in the model that
asks a human to confirm rather than telling them what is legal, which is a product decision
rather than an engineering one. And **lowering the limit instead would be the wrong fix** — it
would hide the problem by refusing marginal missions outright, which loses exactly the
information a dispatcher needs, and would read as a sourced tightening when it is neither.

> **For the SME: is there a band below the limit where the answer is "ask the pilot" rather
> than yes or no, and how wide is it? And is gusting or a building trend the thing that
> actually decides a marginal launch, rather than the sustained figure the model has?**

---

## No Divert: one field where two are needed — **FIXED 2026-09-26**

Found 2026-09-26 by a question from the SME. The prediction was that a protected aircraft
would keep contributing capacity while its required supervision was missing. It does not. The
real behaviour is worse, and in a different direction.

**The mechanism.** `Divertibility.NO_DIVERT` plus `Incident.no_divert_aircraft_ids` is read in
one place, `solver/model.py:88-102`, which pins:

```python
if i == incident.incident_id:
    model.Add(var == 1)  # <- asserts the aircraft IS DELIVERING
else:
    model.Add(var == 0)
```

`var == 1` is not "this aircraft may not be taken away". It is "this aircraft is flying this
mission". Those are two different states and the model has one field for both — exactly the
distinction between **reserved for this fire** and **cleared to fly the mission**.

**What it does.** When the pinned assignment raises a hard supervision requirement that cannot
be met, the requirement is unsatisfiable and the pin is immovable, so the entire scenario
returns INFEASIBLE. Not "the aircraft is held". Not "this fire is uncovered". *No lawful plan
for any fire on the board.*

Reproduced on the narrowest case — seed 118's `SYN-AC-004`, a foreign-government multi-engine
tanker under IC No Divert on `SYN-INC-02`, reduced to that one incident and that one aircraft:

```
--- supervision available ---   OPTIMAL,  SYN-AC-004 -> SYN-INC-02: 3 sorties, 12,000 gal
--- NO supervision        ---   INFEASIBLE, zero assignments
    "SYN-INC-02: rule CA_FOREIGN_GOVERNMENT requires LEAD/ATCO/ASM/ATGS overhead,
     and no reachable supervision resource can provide it"
```

### How often this matters

Measured over the 120-scenario corpus, removing only the supervisors able to reach the
protected aircraft's own incident:

| | |
|---|---:|
| Scenarios with a No Divert aircraft | 120 of 120 |
| …whose own incident raises a **hard** supervision rule | **43** |
| …where losing that supervisor kills the **whole board** | **22** |
| Fire-coverages lost to the interaction | **60** |
| Worst single case | 5 fires covered, all 5 lost |

**Read the first row as a generator artifact, not a finding.** `_commit_aircraft` always
creates one protected and one divertible aircraft, so 120 of 120 says nothing about how often
an IC declares No Divert in practice. The conditional number is the real one: **given a
protected aircraft whose incident needs supervision, half the time losing that supervisor
costs every other fire on the board.** The rules involved are `CA_VLAT`, `CA_MAFFS` and
`CA_REQUESTED` — a VLAT or MAFFS being the protected aircraft is not a contrived combination,
since both raise a hard requirement whenever they are assigned at all.

### The fix

`HeldAircraft` is the third state: **committed to the incident, contributing nothing, awaiting
supervision.** The commitment became `flying + held == 1` — the aircraft is on this incident
either way and available to nothing else.

**NO SECOND COVERAGE CONCEPT**, which was the constraint the SME set. The model already
expresses coverage as a quantity against the demand cap, so a held aircraft simply delivers
nothing and the fire's shortfall appears in `UnmetDemand` by itself. A parallel
covered/uncovered flag would have to be kept in agreement with that quantity forever, and the
first time they disagreed neither would be trustworthy. What `UnmetDemand` cannot say is that
the gap is one order away from closing, so an `ActionItem` carries the reason — reusing the
mechanism `ORDER_REQUIRED` rules already use, which never blocks a plan.

A held aircraft is also excluded from supervision **trigger** counts. An aircraft that is not
flying does not need supervising, and without that exclusion the requirement would stay
unsatisfiable and the scenario would go straight back to INFEASIBLE.

| | before | after |
|---|---:|---:|
| Scenarios where losing one supervisor kills the whole board | 22 of 120 | **0** |
| Fire-coverages lost to the interaction | 60 | **0** |

### Two things fixing it exposed

**Holding was free, and the whole suite passed with the consequence.** `flying + held == 1`
makes the states exclusive but says nothing about preferring one. With no penalty they cost
the same, and on seed 118 the solver held a 4,000-gallon protected tanker so that its
supervisor could clear two other aircraft onto the same fire. 543 tests passed. It was found
by reading the plan. The SME's rule has a condition — hold "if required aerial supervision is
unavailable" — so `objective.weights.held_aircraft_penalty` now makes flying win whenever it
is possible at all, and `test_a_protected_aircraft_flies_when_it_can_be_supervised` guards it.

**No generated scenario is INFEASIBLE any more.** Every hard supervision rule is gated on
aircraft actually being assigned — CA_CISRM_2026 p.88 defines Required as "shall be over the
incident when air tactical operations are conducted" — so with nothing left to force an
assignment, the empty plan is always lawful. Both seeds ever pinned as "the infeasible seed"
were pinned instances of this defect rather than properties of the generator. The
infeasibility machinery is now reachable only through the greedy baseline, which commits
first and checks afterwards. That is worth knowing before anyone reads "0 infeasible
scenarios" as a quality result: it is a statement about what can force an assignment, not
about the solver getting better.
