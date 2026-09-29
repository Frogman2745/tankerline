# Pending Judgments — Seeds 141 and 109

```yaml
author: SME_VIA_ASSISTANT
provenance:
  drafting_method: ASSISTANT_DRAFTED_IN_SME_VOICE
  review_status: PENDING_SME_ADOPTION
  counts_as_direct_unassisted_sme_judgment: false
```

These judgments were drafted in the SME's voice by an assistant. Except where the adoption
log below says otherwise, they have **not** been adopted by the SME. They must be excluded
from any headline expert-agreement metric and reported only in their own bucket.

## Adoption log

The judgment text above is left exactly as drafted. Adoption is recorded here rather than by
editing it, so that what the SME approved stays distinguishable from what was put to them.

| Date | Judgment | Status | Supporting rationale | Who wrote it |
|---|---|---|---|---|
| 2026-09-29 | Seed 109, judgment 3 (unreported wind at INC-00) | SME_APPROVED | "An aircraft already overhead has crew observing conditions; launching new capacity into unreported wind is committing blind." | **Not the SME.** Written by an assistant advising them and relayed. Recorded first as their own words, which was an error; corrected 2026-09-29. |

Still open: seed 109 judgment 4 turns on whether "large delivery aircraft" includes
multi-engine airtankers or only VLATs and MAFFS. **No reading has been chosen.** The
judgment is encoded with both and scores as `SCOPE_AMBIGUOUS`: the eval reports what each
reading gives and counts neither, because picking one for an unadopted judgment would invent
the intent it is supposed to be measuring.

---

# Seed 141 Judgments

```text
JUDGMENT:
I would not send a 9,000-gallon VLAT to INC-03 just because it is priority 1. That fire can only use 4,000 gallons. I would give it the smallest suitable airtanker package that meets the need and send the VLAT toward INC-00, where there is a 20,000-gallon target. If no right-sized aircraft is available, I would hold the VLAT unless Air Attack identifies another valid target or a split-load plan.

RATIONALE:
Priority determines which fire gets protected first; it does not justify wasting more than half of a scarce load. Once the identified target is covered, extra gallons should not earn additional value. Sending the VLAT also adds congestion and removes it from a fire that can use the load.

CONFIDENCE: high
TYPE: should
```

```text
JUDGMENT:
My first qualified supervisor goes to INC-04. The MAFFS is already there but cannot work without supervision, and the incident also has marginal visibility, congested/WUI conditions and an explicit ATGS request. I would not send that supervisor to a simpler fire just because the arithmetic shows a few more gallons there.

RATIONALE:
At INC-04 the supervisor does more than satisfy a request—it makes the MAFFS usable and manages several compounding hazards. Without that supervisor, the MAFFS is committed overhead but producing nothing. That fire stays uncovered until the supervision requirement is satisfied.

CONFIDENCE: high
TYPE: must
```

```text
JUDGMENT:
With a 19:00 cutoff and the closest airtanker still 117 nautical miles out at 17:00, I would launch only if the target, frequencies, supervision and recovery plan are confirmed before departure. I would plan on one useful load. I would not build the allocation around a reload or around an aircraft arriving with only a few minutes left to work.

RATIONALE:
Being able to reach the fire before cutoff is not enough. The aircraft needs time to check in, sequence into the traffic area, receive the target, make a safe drop and recover. If that useful operating window is not there, I would leave the fire short and state the reason instead of counting theoretical gallons.

CONFIDENCE: medium
TYPE: should
```

```text
JUDGMENT:
I would not empty ATB-00 onto one incident just because nine aircraft have the same distance. For the initial package, I would send the supervisor and the minimum number of delivery aircraft needed for the known target, then hold the rest available for follow-up or another start. I would not put a fourth delivery aircraft into the same traffic area without an Air Attack request and a clear target for it.

RATIONALE:
When the distances are identical, the decision is about mission fit, payload, duty time and congestion—not proximity. Aircraft stacked over a fire without ready targets are not productive capacity. They reduce flexibility and can make the traffic area harder to manage.

CONFIDENCE: high
TYPE: would-never
```

INC-05 is a control judgment rather than a high-information preference:

```text
JUDGMENT:
I would not launch aircraft to INC-05 while the reported wind is 38 knots. I would show the incident as uncovered because of the operating limit. Night authorization and an ATGS request do not make the mission flyable.

RATIONALE:
The incident is close, but every modeled aircraft category is already beyond its wind limit. Distance and priority do not override an operating limitation.

CONFIDENCE: high
TYPE: must
```

---

# Seed 109 Judgments

```text
JUDGMENT:
The priority 4 fire with an 8,000-gallon target is the first fire I would allow to remain short. I would not commit an 11,000-gallon VLAT there while higher-priority fires still have usable targets. If a smaller aircraft or a valid partial-load plan is available, use it; otherwise keep the VLAT available for a fire that can use it.

RATIONALE:
One full VLAT load already exceeds the entire identified need. Priority 4 does not justify tying up the largest aircraft or crediting 11,000 gallons against an 8,000-gallon target. The excess is not additional incident value.

CONFIDENCE: high
TYPE: should
```

```text
JUDGMENT:
I would use SUP-00 to cover both INC-00 and INC-01 under the approved MULTIPLE_STARTS assignment. I would use the supervisor that remains available on the next incident that actually requires dedicated coverage rather than assigning one supervisor to each fire by default.

RATIONALE:
Those two incidents are already in the same approved supervision group, and SUP-00 is authorized for two incidents. Using two supervisors there would waste scarce supervision capacity without improving compliance or operations.

CONFIDENCE: high
TYPE: should
```

```text
JUDGMENT:
I would not treat INC-00 as flyable until I receive an actual wind report. I would not launch the largest retardant package toward it merely because the system cannot prove that the wind exceeds a limit. The assignment can be shown as pending weather confirmation, but it is not operationally feasible yet.

RATIONALE:
"Not reported" does not mean zero and does not mean within limits. INC-00 is exactly where the optimizer wants to send capacity because it is priority 2 and can absorb 20,000 gallons. That makes the missing weather more important, not less important.

CONFIDENCE: high
TYPE: must
```

```text
JUDGMENT:
I would not place four or five heavy delivery aircraft over the same fire simply because the combined gallon capacity fits on paper. I would start with no more than two large delivery aircraft actively committed to one incident unless Air Attack confirms multiple ready targets and asks for a rotation. The remaining aircraft stay available for the other fires.

RATIONALE:
The gallon cap is not a measure of how many aircraft the traffic area can use at once. Three VLATs and two MAFFS can create more capacity than the incidents can absorb operationally. Once aircraft begin holding or waiting for targets, additional assignments are counterproductive.

CONFIDENCE: medium
TYPE: should
```

```text
JUDGMENT:
With three hours remaining and legs ranging from 89 to 237 nautical miles, I would credit only loads that can realistically arrive, receive a target, drop and recover before cutoff. I would not assume a reload. The farthest aircraft should be held if the trip leaves no meaningful working window, even if it can technically cross the incident before cutoff.

RATIONALE:
Arrival before cutoff is not the mission. The mission includes check-in, sequencing, target confirmation, the drop and safe recovery. Counting aircraft or gallons that cannot complete that sequence gives the board false capacity.

CONFIDENCE: medium
TYPE: should
```
