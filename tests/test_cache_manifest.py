"""Regression tests for cache_manifest.json concurrency (Windows os.replace 竞争).

背景 (docs 见 web-server.err / web-server.log):
- 每次 get_daily 都会经 CacheManifest 读改写 cache_manifest.json
- web handler / 圆桌 tool call / 写穿缓存 / 自动刷新多线程并发调用
- Windows 上并发 os.replace 同一目标文件 → [WinError 5] 拒绝访问
- 本地缓存供应商整体抛错 → 降级到全挂的网络供应商链

修复目标:
1. 并发读改写不抛异常、不丢条目 (进程级锁)
2. 纯缓存命中路径不重写 manifest (消除读路径的写放大)
"""

from __future__ import annotations

import threading

import pandas as pd

from advanced_trading_agent.data_agent.cache_manifest import CacheManifest
from advanced_trading_agent.data_agent.local_cache import LocalCache


def test_concurrent_update_daily_no_errors_no_lost_entries(tmp_path):
    """并发写 cache_manifest.json: 不抛异常, 且所有条目都不丢。"""
    n_threads = 24
    barrier = threading.Barrier(n_threads)
    errors: list[BaseException] = []

    def worker(i: int) -> None:
        try:
            barrier.wait(timeout=10)
            manifest = CacheManifest(tmp_path)
            manifest.update_daily(
                ticker=f"6000{i:02d}.SH",
                path=tmp_path / "daily" / f"6000{i:02d}_SH.parquet",
                start_date="2026-07-01",
                end_date="2026-07-10",
                source="test",
                row_count=i + 1,
            )
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, f"并发更新 manifest 抛异常: {errors[:5]}"

    final = CacheManifest(tmp_path)
    assert len(final.entries) == n_threads, (
        f"并发更新丢失条目: 期望 {n_threads}, 实际 {len(final.entries)}"
    )


def test_cache_hit_does_not_rewrite_manifest(tmp_path, monkeypatch):
    """纯缓存命中是读路径, 不应重写 cache_manifest.json。"""
    cache = LocalCache(cache_dir=tmp_path)
    daily_dir = tmp_path / "daily"
    daily_dir.mkdir()
    parquet_path = daily_dir / "000001_SZ.parquet"
    pd.DataFrame(
        [
            {
                "date": "2026-07-10",
                "code": "000001.SZ",
                "close": 10.5,
                "amount": 1200,
                "data_source": "fixture",
            }
        ]
    ).to_parquet(parquet_path, index=False)

    # 先建好 manifest (模拟 vendor_fetch 之后已写入的状态)
    CacheManifest(tmp_path).update_daily(
        ticker="000001.SZ",
        path=parquet_path,
        start_date="2026-07-10",
        end_date="2026-07-10",
        source="fixture",
        row_count=1,
        status="vendor_fetch",
    )

    manifest_writes: list[tuple] = []
    monkeypatch.setattr(
        cache,
        "_update_daily_manifest",
        lambda *args, **kwargs: manifest_writes.append((args, kwargs)),
    )

    rows = cache.ensure_daily_data(
        "000001.SZ", start_date="2026-07-10", end_date="2026-07-10"
    )

    assert rows and rows[0]["_cache_status"] == "cache_hit"
    assert manifest_writes == [], "缓存命中不应触发 manifest 写入"
