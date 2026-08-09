"""Playwright 截图: demo 模式完整播放后抓取最终 UI 状态 (全页 + 空态)."""
import sys, time
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8899"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROME)

    # 1) 空态 (welcome)
    page = browser.new_page(viewport={"width": 1600, "height": 1000})
    page.goto(f"{BASE}/?_t={int(time.time())}", wait_until="networkidle")
    time.sleep(2)
    page.screenshot(path="tmp-ui-qa/current-welcome.png", full_page=False)
    print("saved current-welcome.png")

    # 2) demo 完整流
    page.goto(f"{BASE}/?demo=1&_t={int(time.time())}", wait_until="networkidle")
    deadline = time.time() + 90
    seen = {"report": False}
    while time.time() < deadline:
        if page.query_selector("text=报告总结"):
            time.sleep(3)
            seen["report"] = True
            break
        time.sleep(2)
    page.screenshot(path="tmp-ui-qa/current-final.png", full_page=True)
    print("report card found:", seen["report"])
    browser.close()
