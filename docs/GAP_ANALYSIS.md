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
| **W** | Hard-constraint table: wind | **RESOLVED 2026-09-24** — was MISSING, now modelled in both engines |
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

## Open regression: `CA_LOW_LIGHT_MULTI_ENGINE` no longer fires

The return-leg correction (C1) closed a real safety gap and opened a coverage one. This is
recorded here rather than smoothed over, because a rule that never fires contributes no
violations and is indistinguishable from one that is never violated — the exact defect
this project has found three times elsewhere.

**The rule** needs a multi-engine airtanker retardant drop within 30 minutes of official
sunrise or sunset.

**The sunset half closed by construction.** Wheels-down is now the binding limit, so a last
drop must fall a full leg home before the official cutoff — and the cutoff is at or before
sunset. There is no longer any way for a drop to land in the sunset band and still recover
legally. That is the correction working, not a bug.

**The sunrise half was never reachable**, and four attempts to make it so all failed:

| Attempt | Result |
|---|---|
| Add early decision hours (06:00, 07:00) | 1 firing in 120 |
| Reweight toward 05:00–06:00 | 0 |
| Move an airtanker base to ~12 nm from the fire | 1 |
| Set `available_at` to the decision time, duty to 480 min | 0 |
| Hard-pin the aircraft to the incident | 0 |

First drops land **45–75 minutes after sunrise** even from a base 12 nm away, against a
30-minute band. A 06:00 decision with 15 minutes of mobilization and a 2-minute transit
should put the first drop near 06:17; the observed figure is 07:32. **The cause of that
45-minute floor is not understood**, and finding it is the first step.

Two questions, one engineering and one for the SME:

1. What actually sets `first_arrival` in that case? The arithmetic in `capacity.py` does
   not obviously account for it, and every other explanation was ruled out above.
2. **Do multi-engine airtankers fly dawn initial attack** in a way this model should
   represent? If they are rarely airborne inside the sunrise band in practice, the honest
   answer may be that this rule is genuinely hard to trigger and the corpus is right.

Until then `tests/test_rule_coverage.py::KNOWN_UNREACHABLE` carries one entry, and
`test_the_unreachable_list_does_not_grow` asserts it stays at one and that nothing on it
has quietly started working again.
