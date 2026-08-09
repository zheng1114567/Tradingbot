"""market_hotspot._worker_specs 注入 proxy 旁证约束 — Sprint 0 / ADR-0031 T6.

注意: 不会修改现有 common_head 内容, 仅追加一段 PROXY_GUARD_BLOCK.
不依赖外部网络; 不调真实 LLM.
"""

from __future__ import annotations

from typing import Any

import pytest

from advanced_trading_agent.roundtable.market_hotspot import PROXY_GUARD_BLOCK


def test_proxy_guard_block_text():
    """proxy 旁证约束文本必须含 is_proxy 与『不得作为主因』语义。"""
    assert "is_proxy" in PROXY_GUARD_BLOCK
    assert "旁证" in PROXY_GUARD_BLOCK
    assert "不得" in PROXY_GUARD_BLOCK or "禁止" in PROXY_GUARD_BLOCK


def test_proxy_guard_block_lists_block_proxy_methods():
    """约束中应列出默认屏蔽的 method（get_northbound_top10）。"""
    assert "get_northbound_top10" in PROXY_GUARD_BLOCK


def test_proxy_guard_block_default_methods_set():
    """暴露给上层调用的默认 block_proxy_methods。"""
    from advanced_trading_agent.roundtable import market_hotspot as mh
    assert hasattr(mh, "DEFAULT_BLOCK_PROXY_METHODS")
    assert "get_northbound_top10" in mh.DEFAULT_BLOCK_PROXY_METHODS