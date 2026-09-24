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
| **C1** | §5 SEAT daylight — "on the ground by official sunset + 30" | **CONFLICTS** |
| **C2** | §5 Requirement states | **CONFLICTS** (renamed and relocated, 1 of 8 names survives) |
| **C3** | §5 `FEDERAL` profile, 3+ aircraft | **PARTIAL** — spec says confirm in Red Book; PMS 505 p.41 already answers it |
| C4 | §5 Supervision resource `current_status` | **PARTIAL** — present as `resource_status` |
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
| 9 | §9 Source precedence | **PARTIAL** — see below, and it revises an earlier claim |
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

## C2 — Requirement states: **CONFLICTS**

§5 declares eight states. The code has five, and only `ORDER_REQUIRED` shares a name.

| Spec state | Code | Where it went |
|---|---|---|
| `NOT_REQUIRED` | `NOT_TRIGGERED` | renamed |
| `RECOMMENDED` | — | moved to `Severity`, not a status |
| `ORDER_REQUIRED` | `ORDER_REQUIRED` | matches |
| `ORDERED_EN_ROUTE` | — | **derived**, not stored — `supervision.py:263` |
| `OVERHEAD_REQUIRED` | `REQUIRED_ON_SCENE` | renamed |
| `OVERHEAD_PRESENT` | `SATISFIED` | renamed |
| `NONCOMPLIANT` | — | moved to `PlanCompliance`, a plan-level enum |
| `UNKNOWN` | — | **absent** |
| — | `WAIVED_WITH_MITIGATION` | extra, not in the spec |

Most of this is deliberate and recorded: `ordered_en_route` was derived rather than stored
because combining a requirement's state with a resource's movement into one persisted enum
made the value ambiguous, and `NONCOMPLIANT` belongs to a plan rather than to one
requirement. Those are defensible.

**Two are not covered by that rationale.** `UNKNOWN` has no home at all — there is no way
to express "we could not determine this requirement's state", and a system this careful
about unverified data should be able to say so. And `WAIVED_WITH_MITIGATION` exists in code
with no spec sanction, which matters because a waiver is exactly the kind of value that
should not appear without review. The spec's own §5 note says deviations "may be authorized
by the agencies through local mitigations" (PMS 505 p.41, line 1) — so the concept is real,
but the spec does not define the state.

Anyone reading DATA_SPEC and then the API sees different vocabularies for the same thing.
That is the conflict, regardless of which set is better.

## C3 — `FEDERAL` profile, three-plus aircraft: **PARTIAL**, and the spec's own TODO is answerable

§5 note:

> Under the `FEDERAL` profile, the 3+ aircraft rule is stricter (ORDER_REQUIRED) —
> **UNVERIFIED, confirm in Red Book before enabling.**

It does not need the Red Book. **NWCG PMS 505 p.41, Table 1, row 1** states it directly:

> "Three or more manned aircraft over an incident, or when mixed type and kind of aircraft
> are over the incident working at the same time … **Ordered**"

with `Ordered if no ATGS` against HLCO and ASM/LPIL, and `Ordered` against ATGS. The
federal standard is ORDER_REQUIRED, exactly as the spec guessed.

The code currently ships only the California profile
(`config/supervision_rules.yaml`, every rule `policy_profile: CALIFORNIA_INTERAGENCY`), so
nothing is wrong today — but `PolicyProfile.FEDERAL` exists in the enum
(`domain/enums.py:19`) with no rules behind it. A profile that can be selected and silently
yields an empty ruleset is worse than one that does not exist.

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
