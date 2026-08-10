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


def test_get_etf_holdings_parses_fundf10(monkeypatch):
    """ETF 前十大持仓解析 (天天基金 fundf10, 2026-08-10 换源).

    东财 push2 被 DPI 屏蔽但 fundf10 域可用; 港股持仓用 5 位代码。
    """
    import requests as _req

    fake_html = (
        "<h4>截至：<font class='px12'>2026-06-30</font></h4>"
        "<table><tbody>"
        "<tr><td>1</td><td><a href='//quote.eastmoney.com/unify/r/1.603259'>603259</a></td>"
        "<td class='tol'><a href='x'>药明康德</a></td><td class='tor'>29.20%</td></tr>"
        "<tr><td>2</td><td><a href='//quote.eastmoney.com/unify/r/116.01801'>01801</a></td>"
        "<td class='tol'><a href='x'>信达生物</a></td><td class='tor'>15.80%</td></tr>"
        "</tbody></table>"
    )

    class _FakeResp:
        text = fake_html
        status_code = 200

        def raise_for_status(self):
            pass

    monkeypatch.setattr(
        "advanced_trading_agent.tool_nodes.roundtable_tools.requests.get",
        lambda *a, **k: _FakeResp(),
    )
    r = get_etf_holdings("512010.SH", top_n=10)
    assert r["ok"] is True
    assert r["report_date"] == "2026-06-30"
    codes = [(h["code"], h["name"], h["weight_pct"]) for h in r["holdings"]]
    assert ("603259", "药明康德", 29.2) in codes
    assert ("01801", "信达生物", 15.8) in codes  # 港股 5 位代码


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
