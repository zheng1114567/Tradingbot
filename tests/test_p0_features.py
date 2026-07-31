"""Tests for the P0 / QuickWins features added in the A+B task.

Covers:
  P0-1   disclaimer badge in topbar + verdict footer disclaimer
  P0-2   costCalculator summary + daily cost pill + verdict footer cost line
  P0-3   startup banner warns about ATA_WEB_AUTH_TOKEN when missing
  QW-1   API key sessionStorage keys (前端) + 密码/可见切换
  QW-2   Live arm sessionStorage key
  QW-3   ¥ 标签在 4 个 quick chip 上
  QW-4   vendor_fallback SSE event payload + frontend handler exists
  QW-5   onboarding 5-step aside + JS init

These tests check the rendered template / console.js contents (so they double
as design-intent lockers) and exercise the Python-side helper functions
(_detect_vendor_fallback_message, _vendor_fallback_event).
"""

from __future__ import annotations

import re
from types import SimpleNamespace


from advanced_trading_agent.web.console import (
    TEMPLATES,
    _detect_vendor_fallback_message,
    _vendor_fallback_event,
)
import advanced_trading_agent.web.console as console_module


# ─────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────


def _combined_template_js() -> str:
    """Render base.html + concat console.js — matches test_roundtable_template_keeps_*."""
    template = TEMPLATES.get_template("base.html").render()
    return (
        template
        + "\n"
        + (console_module.static_dir / "console.js").read_text(encoding="utf-8")
    )


# ─────────────────────────────────────────────────────────────────────
# P0-1: Disclaimer + verdict footer
# ─────────────────────────────────────────────────────────────────────


def test_p0_1_disclaimer_badge_in_topbar():
    """顶栏常驻 disclaimer 徽章, 文案符合 P0-1."""
    template = TEMPLATES.get_template("base.html").render()
    assert "disclaimer-badge" in template
    assert "研究辅助" in template
    assert "系统不下单" in template
    assert "不构成交易建议" in template


def test_p0_1_verdict_footer_disclaimer_text():
    """裁定卡片 footer 文案锁定: '本结论仅为研究输出'."""
    combined = _combined_template_js()
    assert "verdict-footer" in combined
    assert "本结论仅为研究输出" in combined
    assert "不构成交易建议" in combined


# ─────────────────────────────────────────────────────────────────────
# P0-2: Cost data backflow (front-end estimator + daily pill)
# ─────────────────────────────────────────────────────────────────────


def test_p0_2_topbar_daily_cost_pill():
    """顶栏常驻 '今日消耗 ¥X.XX' 区域."""
    template = TEMPLATES.get_template("base.html").render()
    assert 'id="dailyCostPill"' in template
    assert 'id="dailyCostValue"' in template
    assert "今日消耗" in template


def test_p0_2_cost_calculator_in_console_js():
    """前端 costCalculator 暴露 estimate / recordRun / summary."""
    js = (console_module.static_dir / "console.js").read_text(encoding="utf-8")
    assert "costCalculator" in js
    assert "estimate(" in js
    assert "recordRun(" in js
    assert "summary(" in js
    # 价格表覆盖 DeepSeek / Qwen / GPT-4o / Claude
    for needle in ("deepseek-chat", "qwen-turbo", "gpt-4o", "claude-3-5-haiku-latest"):
        assert needle in js, f"price for {needle} missing"


def test_p0_2_verdict_footer_cost_line_uses_cost_summary():
    """裁定事件渲染时调用 costCalculator.summary, '本次消耗' 来自该方法."""
    js = (console_module.static_dir / "console.js").read_text(encoding="utf-8")
    # 找到 case 'verdict' 块
    verdict_block = re.search(r"case 'verdict':[\s\S]+?break;", js)
    assert verdict_block, "case 'verdict' block missing"
    block = verdict_block.group(0)
    assert "costCalculator.summary(" in block
    assert "costCalculator.recordRun(" in block
    assert "footer-cost" in block
    # summary 字符串模板 "本次消耗 ¥X (in Yk / out Zk)" 必须在 costCalculator.summary 实现里
    assert "本次消耗" in js
    assert "summary(model, inputTokens, outputTokens)" in js or "summary(model" in js


