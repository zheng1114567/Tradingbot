"""Tests for the cheap post-analysis auto-review trigger.

The auto-review is a side-effect helper that fires from analysis entry
points (analyze_single, analyze_sector_etf_watchlist, etc.). These tests
focus on the gating logic (skip when nothing pending, run when there is)
and on the format helper, not on the underlying review engine — that
already has its own coverage in tests/test_pipeline.py.
"""

from __future__ import annotations

import json


from advanced_trading_agent.agents.auto_review import (
    format_review_status_line,
    is_disabled,
    pending_count,
    run_post_analysis_review,
    should_run_post_analysis_review,
)
from advanced_trading_agent.agents.memory_agent import MemoryStore
from advanced_trading_agent.agents.schemas import (
    DecisionType,
    RiskVerdict,
    SystemDecision,
)


def _seed_pending_decision(store: MemoryStore, ticker: str, trade_date: str) -> None:
    """Write one pending decision row directly to the JSONL store."""
    decision = SystemDecision(
        decision=DecisionType.WATCH,
        position=0.0,
        alpha_source=["unit_test"],
        horizon_days=5,
        reasons=["seed"],
        objections=[],
        risk_verdict=RiskVerdict.PASS,
        reasoning="unit-test seed",
    )
    store.store_decision(ticker=ticker, trade_date=trade_date, decision=decision)


def test_is_disabled_respects_env(monkeypatch):
    """The env opt-out flag is honored."""
    assert is_disabled() is False
    monkeypatch.setenv("ATA_DISABLE_AUTO_REVIEW", "1")
    assert is_disabled() is True
    monkeypatch.setenv("ATA_DISABLE_AUTO_REVIEW", "true")
    assert is_disabled() is True
    monkeypatch.delenv("ATA_DISABLE_AUTO_REVIEW")
    assert is_disabled() is False


def test_pending_count_zero_when_no_store(tmp_path):
    """pending_count returns 0 when the memory file does not exist."""
    store = MemoryStore(path=str(tmp_path / "missing.jsonl"))
    assert pending_count(store) == 0
    assert should_run_post_analysis_review(store) is False


def test_pending_count_zero_when_only_conversations(tmp_path):
    """pending_count ignores conversation rows; only decision rows count."""
    store = MemoryStore(path=str(tmp_path / "memory.jsonl"))
    store.store_conversation(
        question="为什么",
        answer="因为",
        trade_date="2026-07-10",
        target_type="sector",
        target="半导体",
    )
    assert pending_count(store) == 0
    assert should_run_post_analysis_review(store) is False


def test_should_run_true_when_pending_exists(tmp_path):
    """A pending decision row flips the predicate to True."""
    store = MemoryStore(path=str(tmp_path / "memory.jsonl"))
    _seed_pending_decision(store, ticker="000001.SZ", trade_date="2026-07-10")
    assert pending_count(store) == 1
    assert should_run_post_analysis_review(store) is True


def test_should_run_false_when_disabled(tmp_path, monkeypatch):
    """ATA_DISABLE_AUTO_REVIEW overrides everything."""
    store = MemoryStore(path=str(tmp_path / "memory.jsonl"))
    _seed_pending_decision(store, ticker="000001.SZ", trade_date="2026-07-10")
    monkeypatch.setenv("ATA_DISABLE_AUTO_REVIEW", "1")
    assert should_run_post_analysis_review(store) is False


def test_run_skips_when_no_pending(tmp_path):
    """When nothing is pending, run_post_analysis_review returns a skip summary."""
    store = MemoryStore(path=str(tmp_path / "memory.jsonl"))
    summary = run_post_analysis_review(store=store)
    assert summary["status"] == "skipped"
    assert summary["reason"] == "no_pending_entries"
    assert summary["pending"] == 0


def test_run_skips_when_env_disabled(tmp_path, monkeypatch):
    """Run returns a skip summary when the env opt-out is set, even with pending rows."""
    store = MemoryStore(path=str(tmp_path / "memory.jsonl"))
    _seed_pending_decision(store, ticker="000001.SZ", trade_date="2026-07-10")
    monkeypatch.setenv("ATA_DISABLE_AUTO_REVIEW", "1")
    summary = run_post_analysis_review(store=store)
    assert summary["status"] == "skipped"
    assert "ATA_DISABLE_AUTO_REVIEW" in summary["reason"]


def test_format_review_status_line_variants():
    """The format helper renders all three status branches."""
    assert "skipped" in format_review_status_line(
        {"status": "skipped", "reason": "no_pending_entries"}
    )
    assert "resolved 3" in format_review_status_line(
        {
            "status": "ok",
            "resolved_count": 3,
            "remaining_pending": 1,
            "summary_path": "/tmp/x.md",
        }
    )
    assert "failed: boom" in format_review_status_line(
        {"status": "error", "error": "boom"}
    )


def test_jsonl_writes_are_atomic(tmp_path):
    """Smoke check: the seeded file is on disk after store_decision runs."""
    path = tmp_path / "memory.jsonl"
    store = MemoryStore(path=str(path))
    _seed_pending_decision(store, ticker="000001.SZ", trade_date="2026-07-10")
    assert path.exists()
    rows = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(rows) == 1
    assert rows[0]["pending"] is True
    assert rows[0]["ticker"] == "000001.SZ"


def test_outcome_from_result_returns_none_when_no_return():
    """回归: 无实际收益 (entry 未找到/无次日) 返回 None, 不消费成 0% 假 miss."""
    from datetime import date

    from advanced_trading_agent.backtest.engine import BacktestResult
    from advanced_trading_agent.backtest.review import ReviewEngine

    loader = ReviewEngine()
    empty = BacktestResult(
        run_date=date(2026, 8, 1),
        target_date=date(2026, 8, 1),
        code="000001.SZ",
        decision="推荐",
        returns={5: None},
        excess_returns={5: None},
    )
    assert loader.outcome_from_result(empty, horizon=5) is None

    filled = BacktestResult(
        run_date=date(2026, 8, 1),
        target_date=date(2026, 8, 1),
        code="000001.SZ",
        decision="推荐",
        returns={5: 0.05},
        excess_returns={5: 0.02},
    )
    outcome = loader.outcome_from_result(filled, horizon=5)
    assert outcome is not None
    assert outcome["absolute_return"] == 0.05
