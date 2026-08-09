"""Playwright DOM 检查: demo 结束后各组件是否渲染."""
import time
from playwright.sync_api import sync_playwright

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
BASE = "http://127.0.0.1:8899"

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROME)
    page = browser.new_page(viewport={"width": 1600, "height": 1000})
    page.goto(f"{BASE}/?demo=1&_t={int(time.time())}", wait_until="networkidle")
    deadline = time.time() + 90
    while time.time() < deadline:
        if page.query_selector("text=报告总结"):
            time.sleep(2)
            break
        time.sleep(2)

    checks = {
        "user_msg": page.query_selector(".msg.user"),
        "think_card": page.query_selector(".think-card"),
        "role_cards_count": len(page.query_selector_all(".role-card")),
        "role_card_expanded": len(page.query_selector_all('.role-card[data-expanded="true"]')),
        "round_divider": len(page.query_selector_all(".round-divider")),
        "mod_questions": page.query_selector(".mod-questions"),
        "mq_items": len(page.query_selector_all(".mq-item")),
        "verdict_card": page.query_selector(".verdict-card"),
        "verdict_metrics": len(page.query_selector_all(".verdict-metric")),
        "composer": page.query_selector("#composerTextarea"),
        "sidebar": page.query_selector("#sidebar"),
        "sidebar_convs": len(page.query_selector_all(".sb-conv")),
        "welcome": page.query_selector(".welcome-block"),
        "js_errors": len(page.evaluate("window.__errors || []")),
    }
    # 收集 console error
    page.on("console", lambda m: print("CONSOLE:", m.type, m.text[:200]) if m.type in ("error", "warning") else None)
    print("=== DOM CHECK ===")
    for k, v in checks.items():
        print(f"{k}: {v}")

    # 也检查 role card 是否可见 (bounding box)
    rc = page.query_selector_all(".role-card")
    if rc:
        print("first role card box:", rc[0].bounding_box())
        print("role card head text:", rc[0].inner_text()[:120].replace("\n", " | "))
    browser.close()