# ─────────────────────────────────────────────────────────────────────
# P0-3: Multi-tenant banner
# ─────────────────────────────────────────────────────────────────────


def test_p0_3_startup_banner_when_token_missing(caplog):
    """main / console 启动时, 未设 ATA_WEB_AUTH_TOKEN → 打 WARNING 日志."""
    import logging

    # 触发 banner: 直接调用 _print_tenant_banner (console 加载时已经调用过)
    from advanced_trading_agent.web.console import _print_tenant_banner

    with caplog.at_level(logging.WARNING, logger="advanced_trading_agent.web.console"):
        _print_tenant_banner()
    msgs = [r.message for r in caplog.records]
    assert any("ATA_WEB_AUTH_TOKEN" in m for m in msgs), (
        f"missing token warning: {msgs}"
    )


def test_p0_3_readme_has_warning_section():
    """README 顶部 ⚠️ 多租户 WARNING 段存在."""
    from pathlib import Path

    readme = (Path("README.md")).read_text(encoding="utf-8")
    assert "多租户" in readme or "AUTH_TOKEN" in readme
    assert "ATA_WEB_AUTH_TOKEN" in readme


# ─────────────────────────────────────────────────────────────────────
# QW-1: API Key sessionStorage + 可见切换
# ─────────────────────────────────────────────────────────────────────


def test_qw_1_api_key_local_storage_keys():
    """API Key / Provider / Model 全部走 localStorage, 跨 tab 持久。

    历史: 早期用 sessionStorage (关 tab 即清), 2026-07-31 升级为 localStorage
    + 实时 (input 事件) 自动保存。修改此测试前请同步更新 base.html hint 文案。
    """
    js = (console_module.static_dir / "console.js").read_text(encoding="utf-8")
    # storage key 集中放在 storageLlm 对象里
    assert "storageLlm" in js
    assert "apiKey: 'ata.llmApiKey'" in js
    assert "provider: 'ata.llmProvider'" in js
    assert "model: 'ata.llmModel'" in js
    # 写读都走 localStorage (参数化的 storageKey)
    assert "localStorage.setItem(storageKey, v)" in js
    assert "localStorage.getItem(storageKey)" in js
    assert "localStorage.removeItem(storageKey)" in js
    # 三件套都通过 _autoSaveLlm 入口
    assert "_autoSaveLlm($('llmApiKey'), storageLlm.apiKey)" in js
    assert "_autoSaveLlm($('llmProvider'), storageLlm.provider" in js
    assert "_autoSaveLlm($('llmModel'), storageLlm.model)" in js
    # 反向断言: 这三件套不能再用 sessionStorage (别退化)
    assert "sessionStorage.setItem(sessionApiKey" not in js
    assert "sessionStorage.getItem(sessionApiKey)" not in js


def test_qw_1_api_key_visibility_toggle_in_template():
    """API Key 输入框包了 api-key-field, 有 👁 切换 + ✕ 清空按钮; hint 文案说明 localStorage."""
    template = TEMPLATES.get_template("base.html").render()
    assert "api-key-field" in template
    assert 'id="apiKeyToggle"' in template
    assert 'id="apiKeyClear"' in template  # 新增清空按钮
    # hint 文案说明走 localStorage (替代 sessionStorage)
    assert "localStorage" in template
    assert "X-LLM-" in template  # 提示走 header 临时覆盖


# ─────────────────────────────────────────────────────────────────────
# QW-2: Live arm sessionStorage
# ─────────────────────────────────────────────────────────────────────


def test_qw_2_live_arm_session_storage():
    """Live arm 勾选状态存 sessionStorage, 不强制 reset false (读取历史)."""
    js = (console_module.static_dir / "console.js").read_text(encoding="utf-8")
    assert "ata.liveArm" in js
    # 启动时应读 sessionStorage
    assert (
        "sessionStorage.getItem(sessionLiveArm)" in js
        or "sessionStorage.getItem('ata.liveArm')" in js
    )
    # 旧 "强制 false" 的写法不应再硬编码
    assert "if (liveArm) liveArm.checked = false;" not in js


# ─────────────────────────────────────────────────────────────────────
# QW-3: Quick chip ¥ 标签
# ─────────────────────────────────────────────────────────────────────


