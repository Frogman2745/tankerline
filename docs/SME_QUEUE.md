# SME queue — what only the expert can answer

Two kinds of item. **Part A** is blocking: the code has a known defect whose fix depends on
a judgment call, and the fix cannot be written until that call is made. **Part B** is the
ranked list of placeholder values, ordered by how often changing one changes the plan.

Nothing here asks you to review code. Every item is a question about how aircraft are
actually operated.

---

## Part A — the two SEAT / daylight questions (blocking)

### The defect, in one paragraph

DATA_SPEC v0.2 §5 says a SEAT must be **"on the ground by official sunset + 30 min"**, and
classifies it as a hard constraint. The code compares the time of the **last drop over the
fire** against that deadline. The leg from the fire back to a base is not modelled
anywhere — `cycle_time` covers fire → refill → fire and stops there
(`src/tankerline/capacity.py:10-13`).

So an aircraft whose final drop lands one minute inside the deadline satisfies the check
and is then airborne for the whole flight home. The same substitution sits in the check
literally named `RETURN_AFTER_DAYLIGHT_CUTOFF` (`validation/validate.py:299`), and **that
one binds constantly**: 826 of 948 late-day assignments finish within an hour of the
cutoff, and the tightest has 0.1 minutes of slack against a 188 nm return leg. The
validator reports nothing.

Reproduce:

```bash
python scripts/show_return_leg_gap.py
```

### Question 1 — where does an aircraft recover to after its last drop?

**Why it is being asked:** to time the return leg, the model needs a destination. It
currently has none.

**The candidates, and they are not close together:**

| Option | What it would mean |
|---|---|
| Home base (`home_base_id`) | The aircraft goes back where it started, regardless of where it has been reloading. |
| The refill site it last used | The aircraft recovers where it has been working. In the worst case found, this differs from home base by over 100 nm. |
| Nearest compatible base to the fire | The aircraft goes wherever is closest that admits it — which may be neither of the above. |
| Something else | If the real answer is "it depends", say what it depends on. |

**What your answer changes in code:**

- `src/tankerline/capacity.py` — the sortie window end must bound *last drop + return leg*
  rather than last drop. Fewer sorties will fit late in the day.
- `src/tankerline/validation/recompute.py` — the same computation, written independently,
  because the validator stops being a second opinion if the two share the arithmetic.
- Both violation checks in `src/tankerline/validation/validate.py`.
- A new field or derivation for the recovery destination.

**Expect this to reduce late-day sortie counts.** That is the correction working, not a
regression — the current counts include sorties that cannot legally be flown.

### Question 2 — does the daylight cutoff govern the last drop, or the landing?

**Why it is being asked:** the SEAT rule says "on the ground", unambiguously. The general
daylight cutoff may or may not mean the same thing, and the code's own naming disagrees
with its behaviour.

- The violation code is `RETURN_AFTER_DAYLIGHT_CUTOFF` — *return*.
- The quantity it compares is the last drop.
- One of those is wrong, and which one depends on what the CISRM actually requires.

**What your answer changes in code:**

| If the cutoff governs… | Then… |
|---|---|
| **The landing** | Both rules need the return leg. The arithmetic fix from Question 1 applies to both, and the violation code name was right all along. |
| **The last drop** | Only the SEAT rule needs fixing. The *name* `RETURN_AFTER_DAYLIGHT_CUTOFF` is the thing that is wrong, and it should be renamed to say what it checks — a name that overstates a check is how this was missed in the first place. |

**Both answers are cheap to implement. Guessing is not**, which is why nothing has been
changed yet.

---

## Part B — the top 10 placeholder values

Ranked by the percentage of 50 seeded scenarios whose plan changed when that one parameter
was varied across the range shown. Full table and method: [SENSITIVITY.md](SENSITIVITY.md).

```bash
python scripts/sensitivity_sweep.py --seeds 50
```

### Read this before the table

**The ranges are mine, not yours, and they are assumptions.** I chose each band to be
plausible rather than extreme. That matters for how you read the ranking: a parameter can
rank high partly because it was given a wide band. **If a range below is unrealistic, say
so — the rank is then wrong and should be re-measured, not worked around.**

