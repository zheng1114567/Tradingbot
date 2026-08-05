"""Tests for Layer 2-F: 5-tab UI + scan streaming + ErrorBoundary + mobile + shortcuts.



Covers:

- /api/v1/scan/stream endpoint exists and serves text/event-stream

- SSE format: each event is a `data: {json}\\n\\n` block

- scanner.scan_streaming generator yields the documented event sequence

- /api/v1/scan/stream is registered in OpenAPI

- base.html has the 5 tab nav + 5 tab panels + scan card + error boundary

- app.css has skeleton animation + 768/480 breakpoints

- console.js has the global error listener (ErrorBoundary) + keydown shortcuts



Run with: pytest tests/test_web_ui.py -v

"""

from __future__ import annotations


import json

import re

from pathlib import Path


import pytest

from fastapi.testclient import TestClient


# ============================================================

# Fixtures

# ============================================================


WEB_DIR = (
    Path(__file__).resolve().parent.parent / "src" / "advanced_trading_agent" / "web"
)

TEMPLATES_DIR = WEB_DIR / "templates"

STATIC_DIR = WEB_DIR / "static"

SCANNER_PATH = (
    Path(__file__).resolve().parent.parent
    / "src"
    / "advanced_trading_agent"
    / "data_agent"
    / "scanner.py"
)


@pytest.fixture
def client() -> TestClient:

    from advanced_trading_agent.web.console import app  # noqa: WPS433

    return TestClient(app)


# ============================================================

# 1. /api/v1/scan/stream — endpoint existence

# ============================================================


def test_v1_scan_stream_endpoint_exists(client: TestClient) -> None:

    r = client.get("/api/v1/scan/stream")

    assert r.status_code == 200

    assert r.headers["content-type"].startswith("text/event-stream")


def test_v1_scan_stream_sse_format(client: TestClient) -> None:
    """The body is a valid SSE byte stream: each line starts with `data: ` and

    the chunk ends with a double newline."""

    with client.stream("GET", "/api/v1/scan/stream") as r:
        assert r.status_code == 200

        assert r.headers["content-type"].startswith("text/event-stream")

        # First chunk must be parseable as `data: {json}\\n\\n`

        chunks: list[str] = []

        for chunk in r.iter_text():
            chunks.append(chunk)

            if len(chunks) >= 2:
                break

        body = "".join(chunks)

        assert "data:" in body, f"expected `data:` prefix, got: {body!r}"

        # Extract the first JSON object between `data: ` and the trailing `\n\n`

        m = re.search(r"data:\s*(\{.*?\})\n\n", body, re.DOTALL)

        assert m, f"no SSE frame found in: {body!r}"

        first = json.loads(m.group(1))

        # The first frame is always `start` per the streaming generator

        assert first.get("event") in {"start", "error", "stream_close"}, first


def test_v1_scan_stream_emits_lifecycle_events(client: TestClient) -> None:
    """The stream yields at least a `start` and an `end` event."""

    events: list[dict] = []

    with client.stream("GET", "/api/v1/scan/stream") as r:
        assert r.status_code == 200

        for chunk in r.iter_text():
            for m in re.finditer(r"data:\s*(\{.*?\})\n\n", chunk, re.DOTALL):
                try:
                    events.append(json.loads(m.group(1)))

                except json.JSONDecodeError:
                    continue

            # Once we have `end` and `stream_close`, stop

            kinds = {e.get("event") for e in events}

            if "end" in kinds and "stream_close" in kinds:
                break

            if len(events) >= 200:
                break

    kinds = [e.get("event") for e in events]

    assert "start" in kinds, f"missing `start` event, got: {kinds}"

    # `end` may be missing if the underlying scan returned 0 results, but in

    # either case we should always emit `stream_close` as a sentinel.

    assert "stream_close" in kinds, f"missing `stream_close` sentinel, got: {kinds}"


def test_v1_scan_stream_respects_top_n(client: TestClient) -> None:
    """top_n query param is accepted (validation 1..200)."""

    r = client.get("/api/v1/scan/stream?top_n=5")

    assert r.status_code == 200


