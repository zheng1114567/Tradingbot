"""Tests for build_cache board_index / sector_ranking concurrency.

Regression (2026-08-08): _cache_board_index (89 只) 和 _cache_sector_ranking
(60 只) 串行调 ef.stock.get_belong_board + _vendor_jitter (0.8-2s/只),
单次 build 卡 3-4 分钟。efinance 的 session 是 requests.Session (线程安全,
带连接池), 改为 ThreadPoolExecutor 并发后目标 <1 分钟。
"""

from __future__ import annotations

import threading

import pandas as pd


def test_cache_board_index_concurrent(monkeypatch, tmp_path):
    """_cache_board_index 并发调 get_belong_board, 结果完整."""
    from advanced_trading_agent.data_agent import build_cache as bc

    # 模拟 60 只 probe, 每只返回 1-2 个板块
    codes = [f"600{i:03d}" for i in range(60)]
    monkeypatch.setattr(bc, "_BOARD_PROBE_CODES", codes)

    call_lock = threading.Lock()
    calls: list[str] = []
    max_concurrent = 0
    active = 0

    def fake_get_belong_board(code):
        nonlocal active, max_concurrent
        with call_lock:
            calls.append(code)
            active += 1
            max_concurrent = max(max_concurrent, active)
        try:
            return pd.DataFrame(
                [
                    {"股票名称": f"name_{code}", "板块名称": f"板块_{code}"},
                    {"股票名称": f"name_{code}", "板块名称": "公共板块"},
                ]
            )
        finally:
            with call_lock:
                active -= 1

    monkeypatch.setattr(
        "efinance.stock.get_belong_board", fake_get_belong_board
    )
    monkeypatch.setattr(bc, "_vendor_jitter", lambda *a, **k: None)

    result = bc._cache_board_index(tmp_path)

    # 60 只全查了, 结果有 60+1 个板块
    assert len(calls) == 60
    assert len(result) >= 61
    assert max_concurrent > 1, f"expected concurrency, max_active={max_concurrent}"


def test_cache_sector_ranking_concurrent(monkeypatch, tmp_path):
    """_cache_sector_ranking 并发调 get_belong_board, ranking 正常."""
    from advanced_trading_agent.data_agent import build_cache as bc

    board_index = {
        f"板块{i}": [{"code": f"600{i:03d}"}] for i in range(20)
    }
    call_lock = threading.Lock()
    active = 0
    max_concurrent = 0

    def fake_get_belong_board(code):
        nonlocal active, max_concurrent
        with call_lock:
            active += 1
            max_concurrent = max(max_concurrent, active)
        try:
            return pd.DataFrame(
                [
                    {"股票名称": f"name_{code}", "板块名称": "板块A", "板块涨幅": 1.5},
                    {"股票名称": f"name_{code}", "板块名称": "板块B", "板块涨幅": 2.0},
                ]
            )
        finally:
            with call_lock:
                active -= 1

    monkeypatch.setattr(
        "efinance.stock.get_belong_board", fake_get_belong_board
    )
    monkeypatch.setattr(bc, "_vendor_jitter", lambda *a, **k: None)

    rankings = bc._cache_sector_ranking(tmp_path, board_index, "2026-08-07")

    assert len(rankings) >= 2
    assert max_concurrent > 1, f"expected concurrency, max_active={max_concurrent}"
    # 输出文件已写
    assert (tmp_path / "sector_ranking_2026-08-07.json").exists()
