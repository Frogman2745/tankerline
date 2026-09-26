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

Re-measured 2026-09-26 with the bands narrowed to ones I can defend — endurance to ±25%, the
fuel reserve floored at 30 minutes. See
[SENSITIVITY.md](SENSITIVITY.md#why-each-band-is-what-it-is) for why each band is what it is.

| # | Parameter | Placeholder | Units | Band tested | % seeds changed |
|---|---|---:|---|---|---:|
| 1 | `supervision.endurance.default_endurance_minutes` · LEAD | 210 | min total endurance | 158 – 262 | **76%** |
| 2 | `supervision.endurance.default_endurance_minutes` · ASM | 240 | min total endurance | 180 – 300 | 66% |
| 3 | `supervision.endurance.default_endurance_minutes` · ATGS | 240 | min total endurance | 180 – 300 | 64% |
| 4 | `supervision.endurance.default_required_time_on_station_minutes` · ATGS | 60 | min usefully overhead | 30 – 90 | 54% |
| 5 | `synthetic_aircraft.cruise_speed_knots` · MULTI_ENGINE_AIRTANKER | 300 | knots | 240 – 360 | 52% |
| 6 | `wind.max_sustained_wind_knots` · MULTI_ENGINE_AIRTANKER | 35 | knots sustained | 21 – 49 | 52% |
| 7 | `supervision.endurance.default_required_time_on_station_minutes` · LEAD | 45 | min usefully overhead | 22 – 68 | 48% |
| 8 | `synthetic_aircraft.cruise_speed_knots` · LEAD_PLANE | 200 | knots | 160 – 240 | 48% |
| 9 | `synthetic_aircraft.cruise_speed_knots` · AIR_TACTICAL | 180 | knots | 144 – 216 | 46% |
| 10 | `supervision.endurance.default_fuel_reserve_minutes` · LEAD | 45 | min that must remain | 30 – 68 | 42% |

### The six numbers that would help most

Seven of the top ten are supervision figures, and six of them are the same three questions
asked of three platforms:

> **For an ATGS platform, a Lead Plane and an ASM: roughly how long can each stay up, how
> much fuel has to be left on landing, and how long does it need to be usefully over the
> fire for the trip to have been worth making?**

Rough is fine. "About four hours, 45 minutes reserve" is enormously better than the
placeholder, and a range is better than a single number.

**The band behind number 1 used to be indefensible, and it is fixed rather than caveated.**
It was a flat ±50%, and reach is a budget — endurance less reserve must cover out, on station,
and back — so at 105 minutes a Lead Plane had 60 usable, needed 45 of them overhead, and could
reach **26 nm** while most bases in the corpus sit 50 to 250 nm from the fires. That end of the
band was not testing a shorter-legged aeroplane; it was grounding aerial supervision
everywhere, and that is what produced 94%.

At **±25%**, where a Lead still reaches 118 nm, the scores are **76% (LEAD), 66% (ASM), 64%
(ATGS)** and 2nd and 3rd swap. **The finding survives the correction** — supervision endurance
is still the most influential thing in the model, so the wide band exaggerated it rather than
inventing it.

One of those two is worth your eye directly: I tested a Lead Plane's **fuel reserve** down to
22 minutes, and 14 CFR 91.151(a)(1) requires 30 minutes day VFR in an aeroplane. So 22 is
below a federal floor and should never have been in the band. Both bands are now narrowed in
the shipped script — endurance to ±25%, reserve floored at 30 minutes.

### The reserve question has a second half: day versus night

The model's fuel reserve is **day/night blind**. It is read in one place, keyed by role, and
nothing varies it by whether night operations are authorised. That leaves three things worth
your answer, and the regulation only partly settles them (eCFR, Title 14, current
2026-09-24):

| 14 CFR 91.151 | Aircraft | Condition | Reserve |
|---|---|---|---|
| (a)(1) | airplane | day VFR | 30 min |
| (a)(2) | airplane | night VFR | **45 min** |
| (b) | rotorcraft | VFR, no day/night distinction | 20 min |

The airplane roles all ship 45 minutes, so they happen to meet the night figure — but by
coincidence, not by rule. Set the day reserve to its correct 30 and every night scenario
quietly drops below the night floor with no test failing. And "night means 45" would be wrong
for a helicopter coordinator, which 91.151(b) puts at 20 with no night increase.

None of this is implemented, deliberately: the reserve term is one of the things your
fuel-budget specification replaces, and writing a day/night split now risks the new model
inheriting a rule you did not ask for. It is recorded in
[GAP_ANALYSIS.md](GAP_ANALYSIS.md) as **UNHANDLED** instead.

> **Is 45 minutes right for your platforms? Does agency policy set a floor above the federal
> one? And does your reserve change between day and night operations?**

Worth saying plainly: most CAL FIRE flying is public aircraft operations, where agency policy
governs rather than Part 91. So I am treating those federal numbers as a check that a
configured value is not absurd — never as a source on a parameter.

**Why supervision keeps dominating this list.** Supervision is a **hard** constraint, and
reach is a fuel-and-time budget rather than a radius: fly out, hold long enough to be
useful, land with the reserve intact. A supervisor that cannot do all three does not make a
plan worse, it makes the plan *illegal*, and the solver then rearranges every delivery
aircraft around it. That is a claim about the model that deserves your scepticism as much as
the numbers do — if supervision reach should not be doing this much work, that is a more
important finding than any single value.

### Two more things the ranking says### Two more things the ranking says

**The wind limits are live now, and one is still sixth.** Two days ago all nine scored 0%
because wind was not modelled at all — nine parameters, an eighth of this queue, waiting to
spend your time for no effect.

**`recovery.max_home_base_detour_nm` is measurable for the first time**, at 24% across
50–400 nm. It is the placeholder standing in for your *"not near main fire"*, and it had no
band until this run, so it was in the skipped footnote rather than the table.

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
