"""DailyStore 单元测试 — SQLite 日线存储, 无网络。"""

from __future__ import annotations

import threading

import pandas as pd
import pytest

from advanced_trading_agent.data_agent.daily_store import DailyStore, normalize_record


@pytest.fixture
def store(tmp_path):
    s = DailyStore(cache_dir=tmp_path)
    yield s
    s.close()


def _bar(td, close=10.0, **kw):
    return {"ticker": "600519.SH", "trade_date": td, "close": close, **kw}


# ── normalize_record ─────────────────────────────────────────────
def test_normalize_baostock_shape():
    rec = normalize_record(
        {
            "date": "2026-08-05",
            "code": "600519.SH",
            "pctChg": "2.5",
            "turn": "1.2",
            "preclose": "9.75",
            "close": "10.0",
        },
        "600519.SH",
    )
    assert rec["trade_date"] == "2026-08-05"
    assert rec["pct_chg"] == 2.5
    assert rec["turnover_rate"] == 1.2
    assert rec["pre_close"] == 9.75
    assert rec["close"] == 10.0


def test_normalize_no_date_is_none():
    assert normalize_record({"close": 1.0}, "600519.SH") is None


def test_normalize_timestamp_date():
    rec = normalize_record(
        {"date": pd.Timestamp("2026-08-05"), "close": 1.0}, "600519.SH"
    )
    assert rec["trade_date"] == "2026-08-05"


# ── upsert / query 往返 ──────────────────────────────────────────
def test_upsert_and_read_roundtrip(store):
    store.upsert("600519.SH", [_bar("2026-08-04"), _bar("2026-08-05")])
    df = store.read_range("600519.SH")
    assert len(df) == 2
    assert df["trade_date"].dt.date.tolist() == [
        pd.Timestamp("2026-08-04").date(),
        pd.Timestamp("2026-08-05").date(),
    ]
    assert store.count("600519.SH") == 2
    assert store.tickers() == ["600519.SH"]
    assert store.has("600519.SH", "2026-08-05")
    assert not store.has("600519.SH", "2026-08-06")


def test_upsert_same_date_replaces(store):
    store.upsert("600519.SH", [_bar("2026-08-05", close=10.0)])
    store.upsert("600519.SH", [_bar("2026-08-05", close=11.0)])
    df = store.read_range("600519.SH")
    assert len(df) == 1
    assert df["close"].iloc[0] == 11.0


def test_read_range_filters(store):
    store.upsert(
        "600519.SH", [_bar("2026-08-03"), _bar("2026-08-04"), _bar("2026-08-05")]
    )
    df = store.read_range("600519.SH", "2026-08-04", "2026-08-05")
    assert len(df) == 2
    assert df["trade_date"].dt.date.tolist() == [
        pd.Timestamp("2026-08-04").date(),
        pd.Timestamp("2026-08-05").date(),
    ]


def test_read_universe_cross_ticker(store):
    store.upsert("600519.SH", [_bar("2026-08-05")])
    store.upsert("000001.SZ", [_bar("2026-08-05")])
    df = store.read_universe("2026-08-05", "2026-08-05")
    assert len(df) == 2
    assert set(df["ticker"]) == {"600519.SH", "000001.SZ"}


# ── replace_all / merge ──────────────────────────────────────────
def test_replace_all_clears_and_writes(store):
    store.upsert("600519.SH", [_bar("2026-08-04"), _bar("2026-08-05")])
    store.replace_all("600519.SH", [_bar("2026-08-05", close=99.0)])
    df = store.read_range("600519.SH")
    assert len(df) == 1
    assert df["close"].iloc[0] == 99.0


def test_merge_and_upsert_keeps_non_overlap(store):
    store.upsert("600519.SH", [_bar("2026-08-04", close=10.0)])
    store.merge_and_upsert("600519.SH", [_bar("2026-08-05", close=10.5)])
    df = store.read_range("600519.SH")
    assert len(df) == 2  # 8-04 保留, 8-05 新增
    assert set(df["trade_date"].dt.date.tolist()) == {
        pd.Timestamp("2026-08-04").date(),
        pd.Timestamp("2026-08-05").date(),
    }


def test_concurrent_merge_no_row_loss(store):
    """4 线程并发 merge_and_upsert 重叠区间, 不丢行 (last-writer-wins 防护)。"""
    base = pd.Timestamp("2026-07-01").date()
    errors: list[Exception] = []

    def worker(offset):
        try:
            rows = []
            for i in range(30):
                td = base.toordinal() + offset * 30 + i
                rows.append(
                    _bar(
                        pd.Timestamp.fromordinal(td).date().isoformat(), close=float(i)
                    )
                )
            store.merge_and_upsert("600519.SH", rows)
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(o,)) for o in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    df = store.read_range("600519.SH")
    # 4 段 × 30 天, 可能重叠若干天 → 唯一日期数应等于 4*30 (每 worker 起始错开)
    assert df["trade_date"].nunique() == 120
    assert store.count("600519.SH") == 120


# ── 惰性迁移 ────────────────────────────────────────────────────
def test_ensure_migrated_from_parquet(store, tmp_path):
    parquet_dir = tmp_path / "daily"
    parquet_dir.mkdir()
    df = pd.DataFrame(
        [
            {
                "date": "2026-08-04",
                "code": "600519.SH",
                "close": 10.0,
                "pctChg": "1.0",
                "open": 9.9,
                "high": 10.1,
                "low": 9.8,
            },
            {
                "date": "2026-08-05",
                "code": "600519.SH",
                "close": 10.5,
                "pctChg": "5.0",
                "open": 10.2,
                "high": 10.6,
                "low": 10.0,
            },
        ]
    )
    df.to_parquet(parquet_dir / "600519_SH.parquet", index=False)

    assert store.ensure_migrated("600519.SH") is True
    assert store.count("600519.SH") == 2
    # 已迁移后再调 → 不重复
    assert store.ensure_migrated("600519.SH") is False


def test_ensure_migrated_noop_when_no_parquet(store):
    assert store.ensure_migrated("999999.SH") is False


def test_ensure_all_migrated_backfills_universe(store, tmp_path):
    parquet_dir = tmp_path / "daily"
    parquet_dir.mkdir()
    for ticker in ("600519.SH", "000001.SZ"):
        df = pd.DataFrame([{"date": "2026-08-05", "code": ticker, "close": 10.0}])
        df.to_parquet(parquet_dir / f"{ticker.replace('.', '_')}.parquet", index=False)

    assert store.ensure_all_migrated() == 2
    assert set(store.tickers()) == {"600519.SH", "000001.SZ"}
    # 再次调用 → 已全命中, 不重复迁移
    assert store.ensure_all_migrated() == 0
