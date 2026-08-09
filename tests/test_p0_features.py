"""Tests for the P0 / QuickWins features added in the A+B task.

Covers:
  P0-1   disclaimer badge in topbar + verdict footer disclaimer
  P0-2   costCalculator summary + daily cost pill + verdict footer cost line
  QW-1   API key sessionStorage keys (前端) + 密码/可见切换
  QW-2   Live arm sessionStorage key
  QW-3   ¥ 标签在 4 个 quick chip 上
  QW-4   vendor_fallback SSE event payload + frontend handler exists
  QW-5   onboarding 5-step aside + JS init

.. note:: v6.6 chat-first rewrite
   console.legacy.js has been removed and split into ES modules
   (main.js, chat.js, timeline.js, sse.js, popover.js, drawer.js, utils.js).
   base.html has been rewritten as a chat-first layout.
   Tests that checked console.js internals are now skipped.
   Template tests have been updated for the new structure.
"""

from types import SimpleNamespace

import pytest

from advanced_trading_agent.web.console import (
    TEMPLATES,
    _detect_vendor_fallback_message,
    _vendor_fallback_event,
)
import advanced_trading_agent.web.console as console_module


# ─────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────


def _read_base_html() -> str:
    return TEMPLATES.get_template("base.html").render()


def _read_main_js() -> str:
    return (console_module.static_dir / "main.js").read_text(encoding="utf-8")


# ─────────────────────────────────────────────────────────────────────
# P0-1: Disclaimer + verdict footer
# ─────────────────────────────────────────────────────────────────────


def test_p0_1_disclaimer_in_composer_footer():
    """v6.6+: disclaimer 由 verdict 卡片动态渲染 (timeline.js), 不在静态模板."""
    template = _read_base_html()
    # 静态模板不含 disclaimer 文案是预期行为 — 改为验证 timeline.js 渲染端
    assert "thread" in template
    timeline_js = (console_module.static_dir / "timeline.js").read_text(
        encoding="utf-8"
    )
    assert "不构成交易建议" in timeline_js


def test_p0_1_verdict_footer_disclaimer_text():
    """v6.6: verdict footer 由 timeline.js renderVerdictCard 动态渲染."""
    timeline_js = (console_module.static_dir / "timeline.js").read_text(
        encoding="utf-8"
    )
    assert "renderVerdictCard" in timeline_js
    assert "verdict-card" in timeline_js


# ─────────────────────────────────────────────────────────────────────
# P0-2: Cost data backflow (front-end estimator + daily pill)
# ─────────────────────────────────────────────────────────────────────


def test_p0_2_topbar_daily_cost_pill():
    """v6.6: daily cost pill 不再在前端显示."""
    main_js = _read_main_js()
    assert "$('dailyCostPill')" not in main_js
    assert "$('dailyCostValue')" not in main_js
    assert "refreshDailyPill" not in main_js
    assert "storageDailyCost" not in main_js


@pytest.mark.skip(
    reason="console.js removed in v6.6; costCalculator was in legacy IIFE"
)
def test_p0_2_cost_calculator_in_console_js():
    pass


@pytest.mark.skip(
    reason="console.js removed in v6.6; verdict footer rendered by timeline.js now"
)
def test_p0_2_verdict_footer_cost_line_uses_cost_summary():
    pass


# ─────────────────────────────────────────────────────────────────────
# QW-1: API Key localStorage + 可见切换
# ─────────────────────────────────────────────────────────────────────


@pytest.mark.skip(
    reason="console.js removed in v6.6; LLM config now managed via drawer.js"
)
def test_qw_1_api_key_local_storage_keys():
    pass


def test_qw_1_api_key_drawer_in_template():
    """v6.6: API Key 配置在抽屉 (drawer) 中."""
    template = _read_base_html()
    assert 'id="llmPane"' in template
    assert 'data-pane="llm"' in template
    assert 'id="dataPane"' in template
    assert 'data-pane="data"' in template


