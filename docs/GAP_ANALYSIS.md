# Gap analysis against DATA_SPEC v0.2

**Status: partial, and the missing part is not small.**

## What this covers, and what it cannot

`docs/DATA_SPEC.md` is not in this repository. Version 0.1 was supplied as an attachment
earlier and its corrections were adopted; **v0.2 has never been seen by the author of this
document.** A section-by-section sweep marking every DATA_SPEC section
MATCHES / PARTIAL / CONFLICTS / MISSING therefore cannot be produced — there is no section
list to sweep, and inventing one from the v0.1 outline would produce a table that looks
complete and is not.

What follows is the prioritised part of the request: the five items named as likely
conflicts with verified CISRM rules, each traced into the code with `file:line`. That part
is real. **To finish the sweep, commit `docs/DATA_SPEC.md` v0.2 to the repository.**

One note on authority. Everything below compares code against the CISRM corrections
recorded in this repository (`docs/DECISIONS.md`, `config/supervision_rules.yaml`
`source_anchors`) and against the primary-source PDF. I have not read DATA_SPEC v0.2, so
where v0.2 revises those corrections, this analysis is comparing against the wrong
baseline and will say the wrong thing.

---

## Summary

| # | Item | Verdict |
|---|---|---|
| 1 | `any_of` supervision rules | **MATCHES** |
| 2 | Official light times | **MATCHES**, with one configuration risk |
| 3 | SEAT sunset + 30, and the daylight cutoff | **CONFLICTS** — permissively, and the daylight half binds today |
| 4 | Supervision evaluated against the plan | **MATCHES** |
| 5 | VLAT reload bases | **MATCHES** |

One conflict. It is broader than the item as named and it is reachable today — see 3.

---

## 1. `any_of` supervision rules — MATCHES

The chart is encoded as a conjunction of disjunctions with an optional fallback:
`src/tankerline/domain/supervision.py:128` (`Requirement`), `:108` (`RequirementGroup`),
satisfaction at `:112`.

All ten rows, as currently encoded:

| rule | severity | requirement |
|---|---|---|
| `CA_GENERAL_THREE_PLUS` | RECOMMENDED | ATGS/LEAD/ATCO/ASM |
| `CA_NOT_IA_RATED` | OVERHEAD_REQUIRED | LEAD/ATCO/ASM |
| `CA_MAFFS` | OVERHEAD_REQUIRED | LEAD/ASM **+ MAFFS_LEAD endorsement** |
| `CA_VLAT` | OVERHEAD_REQUIRED | LEAD/ASM **+ VLAT_LEAD endorsement** |
| `CA_REQUESTED` | OVERHEAD_REQUIRED | (LEAD/ATCO/ASM) **and** (ATGS) |
| `CA_FOREIGN_GOVERNMENT` | OVERHEAD_REQUIRED | LEAD/ATCO/ASM/ATGS |
| `CA_LOW_LIGHT_MULTI_ENGINE` | OVERHEAD_REQUIRED | LEAD/ATCO/ASM/ATGS |
| `CA_LEVEL_2_SEAT` | OVERHEAD_REQUIRED | LEAD/ATCO/ASM/ATGS |
| `CA_CONGESTED_WUI_RETARDANT` | ORDER_REQUIRED | LEAD/ATCO/ASM, **fallback** ATGS |
| `CA_WEATHER_COMPLEXITY` | ORDER_REQUIRED | (LEAD/ATCO/ASM) **and** (ATGS) |

The two rows needing genuine nesting — Requested and Weather, both "Lead/ATCO/ASM **and**
ATGS" — have it. The fallback on the congested/WUI row is encoded as a permitted
substitute rather than a co-equal alternative, which is the D-005 distinction. All twelve
`source_anchors` were verified against the PDF by `tests/test_sop_rule_provenance.py`.