def test_qw_3_chip_cost_labels():
    """4 个 quick chip 各有 ¥ 标签 (ETF 0.5 / 热点 0.05 / 板块 0.1 / 健康 0)."""
    template = TEMPLATES.get_template("base.html").render()
    assert template.count("chip-cost") == 4
    assert "¥0.5" in template
    assert "¥0.05" in template
    assert "¥0.1" in template
    assert "¥0" in template
    assert "is-free" in template  # 数据健康 chip 用绿色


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
    """route_trace 含 rate_limited 状态 → 返回 fallback 摘要."""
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
    """全部成功 → 不发 fallback 事件."""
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


def test_qw_4_console_js_handles_vendor_fallback():
    """前端 console.js 有 case 'vendor_fallback' 分支, 调 showFallbackToast + appendLogTurn."""
    js = (console_module.static_dir / "console.js").read_text(encoding="utf-8")
    assert "case 'vendor_fallback'" in js
    assert "showFallbackToast" in js
    assert "appendLogTurn" in js


# ─────────────────────────────────────────────────────────────────────
# QW-5: Onboarding 5 步浮层
# ─────────────────────────────────────────────────────────────────────


def test_qw_5_onboarding_aside_in_template():
    """base.html 包含 aside.onboarding-backdrop, 5 个 .onboarding-step."""
    template = TEMPLATES.get_template("base.html").render()
    assert "onboarding-backdrop" in template
    assert 'id="onboardingModal"' in template
    assert template.count("onboarding-step") >= 5  # 5 步 + 1 个 .onboarding-step 类
    # 5 步内容关键词
    for needle in ("输入问题", "预检", "看路线", "勾选采集", "看裁定"):
        assert needle in template, f"step label {needle!r} missing"


def test_qw_5_onboarding_js_logic():
    """console.js 有 initOnboarding + 读 ata.onboardingDone + 5 步切换."""
    js = (console_module.static_dir / "console.js").read_text(encoding="utf-8")
    assert "initOnboarding" in js
    assert "ata.onboardingDone" in js
    assert "localStorage.getItem(storageOnboardingDone)" in js
    # 关闭按钮写标记
    assert "localStorage.setItem(storageOnboardingDone" in js


# ─────────────────────────────────────────────────────────────────────
# UX: friendlyError + empty state
# ─────────────────────────────────────────────────────────────────────


def test_ux_friendly_error_translations():
    """常见 5 类错误都有 friendlyError 翻译."""
    js = (console_module.static_dir / "console.js").read_text(encoding="utf-8")
    assert "FRIENDLY_ERROR_PATTERNS" in js
    for needle in (
        "Failed to fetch",
        "HTTP",
        "timeout",
        "rate[_ ]?limit",
        "auth|401|403",
        "quota",
    ):
        assert needle in js, f"missing friendly pattern {needle!r}"


def test_ux_empty_state_polished():
    """空状态有引导文字 + 图标占位 + 免责声明."""
    template = TEMPLATES.get_template("base.html").render()
    assert 'id="discussionEmpty"' in template
    assert "empty-icon" in template
    assert "预检模式" in template
    assert "正式分析" in template
    assert "本结论仅为研究输出" in template


# ─────────────────────────────────────────────────────────────────────
# Empty state + verdict footer share visual alignment
# ─────────────────────────────────────────────────────────────────────


def test_ux_verdict_footer_has_both_disclaimer_and_cost():
    """P0-1 disclaimer + P0-2 cost 在同一 .verdict-footer 块, 视觉对齐."""
    js = (console_module.static_dir / "console.js").read_text(encoding="utf-8")
    m = re.search(
        r'<div class="verdict-footer">[\s\S]+?</div>',
        js,
    )
    assert m, "verdict-footer div missing in console.js"
    block = m.group(0)
    assert "footer-disclaimer" in block
    assert "footer-cost" in block
    assert "本结论仅为研究输出" in block
    # cost summary 在 costCalculator.summary() 内, verdict footer 用模板字符串引用 costSummary
    assert "costSummary" in block
    assert "esc(costSummary)" in block
    assert "本次消耗" in js  # from costCalculator.summary
