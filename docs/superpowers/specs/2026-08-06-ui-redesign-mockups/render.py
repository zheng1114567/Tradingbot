"""Render the 4 mockup HTML files to PNG using Playwright.

Run with the miniconda python that has playwright + chromium-1223 installed:
  C:/Users/Administrator/miniconda3/python.exe render.py
"""

from pathlib import Path
from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
MOCKUPS = [
    ("mockup-0-cover.html", "mockup-0-cover.png", 1600, 900),
    ("mockup-1-empty.html", "mockup-1-empty.png", 1280, 800),
    ("mockup-2-roundtable.html", "mockup-2-roundtable.png", 1280, 800),
    ("mockup-3-popover.html", "mockup-3-popover.png", 1280, 800),
    ("mockup-4-drawer.html", "mockup-4-drawer.png", 1280, 800),
]

CHROMIUM = r"C:\Users\Administrator\AppData\Local\ms-playwright\chromium-1223\chrome-win64\chrome.exe"

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROMIUM)
    for src_name, out_name, w, h in MOCKUPS:
        src = HERE / src_name
        out = HERE / out_name
        page = browser.new_page(
            viewport={"width": w, "height": h}, device_scale_factor=2
        )
        page.goto(src.resolve().as_uri(), wait_until="networkidle")
        # Wait for any entrance animations to complete (cover HTML has ~5.5s delays)
        if "cover" in src_name:
            page.wait_for_timeout(7000)
        else:
            page.wait_for_timeout(500)
        # Remove the mockup-tag corner label so the screenshot is cleaner (it's a meta marker)
        page.evaluate("document.querySelectorAll('.mockup-tag').forEach(e=>e.remove())")
        page.screenshot(path=str(out), full_page=False, omit_background=False)
        page.close()
        print(f"  ✓ {out_name}")
    browser.close()
print("done.")
