"""The opening board, as a visitor sees it: every panel renders what the server computed.

Read-only checks on ONE shared page load (see conftest for why). The last test in this
file asserts nothing went wrong across all of them, so it must stay last.
"""

from __future__ import annotations

from conftest import OPENING_SEED

OPTIMIZED_STROKE = "#2bb892"
BASELINE_STROKE = "#8b95a6"


def _count(page, selector: str) -> int:
    return page.locator(selector).count()


def test_the_plan_solves_and_the_headline_matches_the_server(loaded, api) -> None:
    page, _ = loaded
    plan = api("/api/plan", {"seed": OPENING_SEED})["result"]["optimized_plan"]

    status = page.locator("#status").inner_text()
    assert plan["solver_status"] in status, status
    shown = page.locator("#plan-summary .metric .value").first.inner_text().strip()
    assert shown == str(len(plan["assignments"])), (shown, len(plan["assignments"]))


def test_every_assignment_is_a_row_in_the_table(loaded, api) -> None:
    page, _ = loaded
    plan = api("/api/plan", {"seed": OPENING_SEED})["result"]["optimized_plan"]
    assert plan["assignments"], "the opening board should assign aircraft"
    assert _count(page, "#assignments tbody tr") == len(plan["assignments"])
    table = page.locator("#assignments").inner_text()
    for assignment in plan["assignments"]:
        assert assignment["aircraft_id"] in table


def test_the_schematic_draws_a_route_for_every_assignment(loaded, api) -> None:
    page, _ = loaded
    result = api("/api/plan", {"seed": OPENING_SEED})["result"]
    optimized = {
        (a["aircraft_id"], a["incident_id"]) for a in result["optimized_plan"]["assignments"]
    }
    baseline = {
        (a["aircraft_id"], a["incident_id"]) for a in result["baseline_plan"]["assignments"]
    }

    assert _count(page, f'#map line[stroke="{OPTIMIZED_STROKE}"]') == len(optimized)
    assert _count(page, f'#map line[stroke="{BASELINE_STROKE}"]') == len(baseline - optimized)
    assert page.locator("#map svg").get_attribute("aria-label"), "the schematic needs a text label"


def test_the_map_toggle_draws_each_plan_on_its_own(loaded, api) -> None:
    """Standard practice on its own must draw EVERY baseline route, not only the
    ones the optimizer dropped -- the difference between a comparison and a ghost."""
    page, _ = loaded
    result = api("/api/plan", {"seed": OPENING_SEED})["result"]
    n_optimized = len(result["optimized_plan"]["assignments"])
    n_baseline = len(result["baseline_plan"]["assignments"])

    expected = {
        "optimized": (n_optimized, 0),
        "baseline": (0, n_baseline),
    }
    for view, (want_optimized, want_baseline) in expected.items():
        page.locator(f'.seg button[data-view="{view}"]').click()
        assert (
            page.locator(f'.seg button[data-view="{view}"]').get_attribute("aria-pressed") == "true"
        )
        got = (
            _count(page, f'#map line[stroke="{OPTIMIZED_STROKE}"]'),
            _count(page, f'#map line[stroke="{BASELINE_STROKE}"]'),
        )
        assert got == (want_optimized, want_baseline), (view, got)

    page.locator('.seg button[data-view="both"]').click()


def test_the_timeline_draws_every_sortie_the_plan_counts(loaded, api) -> None:
    page, _ = loaded
    plan = api("/api/plan", {"seed": OPENING_SEED})["result"]["optimized_plan"]
    expected = sum(a["sorties_in_window"] for a in plan["assignments"])
    assert expected > 0
    assert _count(page, "#timeline .tl-sortie") == expected
    # One unit in the drawing must be one pixel on screen, so the 10px labels are 10px.
    # Compared against the VIEWBOX, not the width attribute: the first draft compared
    # against the attribute, and a viewBox doubled behind an unchanged attribute -- every
    # label at half size -- passed it.
    svg = page.locator("#timeline svg")
    rendered = svg.evaluate("s => s.getBoundingClientRect().width")
    viewbox_width = float(svg.get_attribute("viewBox").split()[2])
    assert abs(rendered - viewbox_width) < 1.5, (
        f"the timeline is scaled {rendered / viewbox_width:.2f}x; its labels are not the size "
        "they claim"
    )


def test_every_recorded_judgment_is_shown_with_its_provenance(loaded, api) -> None:
    page, _ = loaded
    replay = api(f"/api/replay/{OPENING_SEED}")
    judgments = [j for case in replay["cases"] for j in case["judgments"]]
    assert judgments, "seed 100 is the board the SME judged blind"

    assert _count(page, "#replay .judgment") == len(judgments)
    disagreed = sum(j["outcome"] == "DISAGREED" for j in judgments)
    assert _count(page, "#replay .judgment.o-disagreed") == disagreed
    # The authorship chips are the point of the panel, not decoration.
    counted = sum(j["counts_toward_headline"] for j in judgments)
    assert _count(page, "#replay .chip.counts") == counted


def test_every_deviation_is_a_card(loaded, api) -> None:
    page, _ = loaded
    deviations = api("/api/plan", {"seed": OPENING_SEED})["result"]["deviations"]
    assert _count(page, "#deviations .dev") == len(deviations)
    for deviation in deviations:
        card = page.locator("#deviations .dev", has_text=deviation["incident_id"]).first
        assert deviation["reason"] in card.inner_text()


def test_held_aircraft_and_rules_reflect_the_plan(loaded, api) -> None:
    page, _ = loaded
    plan = api("/api/plan", {"seed": OPENING_SEED})["result"]["optimized_plan"]

    held = plan["held_aircraft"]
    if held:
        assert _count(page, "#held .citation") == len(held)
    else:
        assert "No aircraft is committed" in page.locator("#held").inner_text()

    rows = plan["rule_evaluations"]
    assert rows, "a plan with no rule evaluations was never checked for supervision"
    fired = [r for r in rows if r["status"] != "NOT_TRIGGERED"]
    assert _count(page, "#rules tbody tr") == len(fired or rows)
    assert (
        f"{len(fired)} of {len(rows)} evaluations triggered" in page.locator("#rules").inner_text()
    )


def test_the_typeface_and_the_page_furniture_load(loaded) -> None:
    page, _ = loaded
    assert page.evaluate("document.fonts.check('600 20px \"IBM Plex Mono\"')")
    assert page.evaluate("document.fonts.check('400 13px \"IBM Plex Sans\"')")
    assert _count(page, "h2.sec") == 5
    assert _count(page, ".secnav a") == 5
    assert page.locator(".banner").inner_text().upper().startswith("NOT FOR OPERATIONAL USE")


def test_nothing_failed_while_a_visitor_used_the_page(loaded) -> None:
    """MUST STAY LAST. Console errors, uncaught exceptions and failed requests across
    every check above -- the failures a visitor never sees reported."""
    _, problems = loaded
    assert problems.items == [], "\n".join(problems.items)