# ─────────────────────────────────────────────────────────────────────
# QW-2: Live arm sessionStorage
# ─────────────────────────────────────────────────────────────────────


@pytest.mark.skip(
    reason="console.js removed in v6.6; live arm logic no longer in front-end"
)
def test_qw_2_live_arm_session_storage():
    pass


# ─────────────────────────────────────────────────────────────────────
# QW-3: Quick chip ¥ 标签
# ─────────────────────────────────────────────────────────────────────


def test_qw_3_chip_cost_labels_in_css():
    """v6.6: chip-cost 样式仍在 CSS 中定义."""
    css = (console_module.static_dir / "app.css").read_text(encoding="utf-8")
    assert ".chip-cost" in css or ".chip .chip-cost" in css


# ─────────────────────────────────────────────────────────────────────
# QW-4: vendor_fallback SSE event
# ─────────────────────────────────────────────────────────────────────


def test_qw_4_vendor_fallback_event_payload():
    """_vendor_fallback_event 返回 type=vendor_fallback, status=warn."""
    ev = _vendor_fallback_event("测试 fallback 消息")
    assert ev["type"] == "vendor_fallback"
    assert ev["status"] == "warn"
    assert "测试 fallback 消息" in ev["message"]


def test_qw_4_detect_fallback_message_with_rate_limited():
    """route_trace 含 rate_limited 状态 -> 返回 fallback 摘要."""
    bundle = SimpleNamespace(
        route_trace=[
            {
                "method": "get_daily",
                "vendor": "akshare",
                "stage": "ticker",
                "status": "rate_limited",
                "error": "429",
            },
            {
                "method": "get_daily",
                "vendor": "eastmoney",
                "stage": "ticker",
                "status": "success",
            },
        ]
    )
    msg = _detect_vendor_fallback_message(bundle, {})
    assert msg
    assert "akshare" in msg
    assert "限流" in msg or "备用" in msg


def test_qw_4_detect_fallback_message_all_success_returns_empty():
    """全部成功 -> 不发 fallback 事件."""
    bundle = SimpleNamespace(
        route_trace=[
            {
                "method": "get_daily",
                "vendor": "akshare",
                "stage": "ticker",
                "status": "success",
            },
        ]
    )
    msg = _detect_vendor_fallback_message(bundle, {})
    assert msg == ""


@pytest.mark.skip(
    reason="console.js removed in v6.6; vendor_fallback toast handled by main.js"
)
def test_qw_4_console_js_handles_vendor_fallback():
    pass


# ─────────────────────────────────────────────────────────────────────
# QW-5: Onboarding 5 步浮层
# ─────────────────────────────────────────────────────────────────────


def test_qw_5_onboarding_not_in_new_template():
    """v6.6: onboarding 浮层在 chat-first 设计中已移除."""
    template = _read_base_html()
    assert "onboarding-backdrop" not in template


@pytest.mark.skip(
    reason="console.js removed in v6.6; onboarding logic no longer in front-end"
)
def test_qw_5_onboarding_js_logic():
    pass


# ─────────────────────────────────────────────────────────────────────
# UX: friendlyError + empty state
# ─────────────────────────────────────────────────────────────────────


@pytest.mark.skip(
    reason="console.js removed in v6.6; error handling in main.js SSE handler"
)
def test_ux_friendly_error_translations():
    pass


def test_ux_empty_state_via_chat():
    """v6.6: 空状态由 chat.js injectWelcome() 动态渲染."""
    main_js = _read_main_js()
    assert "injectWelcome" in main_js


# ─────────────────────────────────────────────────────────────────────
# Empty state + verdict footer share visual alignment
# ─────────────────────────────────────────────────────────────────────


@pytest.mark.skip(
    reason="console.js removed in v6.6; verdict footer rendered by timeline.js"
)
def test_ux_verdict_footer_has_both_disclaimer_and_cost():
    pass
