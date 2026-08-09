"""_QUANT_KEYWORDS 白名单扩词 — Sprint 0 / ADR-0036."""

from __future__ import annotations

from advanced_trading_agent.roundtable.roundtable_engine import (
    _QUANT_KEYWORDS,
    _is_out_of_scope_protected,
)


def test_quant_keywords_have_minimum_coverage():
    """核心量化术语必须存在。"""
    required = [
        "板块", "ETF", "北向", "涨停", "跌停", "估值", "圆桌", "研报",
        "量化", "对冲", "Alpha", "半导体", "新能源", "医药", "白酒",
        "stock", "etf", "market", "宏观", "PMI",
    ]
    for kw in required:
        assert kw in _QUANT_KEYWORDS, f"missing quant keyword: {kw}"


def test_is_out_of_scope_protected_basic():
    assert _is_out_of_scope_protected("分析一下今天的板块轮动") is True
    assert _is_out_of_scope_protected("半导体能买吗") is True
    assert _is_out_of_scope_protected("How is the A-share market?") is True


def test_is_out_of_scope_protected_irrelevant():
    assert _is_out_of_scope_protected("今天天气怎么样") is False
    assert _is_out_of_scope_protected("写一段 Python 代码") is False
    assert _is_out_of_scope_protected("讲个笑话") is False
    assert _is_out_of_scope_protected("作一首诗") is False
    assert _is_out_of_scope_protected("什么是相对论") is False


def test_is_out_of_scope_protected_empty_returns_true():
    """空 question → True (保留现有行为, 不拒答)."""
    assert _is_out_of_scope_protected("") is True
    assert _is_out_of_scope_protected("   ") is True


def test_is_out_of_scope_protected_english_quant():
    assert _is_out_of_scope_protected("what is the ETF flow today") is True
    assert _is_out_of_scope_protected("stock market outlook") is True


def test_is_out_of_scope_protected_industry_names():
    for industry in ["半导体", "新能源", "医药", "消费", "银行", "光伏", "白酒"]:
        assert _is_out_of_scope_protected(f"{industry}板块怎么看") is True