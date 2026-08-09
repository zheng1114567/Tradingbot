"""outcome_resolver deterministic 结算 — Sprint 0 / ADR-0035 T7."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from advanced_trading_agent.agents.outcome_resolver import (
    DEFAULT_BENCHMARK,
    DEFAULT_HORIZONS,
    OutcomeRow,
    ResolverSummary,
    _next_trade_dates,
    _resolve_one_pending,
    _max_drawdown,
    resolve_pending_outcomes,
)
from advanced_trading_agent.agents.memory_agent import MemoryStore


class FakeDailyStore:
    """最小 DailyStore stub: 接受 ticker + date 范围 → 返回 close 列表。"""

    def __init__(self, data: dict[str, dict[str, float]]):
        # data[ticker][iso_date] = close
        self.data = data

    def read_range(self, ticker, start, end):
        import pandas as pd
        series = self.data.get(ticker, {})
        dates = [d for d in series if start <= d <= end]
        if not dates:
            return pd.DataFrame()
        return pd.DataFrame({"close": [series[d] for d in dates]}, index=dates)


def test_next_trade_dates_skips_weekends():
    from datetime import date as _date
    # 周五 → 后 5 个交易日
    out = _next_trade_dates(_date(2026, 8, 7), 5)  # 2026-08-07 是周五
    assert all(d.weekday() < 5 for d in out)
    assert len(out) == 5


def test_max_drawdown_simple():
    assert _max_drawdown([100, 90, 95, 80]) == pytest.approx((80 - 100) / 100)
    assert _max_drawdown([100]) is None


def test_resolve_one_pending_success():
    store = FakeDailyStore({
        "000001.SZ": {
            "2026-08-10": 10.0,
            "2026-08-11": 10.5,
            "2026-08-12": 11.0,
            "2026-08-13": 10.8,
            "2026-08-14": 11.2,
        },
        DEFAULT_BENCHMARK: {
            "2026-08-10": 4000.0,
            "2026-08-11": 4010.0,
            "2026-08-12": 4005.0,
            "2026-08-13": 4020.0,
            "2026-08-14": 4030.0,
        },
    })
    entry = {
        "kind": "decision",
        "date": "2026-08-10",
        "ticker": "000001.SZ",
        "decision": "RECOMMEND",
        "pending": True,
        "decision_data": {"code": "000001.SZ", "trade_date": "2026-08-10"},
    }
    out = _resolve_one_pending(entry, daily_store=store)
    assert out["pending"] is False
    assert "horizons" in out["outcome"]
    horizons = out["outcome"]["horizons"]
    assert len(horizons) == len(DEFAULT_HORIZONS)
    h1 = next(h for h in horizons if h["horizon"] == 1)
    # 1 日后: 2026-08-11; close 10.5; raw = (10.5-10)/10 = 0.05
    assert h1["target_trade_date"] == "2026-08-11"
    assert h1["raw_return"] == pytest.approx(0.05, rel=1e-4)
    # benchmark 1d: (4010-4000)/4000 ≈ 0.0025
    assert h1["benchmark_return"] == pytest.approx(0.0025, rel=1e-4)
    # excess ≈ 0.0475
    assert h1["excess_return"] == pytest.approx(0.0475, rel=1e-4)
    # MDD 在 1 日窗口下为 0.0 或 None（窗口 1 天）
    assert h1["max_drawdown"] in (None, 0.0)


def test_resolve_one_pending_no_base_price_marks_unresolved():
    store = FakeDailyStore({})  # 无数据
    entry = {"kind": "decision", "date": "2026-08-10", "ticker": "999999.SZ",
              "pending": True, "decision_data": {}}
    out = _resolve_one_pending(entry, daily_store=store)
    assert out["pending"] is False
    assert out["outcome"].get("unresolved_reason") == "no_base_price"


def test_resolve_one_pending_missing_trade_date():
    store = FakeDailyStore({"000001.SZ": {"2026-08-10": 10.0}})
    entry = {"kind": "decision", "ticker": "000001.SZ", "pending": True, "decision_data": {}}
    out = _resolve_one_pending(entry, daily_store=store)
    assert out["outcome"].get("unresolved_reason") == "missing_trade_date_or_code"


def test_resolve_pending_outcomes_writes_back(tmp_path: Path):
    """集成测试：memory_store → resolve_pending_outcomes → 写回 JSONL."""
    mem_path = tmp_path / "memory.jsonl"
    store = MemoryStore(path=str(mem_path))
    # 写入一条 pending decision (绕过 SystemDecision 必填字段)
    pending_entry = {
        "kind": "decision",
        "date": "2026-08-10",
        "ticker": "000001.SZ",
        "decision": "RECOMMEND",
        "pending": True,
        "decision_data": {"code": "000001.SZ", "trade_date": "2026-08-10"},
        "outcome": {},
        "reflection": {},
        "updated_at": datetime.now().isoformat(),
    }
    from advanced_trading_agent.core.atomic_write import append_jsonl
    append_jsonl(mem_path, [pending_entry])

    # 准备 fake daily_store, 含基准
    fake = FakeDailyStore({
        "000001.SZ": {"2026-08-10": 10.0, "2026-08-11": 11.0},
        DEFAULT_BENCHMARK: {"2026-08-10": 4000.0, "2026-08-11": 4020.0},
    })

    summary = resolve_pending_outcomes(store, daily_store=fake)
    assert summary.resolved == 1
    assert summary.errors == []

    # 文件应被重写; pending 应清除
    lines = mem_path.read_text(encoding="utf-8").splitlines()
    updated = [json.loads(l) for l in lines]
    decision = [e for e in updated if e.get("kind") == "decision"][0]
    assert decision["pending"] is False
    assert "horizons" in decision["outcome"]
    h1 = next(h for h in decision["outcome"]["horizons"] if h["horizon"] == 1)
    assert h1["raw_return"] == pytest.approx(0.10, rel=1e-4)


def test_resolve_pending_outcomes_no_path():
    """memory_path 未配置 → 返回 error, 不抛."""
    # Monkey-patch MemoryStore.__init__ to skip path resolution
    class _NoPathStore:
        _path = None
        def load_entries(self): return []
    summary = resolve_pending_outcomes(_NoPathStore())
    assert "memory_path_not_configured" in summary.errors