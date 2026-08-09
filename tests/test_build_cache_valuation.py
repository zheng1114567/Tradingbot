"""Tests for tushare sector valuation aggregation (2026-08-08).

``_cache_sector_valuation`` pulls whole-market PE/PB via ``daily_basic`` (rate
limited 1/hour on this token) and aggregates per industry using the
``stock_basic`` industry map. The aggregation itself is a pure function so it
can be tested offline; the API permission path was verified live (daily_basic
5,535 rows, stock_basic industry="证券" → 50 stocks).

Covers:
* ``_aggregate_sector_valuation`` — median/mean/sample/per-industry cross-section
  percentile, PE-percentile ranking, empty handling.
* ``_cache_sector_valuation`` — skips without token; skips on API failure;
  writes cache with ``_meta``.
"""

from __future__ import annotations

import json

import pandas as pd

from advanced_trading_agent.data_agent.build_cache import (
    _aggregate_sector_valuation,
    _cache_sector_valuation,
)


def _daily_basic_df():
    return pd.DataFrame(
        {
            "ts_code": [
                "600030.SH",
                "601688.SH",
                "600837.SH",  # 证券 x3
                "300760.SZ",
                "300015.SZ",  # 医疗服务 x2
            ],
            "pe_ttm": [10.0, 20.0, 30.0, 40.0, 50.0],
            "pb": [1.0, 1.5, 2.0, 3.0, 4.0],
        }
    )


def _industry_map_df():
    return pd.DataFrame(
        {
            "ts_code": [
                "600030.SH",
                "601688.SH",
                "600837.SH",
                "300760.SZ",
                "300015.SZ",
            ],
            "industry": ["证券", "证券", "证券", "医疗服务", "医疗服务"],
        }
    )


# ---------------------------------------------------------------------------
# _aggregate_sector_valuation
# ---------------------------------------------------------------------------


def test_aggregate_median_and_percentile():
    out = _aggregate_sector_valuation(_daily_basic_df(), _industry_map_df())
    sz = out["证券"]
    assert sz["sample_count"] == 3
    assert sz["pe_ttm_median"] == 20.0
    assert abs(sz["pe_ttm_mean"] - 20.0) < 1e-9
    assert sz["pb_median"] == 1.5
    med = out["医疗服务"]
    assert med["sample_count"] == 2
    assert med["pe_ttm_median"] == 45.0
    # 横截面分位: 证券 PE 中位数 20 < 医疗服务 45 → 证券分位 0
    assert sz["pe_percentile"] == 0.0
    assert med["pe_percentile"] == 1.0


def test_aggregate_drops_unknown_industry():
    daily = pd.DataFrame(
        {
            "ts_code": ["600030.SH", "000001.SZ"],
            "pe_ttm": [10.0, 12.0],
            "pb": [1.0, 0.8],
        }
    )
    industry_map = pd.DataFrame({"ts_code": ["600030.SH"], "industry": ["证券"]})
    out = _aggregate_sector_valuation(daily, industry_map)
    assert "证券" in out
    assert "000001.SZ" not in out  # 无行业映射的股票不进任何行业


def test_aggregate_empty_inputs():
    out = _aggregate_sector_valuation(
        pd.DataFrame(columns=["ts_code", "pe_ttm", "pb"]),
        pd.DataFrame(columns=["ts_code", "industry"]),
    )
    assert out == {}


# ---------------------------------------------------------------------------
# _cache_sector_valuation
# ---------------------------------------------------------------------------


def test_cache_skips_without_token(tmp_path, monkeypatch):
    # 2026-08-13: 东财优先 (免费不限额, 无需 token) — 无 token 时仍试东财;
    # 东财也失败 → 不写缓存。
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.build_cache.config",
        type(
            "Cfg",
            (),
            {"get": lambda self, k, d=None: "" if k == "tushare_token" else d},
        )(),
    )

    def _eastmoney_fail(*a, **k):
        raise RuntimeError("eastmoney down")

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.collector.get_valuation_eastmoney",
        _eastmoney_fail,
    )
    _cache_sector_valuation(tmp_path, "2026-08-07")
    assert not (tmp_path / "sector_valuation_2026-08-07.json").exists()


