"""Render full-page screenshots for mockup-2 (the long conversation flow)."""

from pathlib import Path
from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
CHROMIUM = r"C:\Users\Administrator\AppData\Local\ms-playwright\chromium-1223\chrome-win64\chrome.exe"

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROMIUM)
    # Full-page render of mockup-2 at tall viewport to show complete conversation
    src = HERE / "mockup-2-roundtable.html"
    out = HERE / "mockup-2-roundtable-full.png"
    page = browser.new_page(
        viewport={"width": 1280, "height": 1700}, device_scale_factor=2
    )
    page.goto(src.resolve().as_uri(), wait_until="networkidle")
    # Inject CSS to let body expand naturally (override flex:1 / overflow)
    page.add_style_tag(
        content="""
      html, body { height: auto !important; overflow: visible !important; }
      .chat { overflow: visible !important; }
      .composer { position: relative !important; }
    """
    )
    page.evaluate("document.querySelectorAll('.mockup-tag').forEach(e=>e.remove())")
    page.screenshot(path=str(out), full_page=True, omit_background=False)
    page.close()
    print("  ✓ mockup-2-roundtable-full.png")

    # Also do full-page for mockup-1 and mockup-4 for richer context
    for src_name, out_name in [
        ("mockup-1-empty.html", "mockup-1-empty-full.png"),
        ("mockup-4-drawer.html", "mockup-4-drawer-full.png"),
    ]:
        src = HERE / src_name
        out = HERE / out_name
        page = browser.new_page(
            viewport={"width": 1280, "height": 800}, device_scale_factor=2
        )
        page.goto(src.resolve().as_uri(), wait_until="networkidle")
        page.evaluate("document.querySelectorAll('.mockup-tag').forEach(e=>e.remove())")
        page.screenshot(path=str(out), full_page=True, omit_background=False)
        page.close()
        print(f"  ✓ {out_name}")

    browser.close()
print("done.")
