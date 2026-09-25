# SME queue — what only the expert can answer

Two kinds of item. **Part A** is blocking: the code has a known defect whose fix depends on
a judgment call, and the fix cannot be written until that call is made. **Part B** is the
ranked list of placeholder values, ordered by how often changing one changes the plan.

Nothing here asks you to review code. Every item is a question about how aircraft are
actually operated.

---

## Part A — answered 2026-09-25, and what each answer changed

Everything that was blocking is answered. Each is recorded verbatim beside the value it
sets, because an SME attribution without the quote behind it is the failure this project
has already had to correct twice.

| Question | Your answer | What it changed |
|---|---|---|
| Where does an aircraft recover to? | *"usually homebase or nearest compatible if issues or not near main fire"*; for SEATs, *"SEAT recovers to nearest compatible base"* | Recovery is a per-category table now. SEATs take the nearest compatible base outright; everything else prefers home unless that base is unavailable, incompatible, or too far. It had been one boolean, credited to you at a value your own words did not support. |
| Can start-up precede sunrise? | *"no it usually doesnt"* | Settled an apparent conflict between the `LightTimes` validator (`sunrise <= start_up`) and the CISRM low-light rule. They do not contradict in practice, so the validator stays. |
| When is start-up? | *"usually around 8am"* | Start-up became a **clock time** instead of an offset from sunrise. Both earlier values were offsets because nobody had asked; an offset also drifts with the season while a base schedule does not. |
| Do multi-engine tankers fly dawn IA in the half hour after sunrise? | *"usually dont but depends"* | Made `CA_LOW_LIGHT_MULTI_ENGINE` firing once in 120 the **correct** result rather than a bug. The corpus is not tuned to force it. |

### The one thing still open from Part A

Your recovery answer says an aircraft uses the nearest compatible base when the home base
is *"not near main fire"*. The model needs a number for "not near". It currently holds 200
nm further than the nearest alternative — `MODEL_ASSUMPTION`, deliberately generous so it
is visible when it binds rather than quietly shaping every plan.

> **How much further than the nearest compatible base does the home base have to be before
> you would send the aircraft to the nearer one instead?**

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

Re-measured 2026-09-25, after your answers landed and after cruise speed moved onto the
aircraft record.

| # | Parameter | Placeholder | Units | Range tested | % seeds changed |
|---|---|---:|---|---|---:|
| 1 | `wind.max_sustained_wind_knots` · MULTI_ENGINE_AIRTANKER | 35 | knots sustained | 21 – 49 | **56%** |
| 2 | `cycle.default_cruise_speed_knots` · AIR_TACTICAL | 180 | knots | 144 – 216 | 46% |
| 3 | `cycle.default_cruise_speed_knots` · LEAD_PLANE | 200 | knots | 160 – 240 | 46% |
| 4 | `cycle.service_time_minutes` · MULTI_ENGINE_AIRTANKER | 12 | min to reload | 6 – 24 | 44% |
| 5 | `cycle.default_cruise_speed_knots` · ASM | 200 | knots | 160 – 240 | 40% |
| 6 | `cycle.turnaround_time_minutes` · MULTI_ENGINE_AIRTANKER | 10 | min on the ramp | 5 – 20 | 40% |
| 7 | `planning.mobilization_time_minutes` · MULTI_ENGINE_AIRTANKER | 15 | min to wheels-up | 8 – 30 | 40% |
| 8 | `wind.max_sustained_wind_knots` · SINGLE_ENGINE_AIRTANKER | 25 | knots sustained | 15 – 35 | 40% |
| 9 | `wind.max_sustained_wind_knots` · AIR_TACTICAL | 40 | knots sustained | 24 – 56 | 36% |
| 10 | `wind.max_sustained_wind_knots` · ASM | 40 | knots sustained | 24 – 56 | 36% |

**`route_factor` has dropped out of the top ten**, which is the ranking working rather
than failing. It was joint first at 66% while it held 1.0; it now holds your 1.15 and the
band around it is narrower in relative terms. An answered parameter is influential across
a smaller range.

**Numbers 2, 3 and 5 are one defect appearing three times.** Cruise speed moved onto the
aircraft record, but `SupervisionResource` has no such field, so every supervision reach
calculation still runs through a category average — the last one left in the model. That
is an engineering fix, not a question for you, and it is queued.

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
