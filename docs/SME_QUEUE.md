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

### A second question, opened by your start-up answer

Start-up is now 08:00. The seeded corpus draws its decision time from
`[6, 6, 7, 9, 11, 13, 15, 17]`, so **42 of 120 scenarios have a decision time before
start-up** and open with 60 to 120 minutes in which nothing can launch. That is measured,
not assumed: `capacity.py:157` departs at `max(available_at, start_up)`, and the earliest
productive arrival in a 06:00 scenario is 08:10.

Part of this is realistic — a report comes in at dawn and the plan is made while crews come
on. The part that is not is the proportion, and one specific reason behind it. 06:00
carries **double weight** in that list, and it was given double weight because it was then
the only hour from which a drop could reach the sunrise low-light band, back when start-up
was modelled as an offset from sunrise. Your answer removed that mechanism: the band closes
about 07:15 and nothing launches until 08:00, so no decision hour can reach it. Twenty-two
of those forty-two scenarios are early for a reason that no longer exists.

It also has an effect worth knowing about. When every aircraft waits for the same gate,
differences in *when each one came available* stop mattering, so those 42 scenarios measure
"who can be over the fire soonest after 08:00" rather than "who is closest now".

> **How much of a dispatch day is decided before start-up?**

**Answered and applied 2026-09-25:** *"decision times should be drawn from a realistic
operational window."* Decision hours are now drawn uniformly from 08:00 to 18:00, from
`synthetic_decision_window` in the config rather than a literal in the generator. **No
scenario now opens with a pre-start-up wait — 0 of 120, down from 42.** That is almost
certainly too clean in the other direction, since a dawn report and a plan built while
crews come on is a real situation, so the proportion is the part still worth your answer.

### And a third question, which the same change exposed

`CA_LOW_LIGHT_MULTI_ENGINE` now fires **0 times in 120 scenarios**, and the reason is
arithmetic, not a thin corpus:

```
sunrise 06:45   start-up 08:00   cutoff 19:00   sunset 19:20
low-light band  +/- 30 min  (CA_CISRM_2026 p.89-90, SOURCED)
  sunrise half  06:45 .. 07:15   closed: nothing is airborne before 08:00
  sunset  half  18:50 .. 19:50   cutoff is 19:00, so the legal-and-in-band slice is
                                 18:50 .. 19:00 -- TEN MINUTES -- and a last drop must
                                 precede wheels-down by a full return leg, 15 to 30 min
                                 for a multi-engine at these distances
```

So no legal drop can land in the sunset band **at any distance**. What closes it is
`cutoff_minutes_from_sunset: -20`, which is **my placeholder**, while the 30-minute band is
**cited to the CISRM**. A placeholder is making a sourced rule impossible to exercise, and a
cutoff nearer sunset would make it reachable immediately.

> **How far before sunset is the official cutoff, really?** And is a multi-engine retardant
> drop inside the last half hour before sunset something that happens at all, or is the
> sunrise half the only part of that rule that ever applies in practice?

The corpus has deliberately **not** been widened to force this rule to fire. Earlier in this
project it sat at zero through a hardcoded constant, which was a real defect found by
tracing; the difference now is that the mechanism is measured and written down.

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

Re-measured 2026-09-25, after cruise speed moved onto the aircraft and supervision records
and after the sweep was taught to follow a value that lives on a record.

| # | Parameter | Placeholder | Units | Range tested | % seeds changed |
|---|---|---:|---|---|---:|
| 1 | `wind.max_sustained_wind_knots` · MULTI_ENGINE_AIRTANKER | 35 | knots sustained | 21 – 49 | **58%** |
| 2 | `synthetic_aircraft.cruise_speed_knots` · MULTI_ENGINE_AIRTANKER | 300 | knots | 240 – 360 | 52% |
| 3 | `synthetic_aircraft.cruise_speed_knots` · LEAD_PLANE | 200 | knots | 160 – 240 | 48% |
| 4 | `synthetic_aircraft.cruise_speed_knots` · AIR_TACTICAL | 180 | knots | 144 – 216 | 46% |
| 5 | `wind.max_sustained_wind_knots` · SINGLE_ENGINE_AIRTANKER | 25 | knots sustained | 15 – 35 | 46% |
| 6 | `cycle.service_time_minutes` · MULTI_ENGINE_AIRTANKER | 12 | min to reload | 6 – 24 | 44% |
| 7 | `cycle.turnaround_time_minutes` · MULTI_ENGINE_AIRTANKER | 10 | min on the ramp | 5 – 20 | 42% |
| 8 | `planning.mobilization_time_minutes` · MULTI_ENGINE_AIRTANKER | 15 | min to wheels-up | 8 – 30 | 42% |
| 9 | `synthetic_aircraft.cruise_speed_knots` · ASM | 200 | knots | 160 – 240 | 42% |
| 10 | `wind.max_sustained_wind_knots` · AIR_TACTICAL and LEAD_PLANE | 40 | knots sustained | 24 – 56 | 38% |

**Four of the top nine are cruise speeds, and one of them was invisible last time.** The
multi-engine airtanker figure is new at number 2 — not because it rose, but because nothing
was measuring it. Cruise speed had moved onto the aircraft record, and the sweep varied only
the solver's copy of the config, which by then nothing read for delivery aircraft. It now
varies the figure the corpus is actually built from. Worth knowing when you read any rank
here: a low score can mean "does not matter" or it can mean "nothing was looking".

**The supervision cruise speeds stayed high after being fixed**, which is the right outcome
rather than a failed fix. Last time they ranked second, third and fifth because every
supervisor's transit ran through a category average instead of its own record. That is
repaired — the field exists, and the model now refuses a supervision record without a speed
rather than substituting one. The influence stayed because the question behind it is
unchanged: *what does an ATGS platform, a Lead Plane and an ASM actually cruise at?* Those
are three of the most valuable numbers you could give us.

### Two more things the ranking says

**Four of the top ten are wind limits**, and every one of them was at 0% two days ago
because wind was not modelled at all. Nine parameters, 15% of this queue, wired to nothing
and waiting to spend your time for no effect. They are live now.

**Five of the top ten govern supervision aircraft** — three cruise speeds and the
AIR_TACTICAL and LEAD_PLANE wind limits. This surprised me, and the reason is structural:
supervision is a **hard** constraint. A supervisor out of endurance range or grounded by
wind does not make a plan worse, it makes the plan *illegal*, and the solver then
rearranges every delivery aircraft around that. Supervision reach is doing more work in
this model than airtanker performance, which is a claim about the model worth your
scepticism as much as the numbers are.

### What a low rank does not mean

The 20 parameters that changed nothing are not proven irrelevant. They may simply be
unreachable in this synthetic corpus, which is a statement about the corpus. And as the
multi-engine cruise speed showed this run, a parameter can score zero because nothing was
measuring it — so a low rank is a place to ask why, not a place to stop.

Two where the reason is known:

- `wind.max_sustained_wind_knots.WATER_SCOOPER` is genuinely inert. DATA_SPEC §2 lists
  `WATER_SCOOPER` as "enum only in Phase 0; not modeled", and no scooper is ever generated.
- `planning.mobilization_time_minutes` for AIR_TACTICAL, LEAD_PLANE and ASM all score 0%.
  A supervisor's mobilization time reaches only two decisions — whether it arrives before
  the evaluation window closes, and which of several eligible supervisors the baseline
  picks first — and a requirement usually names one role, so there is rarely a second
  candidate to overtake. That is the mechanism I would expect; I have **not** traced it,
  so it is on my list rather than yours, and it is worth knowing that these three are
  ranked low by a path I have not confirmed.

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