**One thing to confirm, not a conflict:** `CA_GENERAL_THREE_PLUS` carries severity
`RECOMMENDED`, which maps to an objective penalty rather than a hard constraint. A plan
can therefore put three aircraft over a fire with no supervision and remain *compliant*,
paying a cost. If the CISRM three-aircraft row is an expectation rather than a
requirement, that is correct. If v0.2 upgrades it, the severity is a one-line change in
`config/supervision_rules.yaml` and the mechanism follows automatically.

---

## 2. Official light times — MATCHES, with one configuration risk

`src/tankerline/timeline.py:91` resolves each incident's light window from the nearest
airtanker base with real coordinates (`:60`), and raises `MissingLightTimesError` rather
than inventing a cutoff when no official times exist. The astronomical fallback is
deliberately unimplemented; it raises with an explanation.

**The risk is `allow_computed_light_fallback`** (`timeline.py:113`). It is a
parameter. If it is ever set true without the computed path being implemented and
sourced, the behaviour at that branch changes from "refuse loudly" to something else, and
the refusal is the current safety property. Worth an explicit test asserting the
parameter is false and that flipping it raises rather than approximates.

---

## 3. SEAT sunset + 30, and the daylight cutoff — **CONFLICTS**

This is the finding, and it is larger than the item as named.

### The substitution

**The rule**, recorded at `config/ops_parameters.yaml:137`, sourced to CA_CISRM_2026
p.89-90:

> SEATs shall be **on the ground** by official sunset plus 30 minutes.

**What the code checks** (`src/tankerline/validation/validate.py:309-317`):

```python
deadline = light.sunset + timedelta(minutes=params.seat_sunset_grace_minutes)
last_drop = _last_drop(capacity)
if last_drop is not None and last_drop > deadline:
```

`_last_drop` (`validate.py:455`) is `first_arrival + cycle_minutes * (sorties - 1)` — the
moment of the final **drop over the fire**. `cycle_time` (`src/tankerline/capacity.py:10-13`)
is `transit(fire→refill) + service + transit(refill→fire) + turnaround`. **The leg from the
fire back to a base after the last drop is not modelled anywhere.**

An aircraft that drops at the deadline is over the fire at the deadline, not on the
ground. The model is **more permissive than the rule**, which is the direction that
matters.

### The same substitution, in the check that actually binds

`validate.py:299` raises `RETURN_AFTER_DAYLIGHT_CUTOFF` — *return* — and compares the same
`_last_drop` against `light.cutoff`. The name states the intent the code does not
implement. `capacity.py:105` labels its window bound "SEAT on the ground by sunset + N min"
while bounding drop times.

**This one is reachable, and it binds constantly.** Reproduce with:

```bash
python scripts/show_return_leg_gap.py
```

Sweeping 60 seeds at decision hours 16, 17 and 18 — 948 assignments:

- **826 of 948** finish within 60 minutes of the official cutoff. An optimiser packs right
  up against its boundary, which is correct behaviour and exactly why the boundary has to
  be the right quantity.
- The tightest case found: **seed 53, hour 18, `SYN-AC-012` on `SYN-INC-01`** — last drop
  **0.1 minutes** before the cutoff, with a **188.5 nm** leg back to its refill site still
  to fly. It lands hours after legal daylight. The validator reports nothing.
- Even an unremarkable case is wrong: seed 1, hour 16 — 0.5 minutes of slack and a 38.7 nm
  return, roughly 15 minutes at SEAT cruise.

### Why the SEAT half is latent rather than live

No SEAT in a 60-seed sweep at hour 17 comes near sunset+30, because the daylight cutoff
is always earlier and binds first — which the README already notes as a rough edge. So the
SEAT rule is a **latent** version of the same defect: correct-looking, currently
unreachable, and wrong the moment night-authorised operations or a later cutoff make it
bind.

The daylight cutoff is the live one. Both share a root cause: the model has no concept of
an aircraft returning to a base, so every time-of-day limit is enforced against the last
drop instead.