def test_cache_skips_on_api_failure(tmp_path, monkeypatch):
    cfg = type(
        "Cfg", (), {"get": lambda self, k, d=None: "tok" if k == "tushare_token" else d}
    )()

    def _fail(*a, **k):
        raise RuntimeError("daily_basic rate limited (1/hour)")

    def _eastmoney_fail(*a, **k):
        raise RuntimeError("eastmoney down")

    monkeypatch.setattr("advanced_trading_agent.data_agent.build_cache.config", cfg)
    monkeypatch.setattr("tushare.pro_api", lambda tok: _fail)
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.collector.get_valuation_eastmoney",
        _eastmoney_fail,
    )
    _cache_sector_valuation(tmp_path, "2026-08-07")
    assert not (tmp_path / "sector_valuation_2026-08-07.json").exists()


def test_cache_writes_aggregation(tmp_path, monkeypatch):
    cfg = type(
        "Cfg", (), {"get": lambda self, k, d=None: "tok" if k == "tushare_token" else d}
    )()

    class _Pro:
        def daily_basic(self, **kw):
            return _daily_basic_df()

        def stock_basic(self, **kw):
            return _industry_map_df()

    # 2026-08-13: 东财失败 → fallback tushare 路径
    def _eastmoney_fail(*a, **k):
        raise RuntimeError("eastmoney down")

    monkeypatch.setattr("advanced_trading_agent.data_agent.build_cache.config", cfg)
    monkeypatch.setattr("tushare.pro_api", lambda tok: _Pro())
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.collector.get_valuation_eastmoney",
        _eastmoney_fail,
    )
    _cache_sector_valuation(tmp_path, "2026-08-07")
    path = tmp_path / "sector_valuation_2026-08-07.json"
    assert path.exists()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["证券"]["pe_ttm_median"] == 20.0
    assert data["_meta"]["trade_date"] == "2026-08-07"
    assert data["_meta"]["data_source"] == "tushare_daily_basic"


def test_industry_map_upgrades_coarse_baostock(tmp_path):
    """baostock 门类粒度 (J67资本市场服务) 应被 tushare 细分粒度覆盖."""
    from advanced_trading_agent.data_agent.build_cache import _load_industry_map

    coarse = {
        "600030.SH": "J67资本市场服务",
        "601688.SH": "J67资本市场服务",
        "600519.SH": "C15酒、饮料和精制茶制造业",
    }
    (tmp_path / "industry_map.json").write_text(json.dumps(coarse), encoding="utf-8")
    fine = pd.DataFrame(
        {
            "ts_code": ["600030.SH", "601688.SH", "600519.SH"],
            "name": ["中信证券", "华泰证券", "贵州茅台"],
            "industry": ["证券", "证券", "白酒"],
        }
    )

    class _Pro:
        def stock_basic(self, **kw):
            return fine

    df = _load_industry_map(tmp_path, _Pro())
    mapping = dict(zip(df["ts_code"], df["industry"]))
    assert mapping["600030.SH"] == "证券"  # 细分覆盖
    on_disk = json.loads((tmp_path / "industry_map.json").read_text(encoding="utf-8"))
    assert on_disk["600030.SH"] == "证券"


def test_industry_map_reuses_fine_grained(tmp_path):
    """已是细分粒度 (含「证券」) → 直接复用, 不重复拉 tushare."""
    from advanced_trading_agent.data_agent.build_cache import _load_industry_map

    fine = {"600030.SH": "证券", "600519.SH": "白酒"}
    (tmp_path / "industry_map.json").write_text(json.dumps(fine), encoding="utf-8")

    def _fail(*a, **k):
        raise AssertionError("fine-grained map should be reused, no tushare call")

    df = _load_industry_map(tmp_path, _fail)
    mapping = dict(zip(df["ts_code"], df["industry"]))
    assert mapping["600030.SH"] == "证券"
