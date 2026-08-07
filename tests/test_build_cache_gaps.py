"""Tests for build_cache._cache_gaps — northbound_top10 gap detection.

Regression (2026-08-08): northbound_top10 was missing from the required list,
so a missing northbound file never triggered a build → the reader fell back to
the previous 5 days forever even when daily data was ready.

Daily-coverage threshold (2026-08-08): _daily_cache_covers_trade_date 原来只
要求"至少一个 parquet 覆盖该日"就判 ready → 603 个 daily parquet 中仅 29 个
覆盖 2026-08-07 时 build 仍被跳过 (Local cache hit) → 扫描时逐票实时抓
baostock 2-6s/只, 单次扫描 11.8s。现在阈值改为 DAILY_COVERAGE_MIN=30 (扫描池
规模), 防单文件假 ready。
"""

from __future__ import annotations

import datetime
import json

import pyarrow as pa
import pyarrow.parquet as pq

from advanced_trading_agent.data_agent.build_cache import (
    DAILY_COVERAGE_MIN,
    _cache_gaps,
)


def _seed_required(cache_dir, trade_date: str) -> None:
    """Create the other required cache files so only northbound is the delta."""
    (cache_dir / "board_index.json").write_text("[]", encoding="utf-8")
    (cache_dir / f"sector_ranking_{trade_date}.json").write_text("[]", encoding="utf-8")
    (cache_dir / f"dragon_tiger_{trade_date}.json").write_text("[]", encoding="utf-8")
    (cache_dir / f"limit_up_{trade_date}.json").write_text("[]", encoding="utf-8")
    (cache_dir / f"risk_{trade_date}.json").write_text("{}", encoding="utf-8")


def _seed_daily_parquets(daily_dir, trade_date: str, count: int) -> None:
    """Write *count* daily parquet files, each containing *trade_date*.

    Each file carries a distinct ticker so the count is a proxy for
    "how many instruments have data for the day".
    """
    daily_dir.mkdir(parents=True, exist_ok=True)
    day = datetime.date.fromisoformat(trade_date)
    for i in range(count):
        code = 600000 + i
        pq.write_table(
            pa.table(
                {
                    "ticker": [f"{code:06d}.SH"],
                    "trade_date": [day],
                    "open": [10.0],
                    "high": [10.5],
                    "low": [9.9],
                    "close": [10.2],
                    "volume": [1000],
                    "amount": [1_000_000.0],
                }
            ),
            daily_dir / f"{code:06d}.SH.parquet",
        )


def test_missing_northbound_counts_as_gap(tmp_path):
    td = "2026-08-07"
    cache_dir = tmp_path / "local_cache"
    cache_dir.mkdir()
    _seed_required(cache_dir, td)
    # 30+ 个 daily parquet 覆盖该日 → daily_parquet 不构成 gap, 只有 northbound 是 delta
    _seed_daily_parquets(cache_dir / "daily", td, DAILY_COVERAGE_MIN)

    gaps = _cache_gaps(cache_dir, td)
    assert "northbound_top10" in gaps, f"northbound must be a gap, got {gaps}"
    assert "daily_parquet" not in gaps, f"daily must be ready, got {gaps}"


def test_present_northbound_not_a_gap(tmp_path):
    td = "2026-08-06"
    cache_dir = tmp_path / "local_cache"
    cache_dir.mkdir()
    _seed_required(cache_dir, td)
    (cache_dir / f"northbound_top10_{td}.json").write_text(
        json.dumps([{"code": "000001.SH"}]), encoding="utf-8"
    )

    gaps = _cache_gaps(cache_dir, td)
    assert "northbound_top10" not in gaps, f"unexpected gap {gaps}"


# -- daily_parquet 覆盖阈值 (DAILY_COVERAGE_MIN) ----------------------------


def test_single_daily_parquet_counts_as_gap(tmp_path):
    """回归: 只有 1 个 parquet 覆盖该日 → daily_parquet 必须算 gap (防单文件假 ready)."""
    td = "2026-08-07"
    cache_dir = tmp_path / "local_cache"
    cache_dir.mkdir()
    _seed_required(cache_dir, td)
    _seed_daily_parquets(cache_dir / "daily", td, 1)

    gaps = _cache_gaps(cache_dir, td)
    assert "daily_parquet" in gaps, f"1 个 parquet 覆盖不算 ready, got {gaps}"


def test_below_threshold_daily_parquets_counts_as_gap(tmp_path):
    """边界: DAILY_COVERAGE_MIN - 1 个覆盖该日 → 仍算 gap."""
    td = "2026-08-07"
    cache_dir = tmp_path / "local_cache"
    cache_dir.mkdir()
    _seed_required(cache_dir, td)
    _seed_daily_parquets(cache_dir / "daily", td, DAILY_COVERAGE_MIN - 1)

    gaps = _cache_gaps(cache_dir, td)
    assert "daily_parquet" in gaps, (
        f"{DAILY_COVERAGE_MIN - 1} 个覆盖不算 ready, got {gaps}"
    )


def test_daily_parquets_at_threshold_not_a_gap(tmp_path):
    """DAILY_COVERAGE_MIN 个 parquet 覆盖该日 → daily_parquet 不再算 gap."""
    td = "2026-08-07"
    cache_dir = tmp_path / "local_cache"
    cache_dir.mkdir()
    _seed_required(cache_dir, td)
    _seed_daily_parquets(cache_dir / "daily", td, DAILY_COVERAGE_MIN)

    gaps = _cache_gaps(cache_dir, td)
    assert "daily_parquet" not in gaps, (
        f"{DAILY_COVERAGE_MIN} 个覆盖应 ready, got {gaps}"
    )
