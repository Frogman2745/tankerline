# Tankerline — Aircraft Allocation Source and Field Specification

Version: 0.2 (merged SME spec + CISRM 2026 verification pass, 2026-09-23)

> **Not for operational use.** Tankerline is a portfolio, training, pre-season planning, and after-action analysis tool. It does not dispatch aircraft.

## Purpose

Implement an **Initial Aircraft Allocation Snapshot (t=0)** for CAL FIRE and interagency wildfire aviation. Do not describe the current model as a "dispatch day."

Static aircraft specifications, current operational status, and modeling assumptions stay separate. Every operationally meaningful value identifies its source or is explicitly marked as an assumption.

### Verification status of sources

| Source | Status |
|---|---|
| `CA_CISRM_2026` | **Verified** against document text (Chapter 50), 2026-09-23 |
| `NIFC_RED_BOOK_2026` | **UNVERIFIED** — confirm chapter/page before citing |
| `NWCG_S270_HELICOPTER_OPERATIONS` | **UNVERIFIED** — confirm page before citing |
| `CALFIRE_S70_SPEC` | **UNVERIFIED** — confirm payload/speed/endurance on page |
| `CALFIRE_UH1H_SPEC` | **UNVERIFIED** — confirm payload/speed/endurance on page |

---

## 1. Scenario fields

| Field | Type | Required | Description |
|---|---|---:|---|
| `scenario_id` | string | Yes | Unique scenario identifier. |
| `scope_type` | enum | Yes | `T0_ALLOCATION_SNAPSHOT`. |
| `decision_time` | ISO-8601 datetime | Yes | Time the allocation decision is made (t=0). |
| `evaluation_window_minutes` | integer | Yes | N > 0. Window over which delivered capacity is scored. |
| `jurisdiction_policy_profile` | enum | Yes | `CALIFORNIA_INTERAGENCY` (default), `FEDERAL`, or another configured profile. |
| `supervision_constraints_enabled` | boolean | Yes | Default `true`. |
| `allow_policy_relaxation` | boolean | Yes | Default `false`. Plans produced under relaxation are labeled noncompliant/exploratory. |
| `official_light_times` | object | Yes | Per airtanker base: official sunrise, start-up, cutoff, sunset for the scenario date (CISRM p.90 footnote). |
| `default_field_source` | string | Yes | Scenario-wide default source ID (e.g. `SYNTHETIC_SCENARIO`); per-field overrides only where a value differs. |
| `assumptions` | string array | Yes | Explicit modeling assumptions and missing-data fallbacks. |
| `source_ids` | string array | Yes | Sources supporting scenario rules. |

Removed from v0.1: `snapshot_time` (replaced by `decision_time`), `planning_horizon_minutes` (contradicted the scoring window).

## 2. Aircraft fields

