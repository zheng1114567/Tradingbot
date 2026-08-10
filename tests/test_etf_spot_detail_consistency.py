"""get_etf_spot_detail 口径统一测试 (2026-08-10 用户反馈).

背景: 历史缓存 (7/10~8/6) 顶层 premium_discount 为 None, 但 raw.基金折价率
有值; 注入 _build_etf_pool_context 有 raw fallback, 工具没有 → 同一缓存
注入显示折溢、工具返回 null → LLM 判定"数据源不一致"。修复: 工具加 raw
fallback + 返回 date 标注。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from advanced_trading_agent.tool_nodes.roundtable_tools import get_etf_spot_detail


def test_get_etf_spot_detail_falls_back_to_raw_premium(monkeypatch):
    """顶层 premium_discount=None + raw.基金折价率有值 → 返回 raw 值 (口径统一)。"""

    def fake_spot(td):
        return [
            {
                "code": "512200.SH",
                "name": "房地产ETF南方",
                "latest_price": 1.207,
                "premium_discount": None,  # 历史缓存: 顶层缺失
                "raw": {"基金折价率": -0.33, "成交额": 12345},
            }
        ]

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_etf_spot",
        fake_spot,
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.trading_calendar.resolve_market_trade_date",
        lambda td: td or "2026-07-30",
    )
    r = get_etf_spot_detail(code="512200.SH", trade_date="2026-07-30")
    assert r["ok"] is True
    assert r["premium_discount"] == -0.33, r
    assert r["date"] == "2026-07-30"


def test_get_etf_spot_detail_keeps_top_level_premium_when_present(monkeypatch):
    """顶层 premium_discount 有值 → 直接用 (不 fallback)。"""

    def fake_spot(td):
        return [
            {
                "code": "520600.SH",
                "name": "港股通汽车ETF广发",
                "premium_discount": 0.38,
                "raw": {"基金折价率": -0.06},
            }
        ]

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_etf_spot",
        fake_spot,
    )
    r = get_etf_spot_detail(code="520600.SH", trade_date="2026-08-07")
    assert r["ok"] is True
    assert r["premium_discount"] == 0.38, r


def test_get_etf_spot_detail_null_when_no_data_anywhere(monkeypatch):
    """顶层与 raw 都无折溢 → null + 不报错 (LLM 应写 [数据缺失])。"""

    def fake_spot(td):
        return [{"code": "512200.SH", "name": "x", "premium_discount": None}]

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_etf_spot",
        fake_spot,
    )
    r = get_etf_spot_detail(code="512200.SH", trade_date="2026-07-30")
    assert r["ok"] is True
    assert r["premium_discount"] is None
