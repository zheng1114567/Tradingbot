from __future__ import annotations

import pytest

import advanced_trading_agent.data_agent.trading_calendar as tc
from advanced_trading_agent.data_agent.request import DataAgentRequest


def test_data_agent_request_rolls_weekend_trade_date_to_previous_weekday(
    isolated_calendar,
):
    request = DataAgentRequest(ticker="000001.SZ", trade_date="2026-07-11")

    assert request.normalized_trade_date() == "2026-07-10"
    assert request.normalized_end_date() == "20260710"


@pytest.fixture
def isolated_calendar(tmp_path, monkeypatch):
    """Each test gets a fresh calendar-cache path so the frozen config
    results_dir doesn't leak one test's cached calendar into another."""
    monkeypatch.setattr(
        tc, "_calendar_cache_path", lambda: tmp_path / "trade_dates.json"
    )
    tc.reset_trading_calendar_cache()
    yield
    tc.reset_trading_calendar_cache()


def _use_fake_calendar(monkeypatch, trading_days):
    monkeypatch.setattr(tc, "_fetch_calendar_from_akshare", lambda: trading_days)
    monkeypatch.setenv("ATA_CALENDAR_FETCH", "1")


def test_real_calendar_overrides_embedded_holiday_table(monkeypatch, isolated_calendar):
    """真实日历可用时, 内置节假日表不再生效."""
    _use_fake_calendar(
        monkeypatch,
        {"2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06", "2026-07-07"},
    )
    assert tc.is_market_session("2026-07-06") is True  # 周一, 真实日历为交易日


def test_real_calendar_marks_custom_holiday_non_session(monkeypatch, isolated_calendar):
    """真实日历把某 weekday 记为休市 → 非交易日 (离线表做不到)."""
    _use_fake_calendar(
        monkeypatch, {"2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06"}
    )
    assert tc.is_market_session("2026-07-07") is False  # 周一但休市


def test_resolve_handles_long_closure_via_real_calendar(monkeypatch, isolated_calendar):
    """长假 (07-04..07-14 休) → resolve 走到 07-03, next 走到 07-15."""
    _use_fake_calendar(
        monkeypatch,
        {
            "2026-07-01",
            "2026-07-02",
            "2026-07-03",
            "2026-07-15",
            "2026-07-16",
            "2026-07-17",
        },
    )
    assert tc.resolve_market_trade_date("2026-07-10") == "2026-07-03"
    assert tc.next_market_session("2026-07-10") == "2026-07-15"


def test_offline_fallback_weekend(monkeypatch, isolated_calendar):
    """ATA_CALENDAR_FETCH=0 → 离线降级: 周末非交易日, 工作日非节假日为交易日."""
    monkeypatch.setenv("ATA_CALENDAR_FETCH", "0")
    assert tc.is_market_session("2026-07-11") is False  # 周六
    assert tc.is_market_session("2026-07-10") is True  # 周五


def test_calendar_cache_roundtrip(tmp_path, monkeypatch):
    days = {"2026-07-01", "2026-07-02", "2026-07-03"}
    monkeypatch.setattr(
        tc, "_calendar_cache_path", lambda: tmp_path / "trade_dates.json"
    )
    tc._save_cached_calendar(days)
    assert tc._load_cached_calendar() == days