| Field | Type | Required | Description |
|---|---|---:|---|
| `aircraft_id` | string | Yes | Stable aircraft identifier. |
| `callsign` | string | Yes | Operational callsign when known. |
| `owning_agency` | string | Yes | CAL FIRE, USFS, county agency, contractor, etc. |
| `aircraft_model` | string | Yes | S-70i, UH-1H, S-2T, C-130H, DC-10, etc. |
| `aircraft_category` | enum | Yes | See category values. |
| `ics_type` | string | No | ICS type; airtanker types per CISRM p.91. |
| `home_base_id` | string | Yes | Normal assigned base; not proof of current location. |
| `current_location_id` | string | No | Current base, incident, reload point, or other site. |
| `current_latitude` / `current_longitude` | number | No | When location is not a known site. |
| `current_status` | enum | Yes | See status values. |
| `status_as_of` | ISO-8601 datetime | Yes | Time status was last confirmed. |
| `available_at` | ISO-8601 datetime | No | Earliest estimated availability. |
| `assigned_incident_id` | string | No | Current incident assignment. |
| `destination_id` | string | No | Destination when en route. |
| `divertibility` | enum | Yes | `DIVERTIBLE`, `NO_DIVERT`, `UNKNOWN`. |
| `remaining_duty_minutes` | integer | Yes | Crew duty time remaining. Hard check: first sortie must fit. Full duty accounting is Phase 5. |
| `ia_rated` | boolean | No | Airtanker/pilot combination IA-rated. Triggers supervision rule if false. |
| `foreign_government` | boolean | No | Foreign government airtanker. Triggers supervision rule. |
| `seat_level` | enum | No | SEATs only: `LEVEL_1`, `LEVEL_2`, `UNKNOWN`. |
| `nominal_payload_gallons` | number | Yes for delivery aircraft | Published nominal payload. |
| `effective_payload_gallons` | number | No | Scenario-specific usable payload. |
| `payload_basis` | enum | Yes | `PUBLISHED_NOMINAL`, `LOAD_CALCULATION`, `ASSUMED`. |
| `delivery_system` | enum | Yes | See delivery-system values. |
| `supported_materials` | enum array | Yes | `WATER`, `FOAM`, `GEL`, `RETARDANT`. |
| `mission_capabilities` | enum array | Yes | See capability values. |
| `cruise_speed_knots` | number | No | Published or modeled. |
| `endurance_minutes` | number | No | Published or modeled. |
| `night_capable` | boolean | Yes | Approved/configured for night missions. Necessary but not sufficient — see incident `night_ops_authorized`. |
| `supervision_roles` | enum array | Yes | Empty for delivery-only aircraft. |
| `endorsements` | string array | Yes | e.g. `VLAT_LEAD`, `MAFFS_LEAD`. |
| `compatible_site_types` | enum array | Yes | Site types the aircraft may use. |
| `source_ids` | string array | Yes | Supporting sources. |
| `field_sources` | object | No | Per-field overrides of `default_field_source`. |
| `assumption_flags` | string array | Yes | Inferred or unsourced fields. |

### Aircraft category values

```text
HELICOPTER
MULTI_ENGINE_AIRTANKER
SINGLE_ENGINE_AIRTANKER
VLAT
MAFFS
WATER_SCOOPER        # enum only in Phase 0; not modeled
AIR_TACTICAL
LEAD_PLANE
ASM
```

Do not treat all helicopters or all airtankers as interchangeable. Homogeneous subtypes may be grouped, but each subtype keeps its nominal payload and capabilities.

### Airtanker ICS types (CISRM 2026 p.91, verified)

| Catalog item | Capacity (minimum) | ICS type |
|---|---|---|
| VLAT | 6,000+ gal | 1 |
| 1 | 3,000–5,999 gal | 1 |
| 2 | 1,800–2,999 gal | 2 |
| 3 | 800–1,799 gal | 3 |
| 4 | up to 799 gal | 4 |

Use as a validation check: an airtanker's `nominal_payload_gallons` must fall in its declared type's range.

### Aircraft status values

```text
AVAILABLE_AT_BASE
AVAILABLE_AWAY_FROM_BASE
COMMITTED
ON_INCIDENT
EN_ROUTE_TO_INCIDENT
EN_ROUTE_TO_BASE
RELOADING
REFUELING
CREW_CHANGE
DELAYED
MAINTENANCE
OUT_OF_SERVICE
UNKNOWN
```

Status changes units announce (CISRM p.76): brought on / down-staffed, out of service mechanical / back in service, visibility conditions, on delay with expected time.

Only `AVAILABLE_AT_BASE` automatically uses `home_base_id` as starting location. All other statuses require a current location, destination, or explicit exclusion from allocation.

**Solver consumes only derived fields:** `current_location`, `available_at`, `divertibility`, `current_assignment`, `remaining_duty_minutes`. The status enum is for display and audit.

### Delivery-system values

```text
BUCKET
FIXED_TANK_GROUND_FILL
FIXED_TANK_SNORKEL
AIRTANKER_FIXED_TANK
SCOOPER              # enum only in Phase 0
NONE
```

### Mission-capability values

```text
WATER_DROP
RETARDANT_DROP
CREW_TRANSPORT
CARGO
HOIST_RESCUE
AERIAL_IGNITION
AIR_TACTICAL_SUPERVISION
LEAD_PLANE
HELICOPTER_COORDINATION
NIGHT_OPERATIONS
```

## 3. Base and service-site fields

