"""Tests for Layer 2-F: chat-first UI + scan streaming + ErrorBoundary + mobile + shortcuts.

Covers:
- /api/v1/scan/stream endpoint exists and serves text/event-stream
- SSE format: each event is a ``data: {json}\\n\\n`` block
- scanner.scan_streaming generator yields the documented event sequence
- /api/v1/scan/stream is registered in OpenAPI
- base.html has chat-first layout (chat area + composer + drawer + error boundary)
- app.css has skeleton animation + 768/480 breakpoints
- main.js has theme toggle + SSE client

Run with: pytest tests/test_web_ui.py -v
"""

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import advanced_trading_agent.web.console as console_module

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


class _FakeApiScanner:
    calls: list[dict] = []

    def __init__(self, **kwargs):
        self.__class__.calls.append(kwargs)

    def scan_streaming(self, trade_date=None, top_n=None):
        yield {"event": "start", "trade_date": trade_date, "top_n": top_n}
        yield {"event": "end", "trade_date": trade_date, "results": 0, "collected": 0}


def _patch_api_scanner(monkeypatch: pytest.MonkeyPatch) -> None:
    _FakeApiScanner.calls.clear()
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.scanner.MarketScanner",
        _FakeApiScanner,
    )


def test_v1_scan_stream_endpoint_exists(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_api_scanner(monkeypatch)
    r = client.get("/api/v1/scan/stream")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert _FakeApiScanner.calls[0]["data_mode"] == "live_fallback"


def test_v1_scan_stream_sse_format(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The body is a valid SSE byte stream: each line starts with ``data: `` and
    the chunk ends with a double newline."""
    _patch_api_scanner(monkeypatch)
    with client.stream("GET", "/api/v1/scan/stream") as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        chunks: list[str] = []
        for chunk in r.iter_text():
            chunks.append(chunk)
            if len(chunks) >= 2:
                break
        body = "".join(chunks)
        assert "data:" in body, f"expected `data:` prefix, got: {body!r}"
        m = re.search(r"data:\s*(\{.*?\})\n\n", body, re.DOTALL)
        assert m, f"no SSE frame found in: {body!r}"
        first = json.loads(m.group(1))
        assert first.get("event") in {"start", "error", "stream_close"}, first


def test_v1_scan_stream_emits_lifecycle_events(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stream yields at least a ``start`` and an ``end`` event."""
    _patch_api_scanner(monkeypatch)
    events: list[dict] = []
    with client.stream("GET", "/api/v1/scan/stream") as r:
        assert r.status_code == 200
        for chunk in r.iter_text():
            for m in re.finditer(r"data:\s*(\{.*?\})\n\n", chunk, re.DOTALL):
                try:
                    events.append(json.loads(m.group(1)))
                except json.JSONDecodeError:
                    continue
            kinds = {e.get("event") for e in events}
            if "end" in kinds and "stream_close" in kinds:
                break
            if len(events) >= 200:
                break
    kinds = [e.get("event") for e in events]
    assert "start" in kinds, f"missing `start` event, got: {kinds}"
    assert "stream_close" in kinds, f"missing `stream_close` sentinel, got: {kinds}"


def test_v1_scan_stream_respects_top_n(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """top_n query param is accepted (validation 1..200)."""
    _patch_api_scanner(monkeypatch)
    r = client.get("/api/v1/scan/stream?top_n=5")
    assert r.status_code == 200


def test_v1_scan_stream_rejects_out_of_range_top_n(client: TestClient) -> None:
    """top_n=0 violates ge=1 -> 422."""
    r = client.get("/api/v1/scan/stream?top_n=0")
    assert r.status_code == 422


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
    assert kinds[0] == "start"
    assert "end" in kinds, f"missing end event in: {kinds}"


def test_scanner_scan_streaming_handles_zero_results() -> None:
    """If the scan returns nothing, we still emit ``start`` + ``end`` (no crash)."""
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
    assert "phase_start" in kinds
    assert "phase_end" in kinds
    ticker_starts = [e for e in events if e.get("event") == "ticker_start"]
    ticker_ends = [e for e in events if e.get("event") == "ticker_end"]
    assert len(ticker_starts) == 2
    assert len(ticker_ends) == 2
    assert [e["ticker"] for e in ticker_starts] == ["000001.SZ", "600000.SH"]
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
# 4. base.html — chat-first layout + ErrorBoundary
# ============================================================


def _read_base_html() -> str:
    return (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")


def test_base_html_has_chat_first_layout() -> None:
    """v6.6: chat-first layout — main chat area + composer + drawer."""
    html = _read_base_html()
    # 主聊天区
    assert 'id="chatScroll"' in html
    assert 'class="thread"' in html
    # 底部输入区
    assert "composer" in html
    assert "composerTextarea" in html
    assert "composerSend" in html
    # 抽屉 (右侧控制台)
    assert "drawerToggle" in html
    assert 'id="drawer"' in html
    assert "drawer-tab" in html
    # 品牌
    assert "钱盾" in html


def test_base_html_has_error_boundary() -> None:
    html = _read_base_html()
    assert "errorBoundaryBanner" in html
    assert "error-boundary-banner" in html
    assert "errorBoundaryDismiss" in html
    assert "errorBoundaryAction" in html


def test_base_html_has_disclaimer_in_footer() -> None:
    """v6.6+: disclaimer 由 verdict 卡片动态渲染 (timeline.js), 静态模板不含."""
    html = _read_base_html()
    assert "thread" in html  # chat-first 布局仍在
    timeline_js = (console_module.static_dir / "timeline.js").read_text(
        encoding="utf-8"
    )
    assert "不构成交易建议" in timeline_js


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
    assert "max-width: 768px" in css
    assert "max-width: 480px" in css


def test_app_css_has_scan_card_styles() -> None:
    css = _read_app_css()
    assert ".scan-card" in css
    assert ".scan-progress" in css
    assert ".scan-event-log" in css
    assert ".scan-event-kind-start" in css
    assert ".scan-event-kind-end" in css


def test_app_css_has_button_classes() -> None:
    """v6.6: CSS 仍定义 icon-btn / ghost-btn / primary-btn / chip 样式."""
    css = _read_app_css()
    for class_name in ("primary-btn", "ghost-btn", "icon-btn", "chip"):
        assert f".{class_name}" in css, f"{class_name} has no CSS rule"
    assert "touch-action: manipulation" in css


def test_app_css_hides_complex_panels_on_mobile() -> None:
    css = _read_app_css()
    assert "dataops-panel" in css
    assert "speaker-grid" in css


def test_app_css_has_data_not_ready_card_style() -> None:
    css = _read_app_css()
    assert ".data-not-ready-card" in css
    assert ".data-not-ready-hint" in css
    assert ".force-live-btn" not in css


# ============================================================
# 6. main.js — theme toggle, SSE client (replaces console.js tests)
# ============================================================


def _read_main_js() -> str:
    return (STATIC_DIR / "main.js").read_text(encoding="utf-8")


def test_main_js_has_theme_toggle() -> None:
    """v6.6: theme toggle in main.js with localStorage persistence."""
    js = _read_main_js()
    assert "themeToggleBtn" in js
    assert "qiandun-theme" in js
    assert "localStorage.setItem(STORAGE_KEY" in js
    css = _read_app_css()
    assert '[data-theme="dark"]' in css
    assert "--bg-0:" in css
    assert "--ink-0:" in css
    assert "--brand:" in css


def test_main_js_has_sse_client() -> None:
    """v6.6: SSE client in sse.js, imported by main.js."""
    sse_js = (STATIC_DIR / "sse.js").read_text(encoding="utf-8")
    assert "EventSource" in sse_js
    assert "connectSSE" in sse_js


def test_main_js_does_not_send_force_live_from_frontend() -> None:
    js = _read_main_js()
    assert "force_live" not in js
    assert "force-live" not in js
    assert "重试实时源" not in js


# Legacy console.js tests — skipped because console.js was removed in v6.6.


@pytest.mark.skip(reason="console.js removed in v6.6, split into ES modules")
def test_console_js_has_global_error_boundary() -> None:
    pass


@pytest.mark.skip(reason="console.js removed in v6.6, split into ES modules")
def test_console_js_has_keyboard_shortcuts() -> None:
    pass


@pytest.mark.skip(reason="console.js removed in v6.6, split into ES modules")
def test_console_js_has_sse_client_for_scan() -> None:
    pass


@pytest.mark.skip(reason="console.js removed in v6.6, split into ES modules")
def test_console_js_has_tab_router() -> None:
    pass


@pytest.mark.skip(reason="console.js removed in v6.6, split into ES modules")
def test_console_js_wires_core_buttons_to_actions() -> None:
    pass


@pytest.mark.skip(reason="console.js removed in v6.6, split into ES modules")
def test_console_js_uses_v1_endpoints_for_interactive_buttons() -> None:
    pass


# ============================================================
# 7. Requirements lock
# ============================================================


def _read_requirements_lock() -> str:
    return (Path(__file__).resolve().parent.parent / "requirements.lock").read_text(
        encoding="utf-8"
    )


def test_requirements_lock_has_no_mcp_runtime_dependency() -> None:
    lock = _read_requirements_lock()
    assert "mcp==" not in lock
    assert "langchain-mcp-adapters" not in lock


# ============================================================
# 8. Home page still serves + includes the new structure
# ============================================================


def test_home_page_includes_chat_first_layout(client: TestClient) -> None:
    """v6.6: 主页 = chat-first (chat area + composer + drawer + error boundary)."""
    r = client.get("/")
    assert r.status_code == 200
    body = r.text
    # chat-first 元素
    assert "chatScroll" in body
    assert "composer" in body
    assert "composerTextarea" in body
    # drawer
    assert "drawerToggle" in body
    # ErrorBoundary
    assert "errorBoundaryBanner" in body
    # CSP / X-Content-Type-Options
    assert r.headers.get("x-content-type-options") == "nosniff"
    csp = r.headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp
    assert "fonts.googleapis.com" not in body
    assert "fonts.gstatic.com" not in body
    assert "fonts.googleapis.com" not in csp
    assert "fonts.gstatic.com" not in csp


def test_sidebar_toggle_stays_visible_when_collapsed():
    """sidebar 收起后 toggle 按钮必须可见 (可再次展开).

    Regression (2026-08-08): app.css 通用折叠规则
    ``.is-collapsed > *:not(...)`` 把 .sidebar-head (含 toggle 按钮) 一起
    display:none → 收起后按钮消失, 历史记录拉不回来。
    """
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    # 通用折叠规则必须排除 .sidebar-head
    rule_idx = css.find(".is-collapsed > *:not(")
    assert rule_idx != -1, "通用折叠规则缺失"
    rule_end = css.find("{", rule_idx)
    rule = css[rule_idx:rule_end]
    assert ".sidebar-head" in rule, f".sidebar-head 不在折叠白名单: {rule}"
    # sidebar 收起规则仍在
    assert ".sidebar.is-collapsed {\n  width: 44px;" in css
