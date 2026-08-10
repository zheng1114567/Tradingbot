from __future__ import annotations

import pytest

import advanced_trading_agent.data_agent.trading_calendar as tc
from advanced_trading_agent.data_agent.request import DataAgentRequest
from advanced_trading_agent.data_agent.trading_calendar import FutureDateError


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
    tc.reset_data_trade_date_cache()
    yield
    tc.reset_trading_calendar_cache()
    tc.reset_data_trade_date_cache()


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


def test_effective_data_trade_date_pre_publish_falls_back(
    monkeypatch, isolated_calendar
):
    """凌晨/盘前请求当日 → 回落到严格之前的交易日; 盘后 → 当日."""
    from datetime import datetime

    _use_fake_calendar(
        monkeypatch,
        {"2026-07-06", "2026-07-07", "2026-07-08", "2026-07-09", "2026-07-10"},
    )
    now_pre = datetime(2026, 7, 9, 9, 0)  # 盘前 09:00
    now_post = datetime(2026, 7, 9, 16, 0)  # 盘后 16:00

    # 交易日盘前请求当日 → 上一交易日
    assert tc.effective_data_trade_date("2026-07-09", now=now_pre) == "2026-07-08"
    # 交易日盘后请求当日 → 当日
    assert tc.effective_data_trade_date("2026-07-09", now=now_post) == "2026-07-09"
    # 2026-08-10 (未来污染修复): 未来非交易日 (7/11 > now 7/09) 也拒绝 —
    # 旧行为回落 7/10 = 日期错位 (以为看 7/11 实为 7/10 数据)。
    with pytest.raises(FutureDateError):
        tc.effective_data_trade_date("2026-07-11", now=now_post)
    # 过去已发布会话日 → 原样
    assert tc.effective_data_trade_date("2026-07-06", now=now_post) == "2026-07-06"
    # 未来会话日 (7/13 > now 7/09) → 同样拒绝 (旧行为回落 7/10 = 日期错位)
    with pytest.raises(FutureDateError):
        tc.effective_data_trade_date("2026-07-13", now=now_post)


def test_resolve_data_trade_date_walks_back_to_real_data(
    monkeypatch, isolated_calendar
):
    """回落目标是"能拿到真实数据的交易日", 不是日历日, 也不是本地缓存日."""
    from datetime import datetime

    import advanced_trading_agent.data_agent.collector as coll

    _use_fake_calendar(
        monkeypatch,
        {"2026-07-06", "2026-07-07", "2026-07-08", "2026-07-09", "2026-07-10"},
    )
    avail = {"2026-07-06", "2026-07-07", "2026-07-08"}  # 07-09/07-10 无真实数据
    now = datetime(2026, 7, 9, 9, 0)

    def fake_baostock(code, start_date=None, end_date=None, **kw):
        d = end_date or start_date
        if d in avail:
            return [{"trade_date": d, "close": 1.0}]
        raise ValueError("NoMarketData")

    monkeypatch.setattr(coll, "get_daily_baostock", fake_baostock)

    # 盘前请求 07-09, 当日无数据 → 回落到有真实数据的 07-08
    assert tc.resolve_data_trade_date("2026-07-09", now=now) == "2026-07-08"
    # 盘后请求 07-09, 当日无数据 → 同样回落 07-08
    assert (
        tc.resolve_data_trade_date("2026-07-09", now=datetime(2026, 7, 9, 16, 0))
        == "2026-07-08"
    )
    # 周末请求 → 上一交易日且真实有数据
    assert tc.resolve_data_trade_date("2026-07-11", now=now) == "2026-07-08"


def test_resolve_data_trade_date_falls_back_when_no_real_data(
    monkeypatch, isolated_calendar
):
    """所有候选日都拿不到真实数据 → 回落到日历 effective 日 (不抛错)."""
    from datetime import datetime

    import advanced_trading_agent.data_agent.collector as coll

    _use_fake_calendar(
        monkeypatch,
        {"2026-07-06", "2026-07-07", "2026-07-08", "2026-07-09"},
    )

    def no_data(code, **kw):
        raise ValueError("NoMarketData")

    monkeypatch.setattr(coll, "get_daily_baostock", no_data)
    assert (
        tc.resolve_data_trade_date("2026-07-09", now=datetime(2026, 7, 9, 9, 0))
        == "2026-07-08"
    )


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


def test_resolve_data_trade_date_probe_is_cached_per_day(
    monkeypatch, isolated_calendar
):
    """同一 (输入, 当日) 第二次调用不再重复 baostock 探测 (ADR: 健康探针冷启动慢)."""
    from datetime import datetime

    import advanced_trading_agent.data_agent.collector as coll

    _use_fake_calendar(
        monkeypatch,
        {"2026-07-06", "2026-07-07", "2026-07-08", "2026-07-09", "2026-07-10"},
    )
    now = datetime(2026, 7, 9, 9, 0)
    calls = []

    def fake_baostock(code, start_date=None, end_date=None, **kw):
        calls.append(end_date or start_date)
        d = end_date or start_date
        if d == "2026-07-08":
            return [{"trade_date": d, "close": 1.0}]
        raise ValueError("NoMarketData")

    monkeypatch.setattr(coll, "get_daily_baostock", fake_baostock)

    first = tc.resolve_data_trade_date("2026-07-09", now=now)
    second = tc.resolve_data_trade_date("2026-07-09", now=now)
    third = tc.resolve_data_trade_date("2026-07-09", now=now)
    assert first == second == third == "2026-07-08"
    # 盘前请求: effective 已回落 07-08 → 探测 1 次; 后两次调用走缓存 (0 新增)
    assert len(calls) == 1


def test_offline_holiday_table_2026_matches_official(monkeypatch, isolated_calendar):
    """回归 (2026-08-05): 离线表对齐沪深北 2025/2026 休市安排.

    修正前 2026 有 4 处错误: 缺 02-23 (春节), 多 06-22 (端午开市日),
    多 09-28 (中秋开市日), 多 10-08 (国庆开市日); 2025 多 04-07 (清明开市日).
    离线回退 (akshare 日历不可用) 时, 这些会把工作日误判反.
    """
    monkeypatch.setenv("ATA_CALENDAR_FETCH", "0")

    # 春节 2/15-2/23 休市, 2/24 起开市
    assert tc.is_market_session("2026-02-17") is False  # 周二, 春节
    assert tc.is_market_session("2026-02-23") is False  # 周一, 修正前误判为交易日
    assert tc.is_market_session("2026-02-24") is True  # 开市

    # 端午 6/19-6/21 休市, 6/22 起开市
    assert tc.is_market_session("2026-06-19") is False
    assert tc.is_market_session("2026-06-22") is True  # 修正前误判为休市

    # 中秋 9/25-9/27 休市, 9/28 起开市
    assert tc.is_market_session("2026-09-25") is False
    assert tc.is_market_session("2026-09-28") is True  # 修正前误判为休市

    # 2025 清明 4/4-4/6 休市, 4/7 起开市 (修正前误判 4/7 为休市)
    assert tc.is_market_session("2025-04-04") is False
    assert tc.is_market_session("2025-04-07") is True

    # 国庆 10/1-10/7 休市
    assert tc.is_market_session("2026-10-01") is False
    assert tc.is_market_session("2026-10-07") is False
    assert tc.is_market_session("2026-10-08") is True
