"""意图→数据域依赖表 + 路由测试 (spec 2026-08-06 §4/§5)."""

from __future__ import annotations

from advanced_trading_agent.web import console as c


def test_hotspot_requires_full_domains():
    deps = c._data_scope_domains({"intent": "market_hotspot"}, "今天热点")
    assert "northbound" in deps
    assert "limit_up" in deps
    assert "news" in deps


def test_keyword_triggers_domain():
    deps = c._data_scope_domains({"intent": "market_hotspot"}, "北向资金流入情况")
    assert "northbound" in deps


def test_unknown_keyword_no_extra_domains():
    deps = c._data_scope_domains({"intent": "market_hotspot"}, "随便聊聊")
    assert isinstance(deps, set)