This is not an SME question. The rule text and the code disagree about which event is
timed, and the code is the permissive one.

---

## 4. Supervision evaluated against the plan — MATCHES

`src/tankerline/solver/rule_report.py:60` (`evaluate_rules_against_plan`) takes the
assignments and supervision assignments and evaluates every applicable rule against them,
per incident. Triggers are evaluated by `solver/trigger_eval.py`, which reifies the same
conditions the CP-SAT model constrains — and `tests/test_supervision.py` asserts the two
agree, so a rule cannot be hard-constrained one way and reported another.

The baseline goes through the same path, including inside its No Divert pass
(`src/tankerline/baseline/closest_resource.py:280`), which is now pinned by
`tests/test_past_defects.py::test_the_no_divert_pass_supervises_what_it_places`.

---

## 5. VLAT reload bases — MATCHES

`src/tankerline/routing.py:73` restricts VLAT reload to sites carrying approved code `V`,
and the independent validator re-checks it at `validation/validate.py:226`
(`VLAT_RELOAD_BASE_NOT_APPROVED`). Resolved against the real CISRM p.107 table, the
approved set is:

- `CISRM:ATB:SBD` — San Bernardino
- `CISRM:ATB:SMX` — Santa Maria
- `CISRM:RLD:MCC` — McClellan

which is the three bases the CISRM names. A VLAT with no approved base in range is
refused rather than routed to the nearest thing
(`tests/test_routing_rules.py::test_vlat_with_no_approved_base_is_refused_not_approximated`),
and a blank source cell reports unknown rather than silently refusing.

---

## Proposed migration plan — **not implemented, awaiting approval**

### Step 1 — Model the return leg (item 3)

The only item here that is a defect rather than a question, and the daylight half of it is
live in every late-day plan.

The root cause is single: the model has no concept of an aircraft going home, so every
time-of-day limit is enforced against the last drop. `RecomputedCapacity` already carries
`drop_times` and the refill site; the missing quantity is `transit(fire → recovery base)`
after the final drop.

Two sub-decisions need an SME answer before any code changes:

1. **Where does an aircraft recover to** — its home base, the refill site it last used, or
   the nearest compatible base? In the worst case found above these differ by well over a
   hundred nautical miles, so the answer changes the result substantially.
2. **Does the daylight cutoff govern the last drop or the landing?** The violation code
   says `RETURN_AFTER_DAYLIGHT_CUTOFF`. If the CISRM genuinely limits the last drop, then
   the *name* is what should change there and only the SEAT rule needs the arithmetic
   fixed. If it limits the landing, both do.

The change then touches `capacity.py` (the window end must bound last drop + return leg),
`validation/recompute.py` (the same, independently — the two must not share the fix, or
the validator stops being a second opinion), and both violation checks.

**Expect this to reduce sortie counts**, particularly late in the day, and expect the
120-scenario sweep to need re-running rather than assumed unaffected. 826 of 948
late-day assignments currently finish within an hour of the cutoff; a good many of them
will lose their last sortie. That is the correction working, not a regression.

### Step 2 — Guard the light-times fallback (item 2)

Small. A test asserting `allow_computed_light_fallback` is false in the shipped config and
that setting it true raises rather than approximates.

### Step 3 — Confirm the three-aircraft severity (item 1)

An SME question, not a code change until answered. One line in
`config/supervision_rules.yaml` if the answer is "requirement, not expectation".

### Step 4 — The actual sweep

Blocked on `docs/DATA_SPEC.md` v0.2 being committed. Once it is, every section gets a row
with `file:line` and a verdict, in the format above.

### Ordering

Steps 2 and 3 are independent of the DATA_SPEC. Step 1 should wait for the two SME answers
above but not for the document. Step 4 waits for the document.

**Expert replay cases should be re-scored after step 1**, not before: a SEAT timing change
alters plans near the daylight boundary, and a disagreement caused by the known conflict
would be mistaken for a disagreement about judgment.
