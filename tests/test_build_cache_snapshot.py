"""Tests for build_cache daily snapshot vendor priority.

Regression (2026-08-08): build 主路径 _cache_daily_snapshot 直连
_cache_via_baostock（单 socket 串行 500 只 = 16-50 分钟）。东财 kline
HTTP 是主源（并发 ~0.3s/只），baostock 降级。东财部分成功时剩余
ticker 必须继续降级 baostock，防止当日覆盖留缺口。
"""

from __future__ import annotations

import datetime as dt

import pyarrow as pa
import pyarrow.parquet as pq


def _write_daily_parquet(daily_dir, tickers: list[str]) -> None:
    """写入覆盖 trade_date 的 parquet, 模拟已缓存 ticker."""
    daily_dir.mkdir(parents=True, exist_ok=True)
    for ticker in tickers:
        pq.write_table(
            pa.table(
                {
                    "ticker": [ticker],
                    "trade_date": [dt.date(2026, 8, 7)],
                    "open": [1.0],
                    "high": [1.1],
                    "low": [0.9],
                    "close": [1.05],
                    "volume": [1000],
                    "amount": [10000.0],
                }
            ),
            daily_dir / f"{ticker.replace('.', '_')}.parquet",
        )


def test_snapshot_eastmoney_full_success_no_fallback(tmp_path, monkeypatch):
    """东财全部成功（所有 ticker 已覆盖）→ 不碰 baostock."""
    from advanced_trading_agent.data_agent import build_cache as bc

    tickers = ["600000.SH", "600001.SH", "000001.SZ"]
    board_index = {
        "板块A": [{"code": t} for t in tickers],
    }
    _write_daily_parquet(tmp_path / "daily", tickers)
    calls: list[str] = []

    monkeypatch.setattr(
        bc,
        "_cache_via_eastmoney",
        lambda *a, **k: calls.append("eastmoney") or len(tickers),
    )
    monkeypatch.setattr(
        bc, "_cache_via_baostock", lambda *a, **k: calls.append("baostock") or 0
    )
    monkeypatch.setattr(
        bc, "_cache_via_mootdx", lambda *a, **k: calls.append("mootdx") or 0
    )

    cached = bc._cache_daily_snapshot(tmp_path, board_index, "2026-08-07")
    assert cached == len(tickers)
    assert calls == ["eastmoney"], f"expected no fallback, got {calls}"


def test_snapshot_partial_eastmoney_falls_back_for_missing(tmp_path, monkeypatch):
    """东财部分成功 → 剩余未覆盖 ticker 必须降级 baostock."""
    from advanced_trading_agent.data_agent import build_cache as bc

    all_tickers = ["600000.SH", "600001.SH", "600002.SH"]
    board_index = {"板块A": [{"code": t} for t in all_tickers]}
    # eastmoney 只成功 600000（写盘）；600001/600002 留缺口
    _write_daily_parquet(tmp_path / "daily", ["600000.SH"])
    calls: list[str] = []

    monkeypatch.setattr(
        bc, "_cache_via_eastmoney", lambda *a, **k: calls.append("eastmoney") or 1
    )
    monkeypatch.setattr(
        bc, "_cache_via_baostock", lambda *a, **k: calls.append("baostock") or 2
    )
    monkeypatch.setattr(
        bc, "_cache_via_mootdx", lambda *a, **k: calls.append("mootdx") or 0
    )

    cached = bc._cache_daily_snapshot(tmp_path, board_index, "2026-08-07")
    assert cached == 3
    assert calls == ["eastmoney", "baostock"], f"expected partial fallback, got {calls}"


