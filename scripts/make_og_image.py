"""Render the link-preview card (static/og.png) from the running app.

    python scripts/make_og_image.py                      # against http://127.0.0.1:8010
    python scripts/make_og_image.py https://tankerline.fly.dev

WHY A SCRIPT AND NOT A DRAWING. A recruiter usually meets this project as a card in
LinkedIn or a message before they ever click. The card shows the REAL schematic, captured
from the running page, so it cannot drift into advertising something the page no longer
looks like -- re-run this whenever the design changes and commit the result.

Needs the e2e extra: pip install -e ".[e2e]" && python -m playwright install chromium
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "src" / "tankerline" / "api" / "static" / "og.png"

CARD = """<!doctype html>
<html><head><meta charset="utf-8"><base href="{base}/">
<link rel="stylesheet" href="static/fonts.css">
<style>
  html, body {{ margin: 0; width: 1200px; height: 630px; background: #0b0e13; }}
  body {{
    display: grid; grid-template-columns: 470px 1fr; gap: 0;
    font-family: "IBM Plex Sans", system-ui, sans-serif; color: #eef3f8;
    background:
      repeating-linear-gradient(0deg, rgba(174,201,232,.03) 0 1px, transparent 1px 48px),
      repeating-linear-gradient(90deg, rgba(174,201,232,.03) 0 1px, transparent 1px 48px),
      #0b0e13;
  }}
  .left {{ padding: 64px 40px 52px 64px; display: flex; flex-direction: column; }}
  .wm {{ font: 600 54px/1 "IBM Plex Mono", monospace; letter-spacing: .14em; }}
  .wm b {{ color: #2bb892; font-weight: 600; }}
  .tag {{ margin-top: 30px; font-size: 27px; line-height: 1.32; color: #eef3f8; font-weight: 500; }}
  .sub {{ margin-top: 18px; font-size: 19px; line-height: 1.45; color: #aab7c7; }}
  .by {{ margin-top: auto; font-size: 18px; color: #7b8a9e; }}
  .by strong {{ color: #aab7c7; font-weight: 600; }}
  .chip {{ display: inline-block; margin-bottom: 14px; padding: 5px 11px; border-radius: 999px;
           border: 1px solid #5c4511; color: #fab219; font: 600 13px "IBM Plex Mono", monospace;
           letter-spacing: .08em; }}
  .right {{ padding: 36px 36px 36px 0; display: flex; align-items: center; }}
  .right img {{ width: 100%; height: 558px; object-fit: cover; object-position: 50% 30%;
               border-radius: 12px; border: 1px solid #2a3340;
               box-shadow: 0 20px 50px -20px rgba(0,0,0,.8); }}
</style></head>
<body>
  <div class="left">
    <div class="wm">TANKER<b>LINE</b></div>
    <div class="tag">Which aircraft fight which wildfire &mdash;
      proposed by a solver, decided by a human.</div>
    <div class="sub">CP-SAT optimization under California&rsquo;s supervision rules. Every
      deviation explained. Scored against an air base manager&rsquo;s blind judgments.</div>
    <div class="by"><span class="chip">PORTFOLIO DEMO &middot; SYNTHETIC DATA</span><br>
      Built by <strong>Nick Marnocha</strong>, former CAL FIRE air base manager</div>
  </div>
  <div class="right"><img src="data:image/png;base64,{map_png}" alt=""></div>
</body></html>
"""


def main(argv: list[str]) -> int:
    base = (argv[1] if len(argv) > 1 else "http://127.0.0.1:8010").rstrip("/")
    with sync_playwright() as p:
        browser = p.chromium.launch()

        # 1. The real schematic, as a visitor sees it.
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, device_scale_factor=2)
        page.goto(base + "/", wait_until="domcontentloaded")
        page.wait_for_function(
            "() => document.querySelectorAll('#map .assignment-line').length > 0",
            timeout=60_000,
        )
        page.wait_for_timeout(600)  # let the route fade-in finish
        map_png = base64.b64encode(page.locator("#map").screenshot()).decode()

        # 2. The card around it.
        card = browser.new_page(viewport={"width": 1200, "height": 630})
        card.set_content(CARD.format(base=base, map_png=map_png), wait_until="networkidle")
        card.evaluate("document.fonts.ready")
        card.screenshot(path=str(OUT), type="png")
        browser.close()

    print(f"wrote {OUT.relative_to(REPO)} ({OUT.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
