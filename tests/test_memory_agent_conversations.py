"""Tests for MemoryStore's conversation list / detail / delete surface.

These cover the read-only API consumed by the history drawer in the web
console. All tests use a private tmp_path-backed JSONL so they don't
interfere with the project-wide `conftest.py` autouse fixtures.
"""

from __future__ import annotations

import pytest

from advanced_trading_agent.agents.memory_agent import MAX_CONVERSATIONS, MemoryStore


@pytest.fixture
def store(tmp_path):
    """A fresh MemoryStore backed by a per-test JSONL file."""
    return MemoryStore(path=str(tmp_path / "memory.jsonl"))


def _seed_conv(
    store: MemoryStore,
    conv_id: str,
    questions: list[str],
    *,
    trade_date: str = "2026-07-15",
) -> None:
    """Append a handful of Q&A rows under the same conversation_id."""
    for q in questions:
        store.store_conversation(
            question=q,
            answer=f"answer for {q}",
            trade_date=trade_date,
            target_type="ticker",
            target="X",
            conversation_id=conv_id,
        )


def test_list_groups_by_conversation_id(store):
    """3 conversations × 2 entries each → 3 groups, each with count=2."""
    _seed_conv(store, "conv-A", ["A1", "A2"])
    _seed_conv(store, "conv-B", ["B1", "B2"])
    _seed_conv(store, "conv-C", ["C1", "C2"])

    summaries = store.list_conversations()
    assert len(summaries) == 3

    counts = {s["id"]: s["count"] for s in summaries}
    assert counts == {"conv-A": 2, "conv-B": 2, "conv-C": 2}

    for s in summaries:
        assert s["title"]  # every group has a derived title
        assert s["first_active"]
        assert s["last_active"]
        assert isinstance(s["trade_dates"], list)
        assert s["count"] == 2


def test_list_orders_by_last_active_desc(store):
    """Newest-active conversation surfaces first."""
    _seed_conv(store, "old", ["old-Q1", "old-Q2"])
    _seed_conv(store, "mid", ["mid-Q1", "mid-Q2"])
    _seed_conv(store, "new", ["new-Q1", "new-Q2"])

    summaries = store.list_conversations()
    ids = [s["id"] for s in summaries]
    # Order must be desc by last_active, which is the timestamp of the
    # second row in each conv. With real wall-clock ordering, "new" wins.
    assert ids[0] == "new"
    assert ids[-1] == "old"
    assert set(ids) == {"old", "mid", "new"}


def test_title_truncates_long_first_question(store):
    """A first question longer than 20 chars gets a '...' suffix."""
    long_q = "请帮我分析一下今天市场热点的整体表现"  # 18 chars - too short, no ellipsis
    very_long_q = "请帮我详细分析一下今天市场热点的整体表现并给出建议"  # 25 chars - gets truncated
    _seed_conv(store, "short", [long_q, "follow-up"])
    _seed_conv(store, "long", [very_long_q, "follow-up"])

    summaries = {s["id"]: s for s in store.list_conversations()}
    # short: 18 chars, under 20, no ellipsis
    assert summaries["short"]["title"] == long_q
    # long: 25 chars, > 20, must end with "..."
    assert summaries["long"]["title"].endswith("...")
    # And the visible prefix must come from the original first 24 chars.
    assert summaries["long"]["title"].startswith(very_long_q[:24])


def test_get_returns_ordered_qa(store):
    """4 entries in the same conv come back ordered by created_at ascending."""
    _seed_conv(store, "conv-X", ["X1", "X2", "X3", "X4"])
    entries = store.get_conversation("conv-X")
    assert len(entries) == 4
    questions = [e["question"] for e in entries]
    # Each store_conversation call writes a fresh ISO timestamp; with back-to-back
    # calls in this fast loop the order should still be insertion order.
    assert questions == ["X1", "X2", "X3", "X4"]
    for e in entries:
        assert set(e.keys()) == {"ts", "role", "question", "answer", "trade_date"}
        assert e["answer"].startswith("answer for ")
        assert e["trade_date"] == "2026-07-15"
        assert e["ts"]


def test_get_unknown_id_returns_empty(store):
    """Unknown / empty conv ids must return [] without raising."""
    _seed_conv(store, "conv-1", ["hello"])
    # Unknown id → empty list
    assert store.get_conversation("does-not-exist") == []
    # Empty id is also fine (defensive)
    assert store.get_conversation("") == []


def test_delete_removes_all_entries(store):
    """delete_conversation removes every row in the target conv, leaving
    other conversations untouched."""
    _seed_conv(store, "keep", ["K1", "K2", "K3"])
    _seed_conv(store, "kill", ["X1", "X2"])

    removed = store.delete_conversation("kill")
    assert removed == 2

    # "kill" is gone
    assert store.get_conversation("kill") == []
    # "keep" is intact
    keep = store.get_conversation("keep")
    assert [e["question"] for e in keep] == ["K1", "K2", "K3"]
    # And the list shows only "keep"
    assert [s["id"] for s in store.list_conversations()] == ["keep"]


def test_max_cap_evicts_oldest(store):
    """Writing more than MAX_CONVERSATIONS distinct convs evicts the oldest.

    Each conv here only has 1 entry, so by first_active the eviction order
    is the insertion order.
    """
    assert MAX_CONVERSATIONS == 50  # sanity: the constant the spec pinned

    for i in range(MAX_CONVERSATIONS + 1):
        _seed_conv(store, f"conv-{i:03d}", [f"Q{i}"])

    summaries = store.list_conversations()
    assert len(summaries) == MAX_CONVERSATIONS

    # The very first conv we wrote must have been evicted.
    kept_ids = {s["id"] for s in summaries}
    assert "conv-000" not in kept_ids
    # The newest one we wrote must still be there.
    assert "conv-050" in kept_ids

    # Sanity: the kept set is a contiguous block from the second insertion
    # to the last one.
    expected = {f"conv-{i:03d}" for i in range(1, MAX_CONVERSATIONS + 1)}
    assert kept_ids == expected


def test_append_only_rows_survive_reload(tmp_path):
    """追加式 JSONL: 新实例 reload 后所有行仍在 (无全量重写丢写)."""
    p = str(tmp_path / "memory.jsonl")
    s1 = MemoryStore(path=p)
    for i in range(20):
        s1.store_conversation(
            question=f"q{i}",
            answer=f"a{i}",
            trade_date="2026-07-15",
            target_type="ticker",
            target="X",
            conversation_id=f"c{i}",
        )
    s2 = MemoryStore(path=p)
    conv_rows = [e for e in s2.load() if e.get("kind") == "conversation"]
    assert len(conv_rows) == 20


def test_append_only_trims_groups_at_cap(tmp_path):
    """超过 MAX_CONVERSATIONS 时裁剪旧组, 触发整文件重写而非纯追加."""
    p = str(tmp_path / "memory.jsonl")
    s1 = MemoryStore(path=p)
    for i in range(MAX_CONVERSATIONS + 5):
        s1.store_conversation(
            question=f"q{i}",
            answer=f"a{i}",
            trade_date="2026-07-15",
            target_type="ticker",
            target="X",
            conversation_id=f"c{i}",
        )
    s2 = MemoryStore(path=p)
    conv_ids = {
        e.get("conversation_id") for e in s2.load() if e.get("kind") == "conversation"
    }
    assert len(conv_ids) == MAX_CONVERSATIONS
