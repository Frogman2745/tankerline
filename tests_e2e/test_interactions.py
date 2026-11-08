"""What a visitor does: give an instruction, switch boards, search the SOP, use a phone.

Each test opens its own page, because each one changes what the page shows.
"""

from __future__ import annotations

from conftest import open_page, wait_until_planned


def test_a_dispatcher_instruction_is_applied_attributed_and_partly_refused(
    browser, base_url
) -> None:
    """The whole loop: parse, apply, re-plan, explain -- and refuse what it cannot parse."""
    context, page, problems = open_page(browser, base_url, viewport={"width": 1440, "height": 1000})
    try:
        page.fill("#message", "Hold SYN-AC-000. Also send a helicopter to the moon.")
        page.click("#plan-btn")
        page.wait_for_function(
            "() => document.querySelector('#replay .citation.warn') !== null", timeout=60_000
        )
        wait_until_planned(page)

        aircraft_column = page.locator("#assignments tbody tr td:first-child").all_inner_texts()
        assert not any("SYN-AC-000" in cell for cell in aircraft_column), "the held aircraft flies"

        actions = page.locator("#actions").inner_text()
        assert "NOT UNDERSTOOD" in actions.upper()
        assert "moon" in actions, "an unparsed instruction must be shown, never dropped"

        card = page.locator("#deviations .dev", has_text="SYN-INC-01").first.inner_text()
        assert "SYN-AC-000 is held by dispatcher instruction" in card
        assert "objective requires" not in card

        warning = page.locator("#replay .citation.warn").inner_text()
        assert "UNMODIFIED BOARD" in warning.upper()
        assert problems.items == [], "\n".join(problems.items)
    finally:
        context.close()


def test_switching_boards_replans_and_rescopes_the_expert_panel(browser, base_url, api) -> None:
    context, page, problems = open_page(browser, base_url, viewport={"width": 1440, "height": 1000})
    try:
        case_ids = [c["case_id"] for c in api("/api/replay/13")["cases"]]
        assert case_ids, "seed 13 should carry recorded judgments"

        page.select_option("#board", "13")
        page.wait_for_function(
            "id => document.querySelector('#replay').innerText"
            ".toUpperCase().includes(id.toUpperCase())",
            arg=case_ids[0],
            timeout=60_000,
        )
        assert page.locator("#seed").input_value() == "13"
        assert problems.items == [], "\n".join(problems.items)
    finally:
        context.close()


def test_the_sop_search_answers_honestly_either_way(browser, base_url, api) -> None:
    """With the corpus loaded, answers carry a page citation. Without it, the panel says
    so. Which branch applies is read from /api/meta, so neither can pass for the other."""
    available = api("/api/meta").get("sop_corpus_available")
    context, page, problems = open_page(browser, base_url, viewport={"width": 1440, "height": 1000})
    try:
        page.fill("#sop-q", "Where can a VLAT reload?")
        page.click("#sop-btn")
        page.wait_for_function(
            "() => { const t = document.querySelector('#sop-results').innerText;"
            " return t && !/Searching/.test(t); }",
            timeout=60_000,
        )
        results = page.locator("#sop-results").inner_text()
        if available:
            citations = page.locator("#sop-results .citation:not(.warn)")
            assert citations.count() > 0, results
            assert problems.items == [], "\n".join(problems.items)
        else:
            # The designed degradation: a 503 from the search route, and a card that says
            # what is missing. That one response is expected; anything else is not.
            assert "SOP CORPUS NOT LOADED" in results.upper(), results
            unexpected = [p for p in problems.items if "/api/sop/search" not in p]
            assert unexpected == [], "\n".join(unexpected)
    finally:
        context.close()


def test_a_phone_gets_the_whole_page_without_sideways_scroll(browser, base_url) -> None:
    context, page, problems = open_page(
        browser, base_url, viewport={"width": 375, "height": 812}, is_mobile=True, has_touch=True
    )
    try:
        widths = page.evaluate(
            "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
        )
        assert widths[0] <= widths[1], f"page scrolls sideways: {widths}"
        banner = page.locator(".banner").bounding_box()
        assert banner and banner["height"] < 120, f"the safety banner eats the screen: {banner}"
        assert page.locator("#replay .judgment").count() > 0
        assert page.locator("#timeline .tl-sortie").count() > 0
        # Every control a thumb has to hit meets the 44px target.
        for selector in ("#plan-btn", ".seg button"):
            box = page.locator(selector).first.bounding_box()
            assert box and box["height"] >= 44, (selector, box)
        assert problems.items == [], "\n".join(problems.items)
    finally:
        context.close()