def test_snapshot_eastmoney_empty_falls_back_to_baostock(tmp_path, monkeypatch):
    """东财全失败 → 全部降级 baostock（不静默返回 0）."""
    from advanced_trading_agent.data_agent import build_cache as bc

    tickers = ["600000.SH"]
    board_index = {"板块A": [{"code": t} for t in tickers]}
    calls: list[str] = []

    monkeypatch.setattr(
        bc, "_cache_via_eastmoney", lambda *a, **k: calls.append("eastmoney") or 0
    )
    monkeypatch.setattr(
        bc, "_cache_via_baostock", lambda *a, **k: calls.append("baostock") or 1
    )
    monkeypatch.setattr(
        bc, "_cache_via_mootdx", lambda *a, **k: calls.append("mootdx") or 0
    )

    cached = bc._cache_daily_snapshot(tmp_path, board_index, "2026-08-07")
    assert cached == 1
    assert calls == ["eastmoney", "baostock"], f"expected fallback, got {calls}"


def test_cache_via_eastmoney_writes_parquet(tmp_path, monkeypatch):
    """_cache_via_eastmoney 通过 get_daily_eastmoney 抓取并写透本地缓存."""
    from advanced_trading_agent.data_agent import build_cache as bc

    daily_dir = tmp_path / "daily"
    daily_dir.mkdir(parents=True)

    fetched: list[str] = []

    def fake_get_daily_eastmoney(code, start_date=None, end_date=None, **kw):
        fetched.append(code)
        return [
            {
                "trade_date": "2026-08-07",
                "open": 1.0,
                "close": 1.1,
                "high": 1.2,
                "low": 0.9,
                "volume": 1000.0,
                "amount": 10000.0,
                "code": code,
                "data_source": "eastmoney",
            }
        ]

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.collector.get_daily_eastmoney",
        fake_get_daily_eastmoney,
    )

    cached = bc._cache_via_eastmoney(
        ["600000.SH", "000001.SZ"], daily_dir, "2026-08-07"
    )
    assert cached == 2
    assert fetched == ["600000.SH", "000001.SZ"]


def test_sector_ranking_empty_keeps_existing_cache(tmp_path, monkeypatch):
    """2026-08-14 (build 日志 "Sector ranking: 0 sectors ranked"): efinance
    拉空/限流时, 空结果不得覆盖写掉好的 sector_ranking.json — 保留旧缓存
    (与 _cache_board_index 同款自我保护)。"""
    import json
    import sys

    import pandas as pd

    from advanced_trading_agent.data_agent import build_cache as bc

    old_json = [
        {"sector_name": "证券", "change_pct": 1.2, "rank": 1},
        {"sector_name": "半导体", "change_pct": 0.8, "rank": 2},
    ]
    # 预写旧缓存 (有内容)
    path = tmp_path / "sector_ranking_2026-08-10.json"
    path.write_text(json.dumps(old_json, ensure_ascii=False), encoding="utf-8")

    # fake efinance: 返回空 DataFrame (vendor 拉空场景)
    fake_ef = type("ef", (), {})()
    fake_ef.stock = type("stock", (), {"get_belong_board": lambda code: pd.DataFrame()})()
    monkeypatch.setitem(sys.modules, "efinance", fake_ef)
    # 空结果 attempt=0 会 jitter sleep, mock 掉加速
    monkeypatch.setattr(bc, "_vendor_jitter", lambda *a, **k: None)

    result = bc._cache_sector_ranking(
        tmp_path, {"证券": [{"code": "600000.SH"}]}, "2026-08-10"
    )
    # 返回旧缓存内容, 文件未被空数组覆盖
    assert result == old_json
    assert json.loads(path.read_text(encoding="utf-8")) == old_json


def test_sector_ranking_empty_without_cache_returns_empty(tmp_path, monkeypatch):
    """无旧缓存 + 拉空 → 返回空列表 (不写文件, 不抛错)."""
    import sys

    import pandas as pd

    from advanced_trading_agent.data_agent import build_cache as bc

    fake_ef = type("ef", (), {})()
    fake_ef.stock = type("stock", (), {"get_belong_board": lambda code: pd.DataFrame()})()
    monkeypatch.setitem(sys.modules, "efinance", fake_ef)
    monkeypatch.setattr(bc, "_vendor_jitter", lambda *a, **k: None)

    result = bc._cache_sector_ranking(
        tmp_path, {"证券": [{"code": "600000.SH"}]}, "2026-08-10"
    )
    assert result == []
