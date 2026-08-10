"""Tests for northbound snapshot fix (2026-08-08).

Real northbound flow is no longer published (regulatory pause since 2024-08).
``_cache_northbound_proxy`` now prefers real dragon-tiger net-buy (with names)
and falls back to a corrected turnover proxy that excludes index codes.

Covers:
* ``_is_index_code`` — index filtering (000001.SH was leaking 1.2T turnover).
* dragon-tiger priority + sorting + Top20 + ``_source`` tag.
* turnover-proxy fallback excludes index codes.
* injection layer renders the right caveat per data source.
"""

from __future__ import annotations

import json

import pandas as pd

from advanced_trading_agent.data_agent.build_cache import (
    _cache_northbound_proxy,
    _is_index_code,
)


# ---------------------------------------------------------------------------
# _is_index_code
# ---------------------------------------------------------------------------


def test_is_index_code():
    assert _is_index_code("000001.SH") is True  # 上证指数
    assert _is_index_code("000300.SH") is True  # 沪深300
    assert _is_index_code("399001.SZ") is True  # 深证成指
    assert _is_index_code("399006.SZ") is True  # 创业板指
    assert _is_index_code("600519.SH") is False  # 贵州茅台
    assert _is_index_code("000001.SZ") is False  # 平安银行
    assert _is_index_code("300750.SZ") is False  # 宁德时代
    assert _is_index_code("") is False


# ---------------------------------------------------------------------------
# _cache_northbound_proxy: dragon-tiger priority
# ---------------------------------------------------------------------------


def test_northbound_prefers_dragon_tiger(tmp_path, monkeypatch):
    rows = [
        {"code": "600030", "name": "中信证券", "net_buy": 5.0e8, "date": "2026-08-07"},
        {"code": "000001", "name": "平安银行", "net_buy": 1.0e8, "date": "2026-08-07"},
        {"code": "601398", "name": "工商银行", "net_buy": -2.0e8, "date": "2026-08-07"},
    ]
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_dragon_tiger",
        lambda td: rows,
    )
    _cache_northbound_proxy(tmp_path, "2026-08-07")
    out = json.loads(
        (tmp_path / "northbound_top10_2026-08-07_proxy.json").read_text("utf-8")
    )
    assert len(out) == 3
    assert out[0]["code"] == "600030"  # 按净买降序
    assert out[0]["name"] == "中信证券"  # 龙虎榜带名称
    assert all(r["_source"] == "dragon_tiger" for r in out)


def test_northbound_fallback_excludes_indices(tmp_path, monkeypatch):
    # 龙虎榜为空 → 成交额 proxy 兜底; daily 里混入指数必须被排除。
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_dragon_tiger",
        lambda td: [],
    )
    df = pd.DataFrame(
        {
            "ticker": ["000001.SH", "600519.SH", "300750.SZ", "399001.SZ"],
            "trade_date": pd.to_datetime(["2026-08-07"] * 4),
            "amount": [1.2e12, 8.0e9, 6.0e9, 9.0e11],  # 指数 1.2万亿 排最前
            "volume": [0, 0, 0, 0],
            "close": [0, 0, 0, 0],
        }
    )

    class _FakeStore:
        def __init__(self, cache_dir):
            self.cache_dir = cache_dir

        def ensure_all_migrated(self):
            pass

        def read_universe(self, *a, **k):
            return df

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.build_cache.DailyStore", _FakeStore
    )
    _cache_northbound_proxy(tmp_path, "2026-08-07")
    # ADR-0031: proxy 数据显式命名 `_proxy.json`
    out = json.loads(
        (tmp_path / "northbound_top10_2026-08-07_proxy.json").read_text("utf-8")
    )
    codes = [r["code"] for r in out]
    assert "000001.SH" not in codes  # 指数被排除
    assert "399001.SZ" not in codes  # 深证成指被排除
    assert codes == ["600519.SH", "300750.SZ"]  # 只留个股, 按成交额降序
    assert all(r["_source"] == "turnover_proxy" for r in out)


def test_northbound_already_cached_skips(tmp_path, monkeypatch):
    (tmp_path / "northbound_top10_2026-08-07.json").write_text(
        json.dumps([{"code": "600030", "_source": "dragon_tiger"}]), encoding="utf-8"
    )
    called = False

    def _fail(*a, **k):
        nonlocal called
        called = True
        raise AssertionError("should not be called when cached exists")

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_dragon_tiger", _fail
    )
    _cache_northbound_proxy(tmp_path, "2026-08-07")
    assert not called


# ---------------------------------------------------------------------------
# Injection layer caveat per source
# ---------------------------------------------------------------------------


def test_injection_caveat_dragon_tiger(tmp_path, monkeypatch):
    from advanced_trading_agent.roundtable.market_hotspot import (
        _build_market_tier1_context,
    )

    # 2026-08-10: tier 缓存命中会绕过 mock — 测试禁用缓存隔离
    monkeypatch.setattr(
        "advanced_trading_agent.roundtable.market_hotspot._tier_cache_get",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_limit_up",
        lambda td: {},
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_market_breadth",
        lambda td: {},
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_northbound_top10",
        lambda td: [
            {
                "code": "600030",
                "name": "中信证券",
                "net_buy": 5.0e8,
                "_source": "dragon_tiger",
            }
        ],
    )
    out = _build_market_tier1_context("2026-08-07")
    assert "中信证券" in out
    assert "龙虎榜资金净买" in out


def test_injection_caveat_proxy(tmp_path, monkeypatch):
    from advanced_trading_agent.roundtable.market_hotspot import (
        _build_market_tier1_context,
    )

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_limit_up",
        lambda td: {},
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_market_breadth",
        lambda td: {},
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_northbound_top10",
        lambda td: [
            {
                "code": "600030",
                "name": "",
                "net_buy": 5.0e8,
                "_source": "turnover_proxy",
            }
        ],
    )
    out = _build_market_tier1_context("2026-08-07")
    assert "非北向; 北向实时已监管停披" in out
