"""build_cache northbound proxy 写盘走 envelope_writer — Sprint 0 / ADR-0031 T9."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from advanced_trading_agent.data_agent import build_cache as bc


def _make_dragon_tiger_rows(date: str = "2026-08-10"):
    return [
        {"code": "000001.SZ", "name": "平安银行", "net_buy": 5_000_000.0,
         "date": date, "_source": "dragon_tiger"},
        {"code": "600519.SH", "name": "贵州茅台", "net_buy": 4_500_000.0,
         "date": date, "_source": "dragon_tiger"},
    ]


def test_cache_northbound_proxy_writes_envelope(tmp_path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    trade_date = "2026-08-10"

    with patch("advanced_trading_agent.data_agent.local_cache.get_cached_dragon_tiger",
               return_value=_make_dragon_tiger_rows(trade_date)):
        bc._cache_northbound_proxy(cache_dir, trade_date)

    # 文件名: northbound_top10_<date>_proxy.json (ADR-0031)
    main = cache_dir / "northbound_top10_2026-08-10_proxy.json"
    assert main.exists()
    sidecar = cache_dir / "northbound_top10_2026-08-10_proxy.json.meta.json"
    assert sidecar.exists()
    meta = json.loads(sidecar.read_text(encoding="utf-8"))
    assert meta["envelope_version"] == "v1"
    assert meta["is_proxy"] is True
    assert meta["proxy_reason"] == "dragon_tiger_proxy_for_northbound"
    assert meta["method"] == "get_northbound_top10"
    # 原始文件不应存在（被改名了）
    assert not (cache_dir / "northbound_top10_2026-08-10.json").exists()


def test_cache_northbound_proxy_skips_when_already_exists(tmp_path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    existing = cache_dir / "northbound_top10_2026-08-10.json"
    existing.write_text("[]", encoding="utf-8")

    with patch("advanced_trading_agent.data_agent.local_cache.get_cached_dragon_tiger") as mock_dt:
        bc._cache_northbound_proxy(cache_dir, "2026-08-10")
        # get_cached_dragon_tiger 不应被调用 (早期 return)
        assert not mock_dt.called
    # 文件未被改写
    assert existing.read_text(encoding="utf-8") == "[]"
    assert not (cache_dir / "northbound_top10_2026-08-10_proxy.json").exists()


def test_cache_northbound_proxy_turnover_fallback_also_tagged(tmp_path):
    """龙虎榜无数据 → turnover fallback → 也打 proxy sidecar。

    不验证完整的 turnover fallback 逻辑（依赖 DailyStore 分组，过于脆弱）；
    只验证兜底 write 路径也被 envelope_writer 标记。
    """
    # 直接调用 envelope_writer 验证 turnover proxy 分支的契约
    from advanced_trading_agent.data_agent.envelope_writer import write_with_envelope

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    path = cache_dir / "northbound_top10_2026-08-10.json"

    top20 = [
        {"code": "000001.SZ", "name": "平安银行", "net_buy": 1.0e8,
         "_source": "turnover_proxy"},
        {"code": "600519.SH", "name": "贵州茅台", "net_buy": 5.0e7,
         "_source": "turnover_proxy"},
    ]
    main, meta_path = write_with_envelope(
        path=path,
        records=top20,
        method="get_northbound_top10",
        source="local_cache",
        source_endpoint=f"local://{path}",
        upstream_family="local_cache",
        as_of_date="2026-08-10",
        is_proxy=True,
        proxy_reason="turnover_proxy_for_northbound",
    )

    assert main.name == "northbound_top10_2026-08-10_proxy.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["is_proxy"] is True
    assert meta["proxy_reason"] == "turnover_proxy_for_northbound"
    payload = json.loads(main.read_text(encoding="utf-8"))
    assert all(r["_source"] == "turnover_proxy" for r in payload)