"% seeds changed" counts scenarios where the set of (aircraft, incident) pairs or the
solver status moved. A parameter that shifts gallons or timing without moving an aircraft
scores zero. This measures allocation decisions, not arithmetic.

### The table

| # | Parameter | Current placeholder | Units | Range tested | Why that range was assumed | % seeds changed |
|---|---|---:|---|---|---|---:|
| 1 | `geometry.route_factor` | **1.0** | multiplier on great-circle distance | 1.0 – 1.3 | Great-circle vs actual flown track. 1.0 is a straight line and cannot go lower, so the band is one-sided. | **66%** |
| 2 | `wind.max_sustained_wind_knots` · MULTI_ENGINE_AIRTANKER | 35 | knots, sustained | 21 – 49 | ×0.6–1.4. Category wind limits differ between agencies and airframes. | **66%** |
| 3 | `cycle.max_response_radius_nm` · LEAD_PLANE | 300 | nautical miles | 180 – 420 | ×0.6–1.4. A policy limit rather than a physical one, so a wider band is plausible. | 54% |
| 4 | `cycle.service_time_minutes` · AIRTANKER_FIXED_TANK | 12 | minutes to load | 6 – 24 | ×0.5–2.0. Loading rate varies with base equipment and queueing. | 54% |
| 5 | `wind.max_sustained_wind_knots` · LEAD_PLANE | 40 | knots, sustained | 24 – 56 | ×0.6–1.4, as #2. | 52% |
| 6 | `cycle.max_response_radius_nm` · AIR_TACTICAL | 300 | nautical miles | 180 – 420 | ×0.6–1.4, as #3. | 50% |
| 7 | `wind.max_sustained_wind_knots` · AIR_TACTICAL | 40 | knots, sustained | 24 – 56 | ×0.6–1.4, as #2. | 48% |
| 8 | `cycle.default_cruise_speed_knots` · MULTI_ENGINE_AIRTANKER | 300 | knots | 240 – 360 | ×0.8–1.2. Published cruise varies less than timing does; ±20% covers load and wind. | 46% |
| 9 | `cycle.max_response_radius_nm` · ASM | 300 | nautical miles | 180 – 420 | ×0.6–1.4, as #3. | 46% |
| 10 | `wind.max_sustained_wind_knots` · SINGLE_ENGINE_AIRTANKER | 25 | knots, sustained | 15 – 35 | ×0.6–1.4, as #2. | 46% |

### Three things the ranking says

**`route_factor` is 1.0, and it is tied for the most influential value in the model.**
Every distance in the system is currently a straight line: fire to base, base to fire,
everything. It scales every transit, which is why it outranks every operational limit. It
is also the parameter that is hardest for me to guess and easiest for you — it is a single
number describing how much longer a real flown track is than the direct line, given
terrain, airspace and the fire traffic area.

**Five of the top ten govern supervision aircraft** — LEAD_PLANE, AIR_TACTICAL and ASM
operating radius and wind limits. This surprised me and the reason is structural:
supervision is a **hard** constraint. A supervisor out of range or grounded by wind does
not make a plan worse, it makes the plan *illegal*, and the solver then rearranges every
delivery aircraft around that. Supervision reach is doing more work in this model than
airtanker performance.

**Four of the top ten are wind limits**, which is the first time wind has been measurable
at all — it was unmodelled until this week, and all nine wind parameters scored 0%.

### What a low rank does not mean

The 19 parameters that changed nothing are not proven irrelevant. They may simply be
unreachable in this synthetic corpus, which is a statement about the corpus. One exception
worth knowing: `wind.max_sustained_wind_knots.WATER_SCOOPER` is genuinely inert because
DATA_SPEC §2 lists `WATER_SCOOPER` as "enum only in Phase 0; not modeled", and no scooper
is ever generated.

---

## What happens after you answer

1. **Part A answers** → the return-leg fix lands, late-day sortie counts fall, and the
   120-scenario sweep is re-run rather than assumed unaffected.
2. **Part B values** → each one replaces a placeholder and its `todo_sme` flag clears. The
   sensitivity sweep is re-run afterwards, because fixing the most influential parameter
   changes which of the rest matter.
3. **Then, and only then**, the expert replay cases are worth scoring. A disagreement
   caused by a known-wrong parameter would be mistaken for a disagreement about judgment,
   which is the one thing the replay eval exists to measure.