| Field | Type | Required | Description |
|---|---|---:|---|
| `site_id` | string | Yes | Unique identifier (use FAA identifier for airports, e.g. `HMT`). |
| `site_name` | string | Yes | Human-readable name. |
| `site_type` | enum | Yes | See site types. |
| `latitude` / `longitude` | number | Yes | Airports: from public FAA airport data, source recorded. |
| `operational_status` | enum | Yes | `OPEN`, `LIMITED`, `CLOSED`, `UNKNOWN`. |
| `status_as_of` | ISO-8601 datetime | Yes | Time status confirmed. |
| `temporary_site` | boolean | Yes | Portable tanks, mobile retardant bases. |
| `available_materials` | enum array | Yes | Water, foam, gel, retardant, fuel. |
| `approved_aircraft_codes` | string array | No | Airtanker/reload bases: CISRM p.107 codes `S2` (CAL FIRE airtanker), `L` (LAT), `M` (MAFFS), `S` (SEAT), `V` (VLAT). |
| `compatible_aircraft_categories` | enum array | Yes | Derived from approved codes where present. |
| `compatible_aircraft_models` | string array | No | Model-specific limits. |
| `maximum_helicopter_type` | string | No | Largest helicopter type a dip/landing site supports. |
| `service_rate_gallons_per_minute` | number | No | Pumping/loading rate. |
| `simultaneous_aircraft_capacity` | integer | No | Service positions. |
| `availability_windows` | array of {start, end, materials} | No | e.g. "out of retardant until 1400". Hard constraint. |
| `restrictions` | string array | Yes | Environmental, airspace, equipment, local. |
| `source_ids` | string array | Yes | Supporting sources. |
| `field_sources` | object | No | Per-field overrides. |
| `assumption_flags` | string array | Yes | Unverified or modeled values. |

### Site-type values

```text
HOME_BASE
HELITACK_BASE
HELIBASE
HELISPOT
AIRTANKER_BASE
AIRTANKER_RELOAD_BASE
WATER_DIP_SITE
PORTABLE_WATER_TANK
RETARDANT_RELOAD_SITE
MOBILE_RETARDANT_BASE      # CISRM p.98
FUEL_SITE                  # type only in Phase 0; no constraints
MAINTENANCE_SITE           # type only in Phase 0; no constraints
INCIDENT
```

### Site-routing rules

1. Bucket helicopters refill water at compatible `WATER_DIP_SITE` or `PORTABLE_WATER_TANK`.
2. Snorkel helicopters refill water at compatible dip sites.
3. Ground-fill helicopters require a suitable ground loading location.
4. Retardant-capable helicopters require a prepared retardant source; a water dip site is not sufficient.
5. Fixed-wing airtankers use an approved, compatible airtanker/reload base per `approved_aircraft_codes`.
6. **VLATs reload only at bases approved for VLAT (code `V`)** — CISRM p.91, p.107.
7. Helibases are not automatically water or retardant sources.
8. Refueling and payload replenishment are separate operations and may occur at different locations.

## 4. Incident fields

| Field | Type | Required | Description |
|---|---|---:|---|
| `incident_id` | string | Yes | Unique identifier. |
| `incident_name` | string | Yes | Operational name. |
| `latitude` / `longitude` | number | Yes | Incident location. |
| `jurisdiction` | string | Yes | Controlling jurisdiction/agency. |
| `incident_priority` | integer or enum | Yes | Allocation priority. |
| `attack_phase` | enum | Yes | `INITIAL_ATTACK` or `EXTENDED_ATTACK`. |
| `requested_missions` | enum array | Yes | Water, retardant, supervision, transport, etc. |
| `requested_aircraft_types` | array | No | Dispatcher's order; satisfaction scored separately. |
| `requested_delivery_gallons` | number | No | When modeled. |
| `aircraft_currently_assigned` | string array | Yes | Already assigned. |
| `aircraft_currently_over_incident` | string array | Yes | In the fire traffic area. |
| `congested_or_wui` | boolean | Yes | Congested/urban-interface trigger. |
| `visibility_condition` | enum | Yes | `GOOD`, `MARGINAL`, `POOR`, `UNKNOWN`. |
| `turbulence_or_weather_complexity` | boolean | Yes | Supervision trigger. |
| `night_ops_authorized` | boolean | Yes | Night request initiated by IC/aerial supervisor and approved (CISRM p.97). Default `false`. |
| `supervision_requested_by` | enum array | No | Airtanker, ATGS, Lead, ATCO, ASM that requested supervision. |
| `no_divert_aircraft_ids` | string array | Yes | Aircraft protected by an IC No Divert (CISRM p.79). |
| `source_ids` | string array | Yes | Sources for incident information. |
| `status_as_of` | ISO-8601 datetime | Yes | Time inputs confirmed. |