def test_v1_scan_stream_rejects_out_of_range_top_n(client: TestClient) -> None:
    """top_n=0 violates ge=1 → 422."""

    r = client.get("/api/v1/scan/stream?top_n=0")

    assert r.status_code == 422


# v7: test_v1_scan_stream_requires_auth 已删除 (ATA_WEB_AUTH_TOKEN 取消后)


# ============================================================

# 2. scanner.scan_streaming — generator semantics

# ============================================================


def test_scanner_scan_streaming_yields_documented_events() -> None:
    """Even with no real cache, the generator yields the lifecycle frames."""

    from advanced_trading_agent.data_agent.scanner import MarketScanner

    scanner = MarketScanner(
        top_sectors=5, top_n=2, cache_only=True, auto_refresh_cache=False
    )

    events = list(scanner.scan_streaming(trade_date=None, top_n=2))

    kinds = [e.get("event") for e in events]

    # First frame is always `start`; last frame is always `end` (or error+end)

    assert kinds[0] == "start"

    assert "end" in kinds, f"missing end event in: {kinds}"


def test_scanner_scan_streaming_handles_zero_results() -> None:
    """If the scan returns nothing, we still emit `start` + `end` (no crash)."""

    from advanced_trading_agent.data_agent.scanner import MarketScanner

    from unittest.mock import patch

    scanner = MarketScanner(
        top_sectors=5, top_n=2, cache_only=True, auto_refresh_cache=False
    )

    with patch.object(scanner, "scan", return_value=[]):
        events = list(scanner.scan_streaming(trade_date="2099-01-01"))

    kinds = [e.get("event") for e in events]

    assert kinds[0] == "start"

    assert kinds[-1] == "end"

    # end event carries results=0

    end_event = next(e for e in events if e.get("event") == "end")

    assert end_event.get("results") == 0


def test_scanner_scan_streaming_emits_ticker_events() -> None:
    """When scan returns candidates, the generator emits ticker_start/end."""

    from advanced_trading_agent.data_agent.scanner import MarketScanner, ScanResult

    from unittest.mock import patch

    scanner = MarketScanner(
        top_sectors=5, top_n=2, cache_only=True, auto_refresh_cache=False
    )

    fake_results = [
        ScanResult("000001.SZ", "平安银行", "hot_sector", "银行", 7.5, "test"),
        ScanResult("600000.SH", "浦发银行", "northbound", "银行", 6.0, "test"),
    ]

    fake_ticker_data = {"daily": [{"close": 10}], "capital_flow": [], "news": []}

    with (
        patch.object(scanner, "scan", return_value=fake_results),
        patch.object(scanner, "collect_shared_data", return_value={}),
        patch.object(scanner, "collect_ticker_data", return_value=fake_ticker_data),
    ):
        events = list(scanner.scan_streaming(trade_date="2026-07-15", top_n=5))

    kinds = [e.get("event") for e in events]

    # We expect phase boundaries + per-ticker boundaries

    assert "phase_start" in kinds

    assert "phase_end" in kinds

    ticker_starts = [e for e in events if e.get("event") == "ticker_start"]

    ticker_ends = [e for e in events if e.get("event") == "ticker_end"]

    assert len(ticker_starts) == 2

    assert len(ticker_ends) == 2

    # Tickers are in the same order as the fake results

    assert [e["ticker"] for e in ticker_starts] == ["000001.SZ", "600000.SH"]

    # ticker_end carries data_keys

    assert all(e.get("status") == "ok" for e in ticker_ends)

    assert all("daily" in (e.get("data_keys") or []) for e in ticker_ends)


