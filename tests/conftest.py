"""Shared test fixtures."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _strip_web_token_for_test(monkeypatch):
    """Loopback-first 测试模式: 清掉 ATA_WEB_AUTH_TOKEN, 让 _auth_failure
    走 loopback bypass 分支。Tests 显式传 token 时仍可触发 token 路径。"""
    monkeypatch.delenv("ATA_WEB_AUTH_TOKEN", raising=False)
    yield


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
    # Force no console auth token in the test env. Tests that need a
    # token must inject it themselves via monkeypatch in a narrower
    # fixture.
    monkeypatch.setenv("ATA_WEB_AUTH_TOKEN", "")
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
