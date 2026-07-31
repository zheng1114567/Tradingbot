"""S5 memory isolation tests for NEUTRAL decisions."""

from __future__ import annotations

from advanced_trading_agent.agents.auto_review import pending_count
from advanced_trading_agent.agents.memory_agent import MemoryStore
from advanced_trading_agent.agents.schemas import (
    DecisionType,
    RiskVerdict,
    SystemDecision,
)


def _neutral_decision() -> SystemDecision:
    return SystemDecision(
        decision=DecisionType.NEUTRAL,
        position=None,
        alpha_source=[],
        horizon_days=5,
        reasons=["数据不足"],
        objections=[],
        risk_verdict=RiskVerdict.PASS,
        reasoning="industry_quality 数据不足",
        neutral_sources=["industry_quality"],
        data_dimensions_degraded=["申万 mapping 缺失"],
    )


def test_neutral_decision_writes_event_not_pending_decision(tmp_path) -> None:
    store = MemoryStore(path=str(tmp_path / "memory.jsonl"))

    store.store_decision("512880", "2026-08-01", _neutral_decision())

    rows = store.load()
    assert len(rows) == 1
    assert rows[0]["kind"] == "decision_event"
    assert rows[0]["event_type"] == "neutral_decision"
    assert rows[0]["neutral_sources"] == ["industry_quality"]
    assert store.load_entries() == []


def test_neutral_decision_does_not_trigger_auto_review(tmp_path) -> None:
    store = MemoryStore(path=str(tmp_path / "memory.jsonl"))

    store.store_decision("512880", "2026-08-01", _neutral_decision())

    assert pending_count(store) == 0


def test_neutral_decision_event_is_deduplicated(tmp_path) -> None:
    store = MemoryStore(path=str(tmp_path / "memory.jsonl"))

    store.store_decision("512880", "2026-08-01", _neutral_decision())
    store.store_decision("512880", "2026-08-01", _neutral_decision())

    assert len(store.load()) == 1