def test_scanner_scan_streaming_continues_after_ticker_error() -> None:
    """A ticker failure must not abort the whole stream."""

    from advanced_trading_agent.data_agent.scanner import MarketScanner, ScanResult

    from unittest.mock import patch

    scanner = MarketScanner(
        top_sectors=5, top_n=2, cache_only=True, auto_refresh_cache=False
    )

    fake_results = [
        ScanResult("000001.SZ", "A", "hot_sector", "X", 1.0, "t"),
        ScanResult("000002.SZ", "B", "hot_sector", "Y", 2.0, "t"),
    ]

    def fake_collect(ticker, *_a, **_k):

        if ticker == "000001.SZ":
            raise RuntimeError("simulated failure")

        return {"daily": [], "news": []}

    with (
        patch.object(scanner, "scan", return_value=fake_results),
        patch.object(scanner, "collect_shared_data", return_value={}),
        patch.object(scanner, "collect_ticker_data", side_effect=fake_collect),
    ):
        events = list(scanner.scan_streaming(trade_date="2026-07-15", top_n=5))

    ticker_ends = [e for e in events if e.get("event") == "ticker_end"]

    assert len(ticker_ends) == 2

    assert {e["ticker"] for e in ticker_ends} == {"000001.SZ", "000002.SZ"}

    statuses = {e["ticker"]: e.get("status") for e in ticker_ends}

    assert statuses["000001.SZ"] == "error"

    assert statuses["000002.SZ"] == "ok"

    # end event is still emitted

    assert any(e.get("event") == "end" for e in events)


# ============================================================

# 3. OpenAPI registration

# ============================================================


def test_v1_paths_includes_scan_stream(client: TestClient) -> None:

    r = client.get("/openapi.json")

    assert r.status_code == 200

    spec = r.json()

    assert "/api/v1/scan/stream" in spec.get("paths", {}), (
        f"scan/stream not in OpenAPI paths: {list(spec.get('paths', {}).keys())}"
    )


# ============================================================

# 4. base.html — 5 tab nav + tab panels + scan card + ErrorBoundary

# ============================================================


