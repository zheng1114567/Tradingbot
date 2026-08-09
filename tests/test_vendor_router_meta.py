"""vendor_router meta 透传 — Sprint 0 / ADR-0030+0031.

不破坏现有 route_to_vendor 签名; 新增 route_to_vendor_with_meta 同步返回
``VendorCallMeta`` (is_proxy / proxy_reason / method_data_status /
independent_upstream_count / chain_trace)。
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from advanced_trading_agent.data_agent.collector import UPSTREAM_FAMILY
from advanced_trading_agent.data_agent.vendor_router import (
    VendorCallMeta,
    route_to_vendor_with_meta,
)


def _register(method, vendor, fn, reg):
    """helper: 直接覆盖 _VENDOR_IMPLEMENTATIONS"""
    reg.setdefault(method, {})[vendor] = fn


@pytest.fixture
def fresh_vendor_registry():
    """隔离 vendor registry 改动。"""
    from advanced_trading_agent.data_agent import vendor_router as vr

    original = {k: dict(v) for k, v in vr._VENDOR_IMPLEMENTATIONS.items()}
    yield vr._VENDOR_IMPLEMENTATIONS
    vr._VENDOR_IMPLEMENTATIONS.clear()
    vr._VENDOR_IMPLEMENTATIONS.update(original)


def test_meta_same_upstream_is_proxy(fresh_vendor_registry):
    """两个 vendor 同源 → is_proxy=True（fallback 算 proxy）。"""
    def fake_a(*a, **kw): return [{"trade_date": "2026-08-10", "code": "000001.SZ", "close": 10.0}]
    def fake_b(*a, **kw): return [{"trade_date": "2026-08-10", "code": "000001.SZ", "close": 10.0}]

    from advanced_trading_agent.data_agent import vendor_router as vr
    vr._VENDOR_IMPLEMENTATIONS["get_daily"] = {
        "eastmoney": fake_a,
        "akshare": fake_b,  # 同 eastmoney_push2
    }

    # 让 eastmoney 失败 → 落到 akshare（仍为 eastmoney_push2 上游）
    with patch.object(vr, "call_with_vendor_guard", side_effect=[Exception("boom"), None]):
        # eastmoney 抛错 → fall through; akshare 成功
        pass

    # 直接调 route_to_vendor_with_meta；easiest: 让 eastmoney 返回空 → no_data；
    # akshare 返回真实数据 → success; 两者 upstream 一致 → is_proxy=True.
    def fake_a_no_data(*a, **kw): return []  # is_empty → no_data
    def fake_b_ok(*a, **kw): return [{"trade_date": "2026-08-10", "code": "000001.SZ", "close": 10.0}]
    vr._VENDOR_IMPLEMENTATIONS["get_daily"] = {
        "eastmoney": fake_a_no_data,
        "akshare": fake_b_ok,
    }
    # 强制 fallback chain = [eastmoney, akshare]
    with patch.object(vr, "get_vendor_chain", return_value=["eastmoney", "akshare"]):
        result, meta = route_to_vendor_with_meta(
            "get_daily", code="000001.SZ",
            _vendor_chain_override=["eastmoney", "akshare"],
        )

    assert isinstance(meta, VendorCallMeta)
    assert meta.is_proxy is True, "同源 fallback 应视为 proxy"
    assert "akshare" in meta.proxy_reason or "eastmoney_push2" in meta.proxy_reason
    assert meta.method_data_status in {"ok", "degraded"}
    assert meta.independent_upstream_count == 1
    assert meta.successful_vendor == "akshare"


def test_meta_independent_upstream_is_not_proxy(fresh_vendor_registry):
    """独立上游 (eastmoney vs baostock) → is_proxy=False。"""
    from advanced_trading_agent.data_agent import vendor_router as vr

    def fake_a_ok(*a, **kw): return [{"trade_date": "2026-08-10", "code": "000001.SZ", "close": 10.0}]
    def fake_b_ok(*a, **kw): return [{"trade_date": "2026-08-10", "code": "000001.SZ", "close": 11.0}]
    vr._VENDOR_IMPLEMENTATIONS["get_daily"] = {
        "eastmoney": fake_a_ok,  # eastmoney_push2
        "baostock": fake_b_ok,   # baostock_socket → 独立
    }
    # eastmoney 成功 → 直接返回, 不落到 baostock
    with patch.object(vr, "get_vendor_chain", return_value=["eastmoney", "baostock"]):
        result, meta = route_to_vendor_with_meta("get_daily", code="000001.SZ")

    assert meta.is_proxy is False
    assert meta.successful_vendor == "eastmoney"
    assert meta.independent_upstream_count == 1  # 实际只命中一个 vendor


def test_meta_method_data_status_insufficient_when_all_fail(fresh_vendor_registry):
    """全部 vendor 失败 → method_data_status=insufficient; sentinel 返回。"""
    from advanced_trading_agent.data_agent import vendor_router as vr

    def fake_empty(*a, **kw): return []
    vr._VENDOR_IMPLEMENTATIONS["get_daily"] = {
        "eastmoney": fake_empty,
        "akshare": fake_empty,
    }
    with patch.object(vr, "get_vendor_chain", return_value=["eastmoney", "akshare"]):
        result, meta = route_to_vendor_with_meta("get_daily", code="000001.SZ")

    assert meta.method_data_status == "insufficient"
    assert meta.is_proxy is True  # 同源 no_data
    assert isinstance(result, str) and result.startswith("NO_DATA_AVAILABLE")


def test_meta_chain_trace_records_all_attempts(fresh_vendor_registry):
    """chain_trace 记录每次 vendor 尝试的 status。"""
    from advanced_trading_agent.data_agent import vendor_router as vr

    def fake_a_empty(*a, **kw): return []
    def fake_b_ok(*a, **kw): return [{"trade_date": "2026-08-10", "code": "000001.SZ", "close": 10.0}]
    vr._VENDOR_IMPLEMENTATIONS["get_daily"] = {
        "eastmoney": fake_a_empty,
        "baostock": fake_b_ok,
    }
    with patch.object(vr, "get_vendor_chain", return_value=["eastmoney", "baostock"]):
        result, meta = route_to_vendor_with_meta("get_daily", code="000001.SZ")

    assert len(meta.chain_trace) == 2
    assert meta.chain_trace[0]["vendor"] == "eastmoney"
    assert meta.chain_trace[0]["status"] in {"no_data", "success"}
    assert meta.chain_trace[1]["vendor"] == "baostock"