Removed from v0.1: `planned_simultaneous_aircraft_count` (supervision triggers are evaluated against the **plan**, not an input count). `daylight_window_status` is now derived from `official_light_times` and the plan's drop times.

## 5. Aerial supervision

### Supervision resources

| Field | Type | Required | Description |
|---|---|---:|---|
| `supervision_resource_id` | string | Yes | Aircraft/resource identifier. |
| `supervision_role` | enum | Yes | `ATGS`, `LEAD`, `ASM`, `ATCO`, `HLCO`. An ASM can perform Lead and ATGS duties simultaneously (CISRM p.90). |
| `current_status` | enum | Yes | Aircraft status values. |
| `current_location_id` | string | No | Current location. |
| `available_at` | ISO-8601 datetime | No | Earliest availability. |
| `endorsements` | string array | Yes | `VLAT_LEAD`, `MAFFS_LEAD`, etc. |
| `supported_operation_types` | enum array | Yes | Fixed-wing, rotor-wing, mixed. |
| `source_ids` | string array | Yes | Supporting sources. |

### Definitions (CISRM p.88, verified)

- **Required:** supervisory resource *shall be over* the incident when air tactical operations are conducted.
- **Ordered:** supervisory resource *shall be ordered*; operations may continue while it is en route or on order, and may continue if it is unavailable.
- **Over:** flying above or holding adjacent to the incident.
- **Assigned To:** allocated to the incident; may be flying to/from or on hold at a ground site.

### Requirement states

```text
NOT_REQUIRED
RECOMMENDED
ORDER_REQUIRED
ORDERED_EN_ROUTE
OVERHEAD_REQUIRED
OVERHEAD_PRESENT
NONCOMPLIANT
UNKNOWN
```

### Rule representation

Each rule is data:

```yaml
rule_id: CISRM2026_VLAT
trigger: "plan assigns a VLAT to the incident"
requirement:
  any_of: [LEAD, ASM]          # disjunction of roles
  endorsement: VLAT_LEAD
severity: OVERHEAD_REQUIRED    # RECOMMENDED | ORDER_REQUIRED | OVERHEAD_REQUIRED
jurisdiction: CALIFORNIA_INTERAGENCY
source: {source_id: CA_CISRM_2026, page: 89}
```

"Required if no ATGS" / "Required if no Lead/ATCO/ASM" means **either role satisfies the rule** → `any_of`.

### Supervision rules (CISRM 2026 pp.89–90, verified)

| Rule | Trigger | Requirement | Severity |
|---|---|---|---|
| General | 3+ aircraft over/assigned to incident (per plan) | Aerial supervision over/assigned | `RECOMMENDED` ("should") |
| Not IA rated | Airtanker not IA rated | Lead/ATCO/ASM | `OVERHEAD_REQUIRED` |
| MAFFS | MAFFS assigned | MAFFS-endorsed Lead/ASM | `OVERHEAD_REQUIRED` |
| VLAT | VLAT assigned | VLAT-endorsed Lead/ASM | `OVERHEAD_REQUIRED` |
| Requested | Requested by airtanker, ATGS, Lead, ATCO, or ASM | Lead/ATCO/ASM **and** ATGS | `OVERHEAD_REQUIRED` |
| Foreign govt airtanker | Foreign government airtanker assigned | any_of [Lead/ATCO/ASM, ATGS] | `OVERHEAD_REQUIRED` |
| Low light (multi-engine) | Multi-engine airtanker retardant drop between sunrise−30 and sunrise+30, or sunset−30 and sunset+30 | any_of [Lead/ATCO/ASM, ATGS] | `OVERHEAD_REQUIRED` |
| SEAT daylight | SEAT | On the ground by official sunset + 30 min | **Hard constraint** (not a supervision rule) |
| Level 2 SEAT | Level 2 SEAT over incident with >1 other tactical aircraft | any_of [Lead/ATCO/ASM, ATGS] | `OVERHEAD_REQUIRED` |
| Congested/WUI | Retardant drops in congested/urban-interface areas | Lead/ATCO/ASM: Order; ATGS may be used if no Lead | `ORDER_REQUIRED` |
| Weather | Marginal weather, poor visibility, or turbulence | Lead/ATCO/ASM and ATGS: Order | `ORDER_REQUIRED` |

