"""Compare docs/DATA_SPEC.md against the code, field by field and value by value.

    python scripts/check_data_spec.py

Mechanical, on purpose. A gap analysis done by reading two documents side by side finds
the differences the reader was already looking for; this one enumerates every field and
enum value the spec declares and asks the model whether it exists. The interesting output
is the part a human then has to judge -- a field that is MISSING might be deliberate, and
this script has no opinion about that.

Verdicts are per item: MATCHES (present), MISSING (declared, absent), EXTRA (present in
code, not declared in the spec). EXTRA is reported because a field nobody specified is
where unreviewed assumptions accumulate.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SPEC = REPO / "docs" / "DATA_SPEC.md"


def spec_text() -> str:
    return SPEC.read_text(encoding="utf-8")


def fields_in_table(section_heading: str, text: str) -> list[str]:
    """Field names from the first markdown table under a heading."""
    start = text.index(section_heading)
    nxt = text.find("\n## ", start + 1)
    block = text[start : nxt if nxt != -1 else len(text)]

    names: list[str] = []
    for line in block.splitlines():
        match = re.match(r"^\|\s*`([^`]+)`\s*\|", line)
        if match:
            for part in match.group(1).split(" / "):
                names.append(part.strip())
    return names


def enum_block(label: str, text: str) -> list[str]:
    """Values from the fenced text block following a heading."""
    start = text.index(label)
    fence = text.index("```text", start)
    end = text.index("```", fence + 7)
    return [
        line.split("#")[0].strip()
        for line in text[fence + 7 : end].splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def model_fields(model) -> set[str]:
    return set(model.model_fields.keys())


def enum_values(enum_cls) -> set[str]:
    return {member.value for member in enum_cls}


def report(title: str, declared: list[str], present: set[str], *, show_extra: bool = True):
    declared_set = {d for d in declared if d}
    missing = sorted(declared_set - present)
    extra = sorted(present - declared_set)

    status = (
        "MATCHES" if not missing else ("PARTIAL" if len(missing) < len(declared_set) else "MISSING")
    )
    present_count = len(declared_set) - len(missing)
    print(f"\n{title}")
    print(f"  verdict: {status}   ({present_count}/{len(declared_set)} declared present)")
    if missing:
        print(f"  MISSING from code : {', '.join(missing)}")
    if extra and show_extra:
        print(f"  EXTRA in code     : {', '.join(extra)}")


def main() -> int:
    text = spec_text()

    from tankerline.domain import enums
    from tankerline.domain.aircraft import Aircraft
    from tankerline.domain.incident import Incident
    from tankerline.domain.scenario import Scenario
    from tankerline.domain.site import Site
    from tankerline.domain.supervision import SupervisionResource

    print("DATA_SPEC v0.2 vs code")
    print("=" * 72)

    report(
        "§1 Scenario fields", fields_in_table("## 1. Scenario fields", text), model_fields(Scenario)
    )
    report(
        "§2 Aircraft fields", fields_in_table("## 2. Aircraft fields", text), model_fields(Aircraft)
    )
    report(
        "§3 Site fields",
        fields_in_table("## 3. Base and service-site fields", text),
        model_fields(Site),
    )
    report(
        "§4 Incident fields", fields_in_table("## 4. Incident fields", text), model_fields(Incident)
    )
    report(
        "§5 Supervision resource fields",
        fields_in_table("## 5. Aerial supervision", text),
        model_fields(SupervisionResource),
    )

    print("\n" + "-" * 72)
    print("ENUM VALUES")

    report(
        "§2 Aircraft categories",
        enum_block("### Aircraft category values", text),
        enum_values(enums.AircraftCategory),
    )
    report(
        "§2 Aircraft status",
        enum_block("### Aircraft status values", text),
        enum_values(enums.AircraftStatus),
    )
    report(
        "§2 Delivery systems",
        enum_block("### Delivery-system values", text),
        enum_values(enums.DeliverySystem),
    )
    report(
        "§2 Mission capabilities",
        enum_block("### Mission-capability values", text),
        enum_values(enums.MissionCapability),
    )
    report("§3 Site types", enum_block("### Site-type values", text), enum_values(enums.SiteType))
    report(
        "§5 Requirement states",
        enum_block("### Requirement states", text),
        enum_values(enums.RequirementStatus),
    )

    print("\n" + "-" * 72)
    print("SUPERVISION RULES (spec §5 table vs config/supervision_rules.yaml)")

    import yaml

    rules = yaml.safe_load((REPO / "config" / "supervision_rules.yaml").read_text(encoding="utf-8"))
    coded = {r["rule_id"]: r for r in rules["rules"]}

    # The spec names rules in prose; map them to rule_ids by their trigger.
    expected = {
        "General (3+ aircraft)": ("CA_GENERAL_THREE_PLUS", "RECOMMENDED"),
        "Not IA rated": ("CA_NOT_IA_RATED", "OVERHEAD_REQUIRED"),
        "MAFFS": ("CA_MAFFS", "OVERHEAD_REQUIRED"),
        "VLAT": ("CA_VLAT", "OVERHEAD_REQUIRED"),
        "Requested": ("CA_REQUESTED", "OVERHEAD_REQUIRED"),
        "Foreign govt airtanker": ("CA_FOREIGN_GOVERNMENT", "OVERHEAD_REQUIRED"),
        "Low light (multi-engine)": ("CA_LOW_LIGHT_MULTI_ENGINE", "OVERHEAD_REQUIRED"),
        "Level 2 SEAT": ("CA_LEVEL_2_SEAT", "OVERHEAD_REQUIRED"),
        "Congested/WUI": ("CA_CONGESTED_WUI_RETARDANT", "ORDER_REQUIRED"),
        "Weather": ("CA_WEATHER_COMPLEXITY", "ORDER_REQUIRED"),
    }

    for label, (rule_id, severity) in expected.items():
        if rule_id not in coded:
            print(f"  MISSING  {label}: no rule {rule_id}")
            continue
        actual = coded[rule_id]["severity"]
        mark = "MATCHES " if actual == severity else "CONFLICT"
        detail = "" if actual == severity else f"  spec says {severity}, code says {actual}"
        print(f"  {mark} {label:<26} {rule_id}{detail}")

    print(
        f"\n  rules in code not in the spec table: "
        f"{sorted(set(coded) - {v[0] for v in expected.values()}) or 'none'}"
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
