"""板块排名/轮动工具的"向前找最近缓存"兜底测试 (2026-08-10 用户反馈).

背景: 周末/节假日/未构建交易日没有 sector_ranking 缓存, 工具此前直接报空
("无 X 板块排名缓存" / "数据不足") — 用户问"没有周末的数据就用前几天的不行吗"。
修复: get_sector_rank 缺失日向前找最近有缓存的日期 (标注 fallback_from);
get_sector_rotation 回溯跳过缺失日、放宽窗口凑够 lookback 个有效日。
"""
from __future__ import annotations

import json

import pytest

from advanced_trading_agent.tool_nodes.roundtable_tools import (
    get_sector_rank,
    get_sector_rotation,
)


class _FakeCache:
    def __init__(self, cache_dir):
        self.cache_dir = cache_dir


def _write_ranking(cache_dir, td: str, sectors: list[str]) -> None:
    path = cache_dir / f"sector_ranking_{td}.json"
    path.write_text(
        json.dumps(
            [
                {"sector_name": s, "change_pct": 1.0, "strength_score": 5.0, "rank": i}
                for i, s in enumerate(sectors, start=1)
            ]
        ),
        encoding="utf-8",
    )


def test_sector_rank_falls_forward_to_recent_cache(tmp_path, monkeypatch):
    """缺失日 → 向前找最近有缓存的交易日 (用前几天的, 不报空)。"""
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.LocalCache",
        lambda: _FakeCache(tmp_path),
    )
    _write_ranking(tmp_path, "2026-08-04", ["半导体", "证券"])
    # 8/7 无缓存 → 向前找到 8/4
    r = get_sector_rank(trade_date="2026-08-07")
    assert r["ok"] is True
    assert r["trade_date"] == "2026-08-04"
    assert r["fallback_from"] == "2026-08-04"
    assert r["records"][0]["sector"] == "半导体"


def test_sector_rank_no_cache_anywhere_reports_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.LocalCache",
        lambda: _FakeCache(tmp_path),
    )
    r = get_sector_rank(trade_date="2026-08-07")
    assert r["ok"] is False
    assert "无" in r["error"]


def test_sector_rotation_skips_weekends_and_gathers_recent_days(tmp_path, monkeypatch):
    """周末/缺失日跳过, 放宽窗口凑够有效日 — 没有周末数据就用前几天的。"""
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.LocalCache",
        lambda: _FakeCache(tmp_path),
    )
    # 只构建 8/7, 8/6, 8/5 (8/10 当天与 8/8-8/9 周末无缓存)
    _write_ranking(tmp_path, "2026-08-07", ["半导体", "医药"])
    _write_ranking(tmp_path, "2026-08-06", ["半导体", "证券"])
    _write_ranking(tmp_path, "2026-08-05", ["医药", "证券"])

    r = get_sector_rotation(trade_date="2026-08-10", lookback_days=5)
    assert r["ok"] is True, r
    assert r["days_covered"] == 3, r  # 8/7, 8/6, 8/5 (跳过周末/缺失日)
    assert "半导体" in {l["sector"] for l in r["leaders"]}


def test_sector_rotation_still_reports_insufficient_when_truly_sparse(tmp_path, monkeypatch):
    """只有一个有效日 → 仍报数据不足 (至少需要 2 日, 不硬凑)。"""
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.LocalCache",
        lambda: _FakeCache(tmp_path),
    )
    _write_ranking(tmp_path, "2026-08-07", ["半导体"])
    r = get_sector_rotation(trade_date="2026-08-10", lookback_days=5)
    assert r["ok"] is False
    assert "数据不足" in r["error"]