- The chart **does not apply to Night Aviation Operations** (CISRM p.90 footnote). Night ops are a separate branch gated by `night_ops_authorized`.
- Under the `FEDERAL` profile, the 3+ aircraft rule is stricter (ORDER_REQUIRED) — **UNVERIFIED, confirm in Red Book before enabling.**
- ATGS, Lead/ASM, and HLCO are not interchangeable except where a rule's `any_of` says so.
- `ORDER_REQUIRED` produces an action item in the plan ("order ATGS for X"), never infeasibility.
- Any relaxation is visible in the result and labeled noncompliant/exploratory.

## 6. Allocation policy and objective

### Closest resource baseline (CISRM p.77, p.79, verified)

- IA standard: the resource with the **shortest distance to reach the incident first** is dispatched, regardless of controlling agency.
- New incidents should get the closest available airtanker (divert policy, p.79). IC-declared **No Divert** protects aircraft facing a direct and immediate threat to firefighter or civilian life.

**Every run produces two plans:**
1. **Closest-resource baseline** — standard-practice allocation.
2. **Optimized plan** — value-weighted allocation.

The result reports every deviation from the baseline with its reason. This is the tool's core training/after-action output.

### Objective (optimized plan)

Maximize value-at-risk-weighted capacity deliverable per incident within `evaluation_window_minutes` (from `available_at` + transit + cycle time to nearest compatible refill source), plus a separate term for satisfying `requested_aircraft_types`, minus soft penalties (divert penalty, etc.). All weights `TODO(SME)`.

### Light times

Airtanker dispatch uses the **official sunrise, start-up, cutoff, and sunset times of the airtanker base nearest the fire** (CISRM p.90). These are scenario inputs; astronomically computed times are an assumption-flagged fallback only.

## 7. Source and provenance

### Source record structure

```json
{
  "source_id": "CA_CISRM_2026",
  "authority": "California Interagency",
  "document_title": "2026 California Interagency Standards for Resource Mobilization",
  "document_version": "2026",
  "publication_date": "2026",
  "url": "https://gacc.nifc.gov/oscc/CISRM/2026/2026_CISRM_Full_Document.pdf",
  "page_or_section": "Chapter 50 — cite per rule (see Section 8)",
  "jurisdiction": "California interagency",
  "source_type": "PRIMARY_PUBLIC_GUIDANCE",
  "retrieved_at": "2026-09-23",
  "verification_status": "VERIFIED",
  "supports_fields": ["aircraft_status", "aerial_supervision", "airtanker_capacity", "reload_base_compatibility", "closest_resource", "divert_policy", "light_times", "night_ops"],
  "notes": ""
}
```

Required fields: `source_id`, `authority`, `document_title`, `document_version`, `publication_date`, `url`, `page_or_section`, `jurisdiction`, `source_type`, `retrieved_at`, `verification_status`, `supports_fields`, `notes`.

### Source-type values

```text
PRIMARY_PUBLIC_GUIDANCE
AGENCY_AIRCRAFT_SPECIFICATION
TRAINING_GUIDANCE
LIVE_OPERATIONAL_STATUS
LOCAL_POLICY
USER_PROVIDED
MODEL_ASSUMPTION
DERIVED_VALUE
SYNTHETIC_SCENARIO
PUBLIC_DATASET          # e.g. FAA airport coordinates
```

### Field-level source mapping and derived values

Each record inherits `default_field_source`; `field_sources` lists only overrides. Calculated values retain inputs and method:

```json
{
  "effective_payload_gallons": 850,
  "payload_basis": "ASSUMED",
  "calculation_method": "nominal_payload_gallons * payload_adjustment_factor",
  "calculation_inputs": {"nominal_payload_gallons": 1000, "payload_adjustment_factor": 0.85},
  "field_sources": {
    "nominal_payload_gallons": ["CALFIRE_S70_SPEC"],
    "payload_adjustment_factor": ["MODEL_ASSUMPTION_002"]
  }
}
```

