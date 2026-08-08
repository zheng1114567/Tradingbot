"""Shared test fixtures."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def disable_vendor_throttle_sleep(monkeypatch):
    """Keep tests deterministic, offline, and fast."""
    from advanced_trading_agent.data_agent import vendor_throttle

    monkeypatch.setenv("ATA_DISABLE_LLM", "1")
    vendor_throttle.reset_vendor_throttle()
    monkeypatch.setattr(vendor_throttle.time, "sleep", lambda _seconds: None)
    yield
    vendor_throttle.reset_vendor_throttle()


@pytest.fixture(autouse=True)
def _reset_circuit_breakers():
    """CircuitBreaker 现为进程级单例 (按 provider 分桶); 每个测试重置,
    避免一个测试的失败计数泄漏到下一个."""
    from advanced_trading_agent.llm.client import _reset_breakers
    from advanced_trading_agent.data_agent.trading_calendar import (
        reset_trading_calendar_cache,
    )

    _reset_breakers()
    reset_trading_calendar_cache()
    yield
    _reset_breakers()
    reset_trading_calendar_cache()


@pytest.fixture(autouse=True)
def _reset_llm_response_cache():
    """LLMResponseCache 是进程级单例; 测试间清空避免上一个测试的
    store 污染下一个测试的 chat 调用 (例如 mock 的 _dispatch 抛 ValueError
    期望失败, 但旧缓存命中会让 chat 直接返回 cached str)。"""
    from advanced_trading_agent.llm.response_cache import LLMResponseCache

    LLMResponseCache.set_default(None)
    yield
    LLMResponseCache.set_default(None)


@pytest.fixture(autouse=True)
def _reset_vendor_implementations():
    """test_vendor_router 用 register_vendor_impl 注入的 mock 是进程级全局;
    每个测试后清空并恢复默认注册, 防止临时 impl 泄漏到其他测试文件。"""
    from advanced_trading_agent.data_agent.collector import register_all_vendors
    from advanced_trading_agent.data_agent.news_text import fetch_news_full_text
    from advanced_trading_agent.data_agent.vendor_router import (
        reset_vendor_implementations,
    )

    yield
    reset_vendor_implementations()  # 清 mock + 重置一次性注册标志
    register_all_vendors()  # 恢复默认 (含 tushare)
    # fetch_news_full_text 是进程级 lru_cache (按 URL 键); 多个测试用同一
    # fake URL + 不同内容时互相污染 → 测试间清空。
    fetch_news_full_text.cache_clear()


@pytest.fixture(autouse=True)
def _isolate_test_env(tmp_path, monkeypatch):
    """Phase 0.5: each test is sandboxed to a fresh tmp_path.

    Prevents accidental reads/writes against the developer's real
    ATA_HOME, account store, memory log, or cache. Tests that need
    their own paths should use ``tmp_path`` directly or set these
    env vars before the autouse runs (the autouse runs first).
    """
    monkeypatch.setenv("ATA_HOME", str(tmp_path))
    monkeypatch.setenv("ATA_RESULTS_DIR", str(tmp_path / "results"))
    monkeypatch.setenv("ATA_MEMORY_PATH", str(tmp_path / "memory.jsonl"))
    monkeypatch.setenv("ATA_DATA_CACHE_DIR", str(tmp_path / "cache"))
    # 交易日历: 测试环境禁用网络抓取, 走内置节假日表降级
    monkeypatch.setenv("ATA_CALENDAR_FETCH", "0")
    # 后台数据刷新 (ADR-0028): 测试环境不启动预热/盘后定时采集 (会打网络/慢)
    monkeypatch.setenv("ATA_BACKGROUND_REFRESH", "0")
    # 本地 .env 可打开工具模式; 单元测试默认走稳定 GraphFlow fake stream.
    monkeypatch.setenv("ATA_ROUNDTABLE_TOOLS", "0")
    # 清掉开发机 .env 泄漏的 LLM key — 防 failover/鉴权测试误触真实供应商
    for _key in (
        "DASHSCOPE_API_KEY",
        "QWEN_API_KEY",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "KIMI_API_KEY",
        "MOONSHOT_API_KEY",
        "GLM_API_KEY",
        "ZHIPU_API_KEY",
    ):
        monkeypatch.delenv(_key, raising=False)
    yield


@pytest.fixture
def sample_ticker() -> str:
    return "000001.SZ"


@pytest.fixture
def sample_trade_date() -> str:
    return "2026-07-10"


@pytest.fixture
def base_state(sample_ticker, sample_trade_date):
    """Minimal workflow state for agent node tests."""
    return {
        "company_of_interest": sample_ticker,
        "trade_date": sample_trade_date,
        "tier1_data": {},
        "tier2_data": {},
        "sender": "test",
    }
