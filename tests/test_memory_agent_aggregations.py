"""Tests for MemoryStore v3.x changes: decision / decision_event aggregation in
list_conversations, and the new clear_all() method.

These cover the user-facing memory list (web drawer + 复盘 tab) and the
「清空记忆」button behind /api/v1/memory/clear.
"""

from __future__ import annotations

import pytest

from advanced_trading_agent.agents.memory_agent import (
    MemoryStore,
    SystemDecision,
    DecisionType,
)


@pytest.fixture
def store(tmp_path):
    """A fresh MemoryStore backed by a per-test JSONL file."""
    return MemoryStore(path=str(tmp_path / "memory.jsonl"))


def _make_neutral_decision(sources: list[str] | None = None):
    """Construct a minimal NEUTRAL SystemDecision for store_decision()."""
    return SystemDecision(
        decision=DecisionType.NEUTRAL,
        reasoning="test",
        reasons=["test reason"],
        objections=[],
        position=None,
        alpha_source=[],
        neutral_sources=list(sources or []),
        data_dimensions_degraded=[],
    )


def test_list_includes_decision_kind(store):
    """v3.x: list_conversations() 应聚合 decision 类 entry, 不再只挑 conversation."""
    # 用 store_decision 写 1 条 NEUTRAL (decision_event) + 1 条 RECOMMEND (decision)
    store.store_decision(
        "000001.SZ", "2026-07-31", _make_neutral_decision(["data_missing"])
    )
    sd = SystemDecision(
        decision=DecisionType.RECOMMEND,
        reasoning="test",
        reasons=["test reason"],
        objections=[],
        position=0.1,
        alpha_source=["factor_a"],
    )
    store.store_decision("600519.SH", "2026-07-31", sd)

    summaries = store.list_conversations()
    # 至少应该看到 2 个 group (一个 NEUTRAL event, 一个 RECOMMEND decision)
    assert len(summaries) >= 2
    ids = [s["id"] for s in summaries]
    # decision 类 id 形如 "decision::2026-07-31::000001.SZ"
    assert any("decision::2026-07-31::000001.SZ" == i for i in ids)
    assert any("decision::2026-07-31::600519.SH" == i for i in ids)
    # kinds 字段包含 decision / decision_event
    by_id = {s["id"]: s for s in summaries}
    assert "decision_event" in by_id["decision::2026-07-31::000001.SZ"]["kinds"]
    assert "decision" in by_id["decision::2026-07-31::600519.SH"]["kinds"]


def test_list_mixes_conversation_and_decision(store):
    """v3.x: conversation + decision 在同一个 list 里共存, 排序按 last_active。"""
    # 1 个 conversation (走 _write_index_entries test helper, pin created_at)
    store._write_index_entries(
        [
            {
                "kind": "conversation",
                "conversation_id": "conv-A",
                "question": "Q1",
                "answer": "A1",
                "trade_date": "2026-07-31",
                "created_at": "2026-07-31T01:00:00",
            }
        ]
    )
    # 1 个 NEUTRAL decision (decision_event kind)
    store.store_decision("000001.SZ", "2026-07-31", _make_neutral_decision(["x"]))

    summaries = store.list_conversations()
    assert len(summaries) == 2
    # 排序: created_at 2026-07-31T01:00:00 (conv) vs now (decision); 哪个靠前取决于时间精度
    # 但应该有 conv-A 和 decision::* 都在
    ids = {s["id"] for s in summaries}
    assert "conv-A" in ids
    assert any("decision::" in i for i in ids)


def test_clear_all_no_filter(store):
    """clear_all(None) 清空所有 rows。"""
    store._write_index_entries(
        [
            {
                "kind": "conversation",
                "conversation_id": "c1",
                "question": "Q",
                "answer": "A",
                "trade_date": "2026-07-31",
                "created_at": "2026-07-31T01:00:00",
            }
        ]
    )
    store.store_decision("000001.SZ", "2026-07-31", _make_neutral_decision(["x"]))
    assert len(store.load()) == 2

    summary = store.clear_all()
    assert summary["removed"] == 2
    assert summary["kept"] == 0
    assert store.load() == []
    assert store.list_conversations() == []


def test_clear_all_filter_decision_only(store):
    """clear_all(["decision"]) 只清 decision, 保留 conversation。"""
    store._write_index_entries(
        [
            {
                "kind": "conversation",
                "conversation_id": "c1",
                "question": "Q",
                "answer": "A",
                "trade_date": "2026-07-31",
                "created_at": "2026-07-31T01:00:00",
            }
        ]
    )
    store.store_decision("000001.SZ", "2026-07-31", _make_neutral_decision(["x"]))
    store.store_decision("600519.SH", "2026-07-31", _make_neutral_decision(["y"]))
    assert len(store.load()) == 3

    summary = store.clear_all(["decision", "decision_event"])
    assert summary["removed"] == 2
    assert summary["kept"] == 1
    # conversation 还在
    assert [c["id"] for c in store.list_conversations()] == ["c1"]


def test_clear_all_no_rows_no_op(store):
    """空 store clear_all 不会写入文件 (no crash)。"""
    summary = store.clear_all()
    assert summary["removed"] == 0
    assert summary["kept"] == 0
    assert store.load() == []