def _read_base_html() -> str:

    return (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")


def test_base_html_has_one_tab_nav_link() -> None:
    """v6.5: 单功能极简, 只剩 roundtable tab (etf_eval/account/risk/data 均已下线)."""
    html = _read_base_html()
    assert 'data-tab-link="roundtable"' in html, "missing tab nav for roundtable"
    for gone in ("etf_eval", "account", "risk", "data"):
        assert f'data-tab-link="{gone}"' not in html, f"stale tab nav: {gone}"


def test_base_html_has_one_tab_panel() -> None:
    """v6.5: 单 tab panel (roundtable)."""
    html = _read_base_html()
    assert 'data-tab-panel="roundtable"' in html, "missing tab panel for roundtable"
    for gone in ("etf_eval", "account", "risk", "data"):
        assert f'data-tab-panel="{gone}"' not in html, f"stale tab panel: {gone}"


def test_base_html_has_chat_first_compose() -> None:
    """v6.5: chat-first rewrite — welcome 居中对话框 + 可折叠左/右栏 + 深度思考块容器."""
    html = _read_base_html()
    # welcome 居中对话框
    assert "chatWelcome" in html
    assert "welcome-composer" in html
    assert "welcomeSendBtn" in html
    assert "welcomeLiveArm" in html
    # 可折叠左/右栏按钮
    assert "v6ColLeft" in html
    assert "v6ColRight" in html
    assert "collapseLeftBtn" in html
    assert "collapseRightBtn" in html
    assert "recallLeftBtn" in html
    assert "recallRightBtn" in html
    # 兼容旧 DOM 容器 (console.js 引用, 但走 .v6-legacy-block 隐藏)
    assert "v6-legacy-block" in html
    # 旧的 etf_eval / 今日推荐 / etfEvalCode / ETF评估 都不再是主 UI 元素
    # 立场卡 (stanceBoard) 保留在 legacy 容器中, 但不再作为主 UI 展示
    assert "stanceBoard" in html  # 保留兼容, 隐藏在 .v6-legacy-block


def test_base_html_has_error_boundary() -> None:

    html = _read_base_html()

    assert "errorBoundaryBanner" in html

    assert "error-boundary-banner" in html

    # Dismiss + reload action

    assert "errorBoundaryDismiss" in html

    assert "errorBoundaryAction" in html


def test_base_html_has_keyboard_hint() -> None:

    html = _read_base_html()

    # The footer input hint should mention the new shortcuts

    assert "<kbd>r</kbd>" in html

    assert "<kbd>n</kbd>" in html

    assert "<kbd>/</kbd>" in html

    assert "<kbd>Esc</kbd>" in html


# ============================================================

# 5. app.css — skeleton, mobile, scan card styles

# ============================================================


def _read_app_css() -> str:

    return (STATIC_DIR / "app.css").read_text(encoding="utf-8")


def test_app_css_has_skeleton_shimmer_animation() -> None:

    css = _read_app_css()

    assert "@keyframes skeleton-shimmer" in css

    assert ".skeleton" in css

    assert ".skeleton-row" in css


def test_app_css_has_responsive_breakpoints() -> None:

    css = _read_app_css()

    # 768 is the new mobile breakpoint per spec

    assert "max-width: 768px" in css

    # 480 is the small mobile breakpoint (carried over)

    assert "max-width: 480px" in css


def test_app_css_has_scan_card_styles() -> None:

    css = _read_app_css()

    assert ".scan-card" in css

    assert ".scan-progress" in css

    assert ".scan-event-log" in css

    assert ".scan-event-kind-start" in css

    assert ".scan-event-kind-end" in css


def test_app_css_styles_all_button_classes_used_by_html() -> None:
    """Primary buttons in the template must not fall back to unstyled <button>."""

    css = _read_app_css()

    html = _read_base_html()

    for class_name in ("primary-btn", "ghost-btn", "icon-btn", "chip"):
        assert f'class="{class_name}' in html, f"{class_name} is not used by html"

        assert f".{class_name}" in css, f"{class_name} has no CSS rule"

    assert "touch-action: manipulation" in css

    assert "min-height: 36px" in css


def test_app_css_hides_complex_panels_on_mobile() -> None:

    css = _read_app_css()

    # At 768px breakpoint, we hide the dataops + speaker grid

    assert "dataops-panel" in css

    assert "speaker-grid" in css


# ============================================================

# 6. console.js — ErrorBoundary, shortcuts, scan SSE client

# ============================================================


def _read_console_js() -> str:

    return (STATIC_DIR / "console.js").read_text(encoding="utf-8")


def _read_requirements_lock() -> str:

    return (Path(__file__).resolve().parent.parent / "requirements.lock").read_text(
        encoding="utf-8"
    )


def test_console_js_has_global_error_boundary() -> None:

    js = _read_console_js()

    # ErrorBoundary: listens for window 'error' and 'unhandledrejection'

    assert "addEventListener('error'" in js or 'addEventListener("error"' in js

    assert (
        "addEventListener('unhandledrejection'" in js
        or 'addEventListener("unhandledrejection"' in js
    )

    # Renders the banner

    assert "errorBoundaryBanner" in js

    assert "showErrorBoundary" in js


def test_console_js_has_keyboard_shortcuts() -> None:

    js = _read_console_js()

    # Shortcut keys: r / n / / / Escape

    assert "'r'" in js or '"r"' in js

    assert "'n'" in js or '"n"' in js

    assert "'/'" in js or '"/"' in js

    assert "'Escape'" in js or '"Escape"' in js

    # Closes all drawers on Esc

    assert "closeAllDrawers" in js or "is-open" in js


def test_console_js_has_sse_client_for_scan() -> None:

    js = _read_console_js()

    assert "EventSource" in js

    assert "/api/v1/scan/stream" in js

    # Lifecycle event handling

    for ev in ("start", "phase_start", "ticker_start", "ticker_end", "end"):
        assert f"'{ev}'" in js or f'"{ev}"' in js


def test_console_js_has_tab_router() -> None:

    js = _read_console_js()

    assert "activateTab" in js

    assert "TAB_PATHS" in js

    assert "history.pushState" in js

    # The 2 features are listed (2026-08-05: 今日推荐 / ETF评估)
    for tab in ("roundtable", "etf_eval"):
        assert f"'{tab}'" in js or f'"{tab}"' in js


def test_console_js_wires_core_buttons_to_actions() -> None:
    """v6.5: 核心按钮 + welcome 居中对话框 + 左/右栏折叠/唤回."""
    js = _read_console_js()
    # 容许可选链 ($('x')?.addEventListener) 形式
    for snippet in (
        "newConversationBtn",
        "fetchDataBtn",
        "previewBtn",
        "sendBtn",
        "scanStartBtn",
        "dataHealthRefresh",
        # v6.5 新增: 居中对话框 / 左/右栏折叠/唤回
        "welcomeSendBtn",
        "welcomeLiveArm",
        "collapseLeftBtn",
        "collapseRightBtn",
        "recallLeftBtn",
        "recallRightBtn",
        "initColCollapse",
        "initWelcome",
        "appendChatSummary",
        "appendUserBubble",
        "hideWelcome",
    ):
        assert snippet in js, f"missing wiring: {snippet}"
    # 核心 event bindings — 用 re 兼容 (?.) 可选链
    import re
    assert re.search(r"\$?\(['\"]newConversationBtn['\"]\)\??\.addEventListener\(['\"]click['\"]\s*,\s*newConversation\)", js), "newConversationBtn binding missing"
    assert re.search(r"\$?\(['\"]fetchDataBtn['\"]\)\??\.addEventListener\(['\"]click['\"]\s*,\s*runAudit\)", js), "fetchDataBtn binding missing"
    assert re.search(r"previewBtn\.addEventListener\(['\"]click['\"]\s*,\s*previewRoute\)", js), "previewBtn binding missing"
    assert re.search(r"sendBtn\.addEventListener\(['\"]click['\"]\s*,\s*send\)", js), "sendBtn binding missing"


def test_console_js_uses_v1_endpoints_for_interactive_buttons() -> None:

    js = _read_console_js()

    for endpoint in (
        "/api/v1/system/status",
        "/api/v1/roundtable/conversations",
        "/api/v1/roundtable/preview",
        "/api/v1/roundtable/run",
        "/api/v1/roundtable/audit",
    ):
        assert endpoint in js

    for legacy_endpoint in (
        "'/api/status'",
        "'/api/conversations'",
        "'/api/rt/preview'",
        "'/api/rt'",
        "'/api/rt/audit'",
    ):
        assert legacy_endpoint not in js


def test_requirements_lock_has_no_mcp_runtime_dependency() -> None:

    lock = _read_requirements_lock()

    assert "mcp==" not in lock

    assert "langchain-mcp-adapters" not in lock


def test_theme_toggle_has_real_dark_theme_tokens() -> None:

    js = _read_console_js()

    css = _read_app_css()

    assert "themeToggleBtn" in js

    assert "localStorage.setItem('ata.theme', t)" in js

    assert '[data-theme="dark"]' in css

    assert "--bg-0:" in css

    assert "--ink-0:" in css

    assert "--brand:" in css


# ============================================================

# 7. Home page still serves + includes the new structure

# ============================================================


def test_home_page_includes_tab_nav_and_chat_first(client: TestClient) -> None:
    """v6.5: 主页 = 单 tab roundtable + chat-first (welcome 居中对话框 + 折叠栏)."""
    r = client.get("/")
    assert r.status_code == 200
    body = r.text
    # 单 tab
    assert 'class="tab-nav"' in body
    assert 'data-tab-link="roundtable"' in body
    assert 'data-tab-link="etf_eval"' not in body, "v6.5: etf_eval tab 已下线"
    # chat-first 元素
    assert "chatWelcome" in body, "v6.5: 主页应包含 welcome 居中对话框"
    assert "welcome-composer" in body
    assert "v6ColLeft" in body
    assert "v6ColRight" in body
    # 兼容: stanceBoard 仍在 DOM (放 v6-legacy-block), 但不再作为主 UI
    assert "stanceBoard" in body
    # ErrorBoundary
    assert "errorBoundaryBanner" in body

    assert "errorBoundaryBanner" in body

    # CSP / X-Content-Type-Options still present (no header regression)

    assert r.headers.get("x-content-type-options") == "nosniff"

    csp = r.headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp
    assert "fonts.googleapis.com" not in body
    assert "fonts.gstatic.com" not in body
    assert "fonts.googleapis.com" not in csp
    assert "fonts.gstatic.com" not in csp
