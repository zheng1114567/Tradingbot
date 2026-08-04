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
    # 清掉开发机 .env 泄漏的 LLM key — 防 failover/鉴权测试误触真实供应商
    for _key in (
        "DASHSCOPE_API_KEY", "QWEN_API_KEY", "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "KIMI_API_KEY",
        "MOONSHOT_API_KEY", "GLM_API_KEY", "ZHIPU_API_KEY",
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
