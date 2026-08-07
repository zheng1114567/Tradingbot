"""Tests for build_cache._cache_gaps — northbound_top10 gap detection.

Regression (2026-08-08): northbound_top10 was missing from the required list,
so a missing northbound file never triggered a build → the reader fell back to
the previous 5 days forever even when daily data was ready.
"""

from __future__ import annotations

import json

from advanced_trading_agent.data_agent.build_cache import _cache_gaps


def _seed_required(cache_dir, trade_date: str) -> None:
    """Create the other required cache files so only northbound is the delta."""
    (cache_dir / "board_index.json").write_text("[]", encoding="utf-8")
    (cache_dir / f"sector_ranking_{trade_date}.json").write_text("[]", encoding="utf-8")
    (cache_dir / f"dragon_tiger_{trade_date}.json").write_text("[]", encoding="utf-8")
    (cache_dir / f"limit_up_{trade_date}.json").write_text("[]", encoding="utf-8")
    (cache_dir / f"risk_{trade_date}.json").write_text("{}", encoding="utf-8")


def test_missing_northbound_counts_as_gap(tmp_path):
    td = "2026-08-07"
    cache_dir = tmp_path / "local_cache"
    cache_dir.mkdir()
    _seed_required(cache_dir, td)
    # daily parquet 覆盖该日, 避免 daily_parquet gap 干扰断言
    daily_dir = cache_dir / "daily"
    daily_dir.mkdir()
    import pyarrow.parquet as pq
    import pyarrow as pa

    pq.write_table(
        pa.table(
            {
                "ticker": ["600000.SH"],
                "trade_date": [__import__("datetime").date(2026, 8, 7)],
                "open": [10.0],
                "high": [10.5],
                "low": [9.9],
                "close": [10.2],
                "volume": [1000],
                "amount": [1_000_000.0],
            }
        ),
        daily_dir / "600000.SH.parquet",
    )

    gaps = _cache_gaps(cache_dir, td)
    assert "northbound_top10" in gaps, f"northbound must be a gap, got {gaps}"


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
