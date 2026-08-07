"""Tests for build_cache daily snapshot vendor priority.

Regression (2026-08-08): build 主路径 _cache_daily_snapshot 直连
_cache_via_baostock（单 socket 串行 500 只 = 16-50 分钟）。东财 kline
HTTP 是主源（并发 ~0.3s/只），baostock 降级。
"""

from __future__ import annotations


def test_snapshot_prefers_eastmoney_over_baostock(tmp_path, monkeypatch):
    """_cache_daily_snapshot 应优先调 _cache_via_eastmoney，成功则不碰 baostock."""
    from advanced_trading_agent.data_agent import build_cache as bc

    board_index = {
        "板块A": [{"code": "600000.SH"}, {"code": "600001.SH"}],
        "板块B": [{"code": "000001.SZ"}],
    }
    calls: list[str] = []

    monkeypatch.setattr(
        bc, "_cache_via_eastmoney", lambda *a, **k: calls.append("eastmoney") or 2
    )
    monkeypatch.setattr(
        bc, "_cache_via_baostock", lambda *a, **k: calls.append("baostock") or 0
    )
    monkeypatch.setattr(
        bc, "_cache_via_mootdx", lambda *a, **k: calls.append("mootdx") or 0
    )

    cached = bc._cache_daily_snapshot(tmp_path, board_index, "2026-08-07")
    assert cached == 2
    assert calls == ["eastmoney"], f"expected eastmoney first, got {calls}"


def test_snapshot_falls_back_to_baostock_when_eastmoney_empty(tmp_path, monkeypatch):
    """东财全 0 时降级 baostock（不静默返回 0）."""
    from advanced_trading_agent.data_agent import build_cache as bc

    board_index = {
        "板块A": [{"code": "600000.SH"}],
    }
    calls: list[str] = []

    monkeypatch.setattr(
        bc, "_cache_via_eastmoney", lambda *a, **k: calls.append("eastmoney") or 0
    )
    monkeypatch.setattr(
        bc, "_cache_via_baostock", lambda *a, **k: calls.append("baostock") or 1
    )
    monkeypatch.setattr(
        bc, "_cache_via_mootdx", lambda *a, **k: calls.append("mootdx") or 0
    )

    cached = bc._cache_daily_snapshot(tmp_path, board_index, "2026-08-07")
    assert cached == 1
    assert calls == ["eastmoney", "baostock"], f"expected fallback, got {calls}"


def test_cache_via_eastmoney_writes_parquet(tmp_path, monkeypatch):
    """_cache_via_eastmoney 通过 get_daily_eastmoney 抓取并写透本地缓存."""
    from advanced_trading_agent.data_agent import build_cache as bc

    daily_dir = tmp_path / "daily"
    daily_dir.mkdir(parents=True)

    fetched: list[str] = []

    def fake_get_daily_eastmoney(code, start_date=None, end_date=None, **kw):
        fetched.append(code)
        return [
            {
                "trade_date": "2026-08-07",
                "open": 1.0,
                "close": 1.1,
                "high": 1.2,
                "low": 0.9,
                "volume": 1000.0,
                "amount": 10000.0,
                "code": code,
                "data_source": "eastmoney",
            }
        ]

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.collector.get_daily_eastmoney",
        fake_get_daily_eastmoney,
    )

    cached = bc._cache_via_eastmoney(
        ["600000.SH", "000001.SZ"], daily_dir, "2026-08-07"
    )
    assert cached == 2
    assert fetched == ["600000.SH", "000001.SZ"]
