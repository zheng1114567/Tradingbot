"""分滚动位置截图: .thread 内部滚动, 截取三段 (顶部圆桌 / 追问 / 报告)."""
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

    # 滚动到顶部: 用户消息 + 5 角色卡
    page.evaluate("document.getElementById('chatScroll').scrollTop = 0")
    time.sleep(0.6)
    page.screenshot(path="tmp-ui-qa/s1-top-roundtable.png")
    print("s1 saved")

    # 滚动到 Moderator 追问
    page.evaluate("document.querySelector('.mod-questions')?.scrollIntoView({block:'start'})")
    time.sleep(0.6)
    page.screenshot(path="tmp-ui-qa/s2-moderator-questions.png")
    print("s2 saved")

    # 滚动到底部: 报告卡
    page.evaluate("document.getElementById('chatScroll').scrollTop = 1e9")
    time.sleep(0.6)
    page.screenshot(path="tmp-ui-qa/s3-report.png")
    print("s3 saved")

    # 展开一张角色卡看 markdown 渲染
    page.evaluate("document.querySelector('.role-card')?.click()")
    time.sleep(0.4)
    page.evaluate("document.getElementById('chatScroll').scrollTop = 0")
    time.sleep(0.4)
    page.screenshot(path="tmp-ui-qa/s4-rolecard-expanded.png")
    print("s4 saved")

    browser.close()