## 8. Source catalog

### `CA_CISRM_2026` — VERIFIED

URL: https://gacc.nifc.gov/oscc/CISRM/2026/2026_CISRM_Full_Document.pdf

| Supports | Location |
|---|---|
| Closest resource concept (IA) | Ch.10 p.9; Ch.50 p.77 |
| Aircraft status changes to announce | Ch.50 p.76 |
| Divert / No Divert | Ch.50 p.79 |
| Required / Ordered / Over / Assigned definitions | Ch.50 p.88 |
| 3+ aircraft rule; supervision requirements chart | Ch.50 pp.89–90 |
| ASM definition; night-ops exclusion; official light times | Ch.50 p.90 |
| Airtanker ICS types; VLAT reload restriction | Ch.50 p.91 |
| Night Aviation Operations | Ch.50 p.97 |
| Mobile Retardant Base | Ch.50 p.98 |
| Airtanker bases, reload bases, approved-aircraft codes | Ch.50 p.107 |
| MAFFS operating bases | Ch.50 p.108 |

### `NIFC_RED_BOOK_2026` — UNVERIFIED

URL: https://www.nifc.gov/sites/default/files/redbook-files/RedBook_Final_Errata_1.pdf
Expected: aerial supervision chapter; federal 3-aircraft ordering rule; ATGS/ASM/Lead/HLCO roles. **Confirm chapter and page.**

### `NWCG_S270_HELICOPTER_OPERATIONS` — UNVERIFIED

URL: https://training.nwcg.gov/dl/s270/s-270-sw.pdf
Expected: bucket dipping, snorkel filling, ground filling. **Confirm page.**

### `CALFIRE_S70_SPEC` — UNVERIFIED

URL: https://www.fire.ca.gov/what-we-do/fire-protection/aviation-program/cal-fire-s-70
Expected: 1,000 gal nominal payload, night capability, speed, endurance. **Confirm values on page.**

### `CALFIRE_UH1H_SPEC` — UNVERIFIED

URL: https://www.fire.ca.gov/what-we-do/fire-protection/aviation-program/cal-fire-uh-1h
Expected: 324 gal bucket, 360 gal fixed tank, speed, endurance. **Confirm values on page.**

### `FAA_AIRPORT_DATA` — to add

Public FAA airport location data for base coordinates (HMT, RDD, SMX, etc.). Record exact dataset and retrieval date.

## 9. Source precedence

1. Current live dispatch/resource-status data
2. Current controlling agency or jurisdictional policy
3. Current interagency operational standard
4. Aircraft-specific approved specification or load calculation
5. Published nominal aircraft specification
6. User-provided scenario value
7. Explicit model assumption

- Never use a home-base record as proof of current availability there.
- Never replace `effective_payload_gallons` with nominal capacity when a current load calculation exists.
- Never silently substitute a model assumption for missing operational data.
- Never cite an `UNVERIFIED` source as authoritative in output; flag it.

## 10. Phase 0 minimum

- Decision time, evaluation window, jurisdiction profile, official light times
- Aircraft subtype/model, status, location, earliest availability, divertibility, remaining duty
- Nominal payload, delivery system, supported materials, day/night capability, IA rating, SEAT level
- Supervision roles, endorsements, `any_of` rule representation evaluated against the plan
- Distinct water-dip, retardant-reload, helibase, and airtanker-base locations; real reload-base compatibility from CISRM p.107
- Closest-resource baseline plan + optimized plan + deviation report
- Default + override field sources; visible assumption flags

## 11. Deferred

- **Phase 5 — rolling-horizon, event-driven re-planning:** triggered by new incident, status change, completed drop, reload, release, diversion, weather restriction, supervision arrival. Includes sortie sequencing, full duty accounting, "must be overhead" timing, changing fire demand.
- Density-altitude payload calculations
- Fuel/maintenance-site logic
- Multi-jurisdiction rule engine beyond `CALIFORNIA_INTERAGENCY` (federal profile pending Red Book verification)
- Scoopers, foam, gel modeling
