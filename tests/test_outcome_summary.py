"""outcome_summary — Sprint 1 / ADR-0038."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from advanced_trading_agent.config import config
from advanced_trading_agent.data_agent.outcome_summary import compute_outcome_summary


def _write_memory(path: Path, entries: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


@pytest.fixture
def memory_path(monkeypatch, tmp_path):
    """指向 tmp_path/memory.jsonl 的 memory_path."""
    mem = tmp_path / "memory.jsonl"
    monkeypatch.setattr(config, "_config", {"memory_path": str(mem),
                                               "results_dir": str(tmp_path)})
    yield mem


def test_compute_outcome_summary_empty(memory_path):
    s = compute_outcome_summary()
    assert s["pending_decisions"] == 0
    assert s["outcomes_resolved"] == 0
    assert s["reflections"]["written"] == 0


def test_compute_outcome_summary_counts_pending_resolved_unresolved(memory_path):
    entries = [
        # pending
        {"kind": "decision", "date": "2026-08-10", "ticker": "X", "pending": True},
        # resolved (horizons)
        {"kind": "decision", "date": "2026-08-09", "ticker": "Y", "pending": False,
         "outcome": {"horizons": [{"horizon": 1}], "resolved_at": "2026-08-10T15:30:00"}},
        # unresolved - no base price
        {"kind": "decision", "date": "2026-08-08", "ticker": "Z", "pending": False,
         "outcome": {"unresolved_reason": "no_base_price", "resolved_at": "2026-08-10T15:30:00"}},
        # unresolved - missing date
        {"kind": "decision", "date": "2026-08-07", "ticker": "W", "pending": False,
         "outcome": {"unresolved_reason": "missing_trade_date_or_code", "resolved_at": "2026-08-10T15:30:00"}},
        # not a decision
        {"kind": "conversation", "question": "x", "answer": "y"},
    ]
    _write_memory(memory_path, entries)
    s = compute_outcome_summary()
    assert s["pending_decisions"] == 1
    assert s["outcomes_resolved"] == 1
    assert s["outcomes_unresolved"]["no_base_price"] == 1
    assert s["outcomes_unresolved"]["missing_trade_date_or_code"] == 1
    assert s["last_resolved_at"] == "2026-08-10T15:30:00"


def test_compute_outcome_summary_counts_reflections(memory_path):
    entries = [
        {"kind": "decision", "date": "2026-08-10", "ticker": "A",
         "outcome": {"horizons": [{"horizon": 1}]},
         "reflection": {"reflection_status": "ok",
                         "generated_at": "2026-08-10T16:00:00"}},
        {"kind": "decision", "date": "2026-08-10", "ticker": "B",
         "outcome": {"horizons": [{"horizon": 1}]},
         "reflection": {"reflection_status": "parse_fail",
                         "generated_at": "2026-08-10T16:01:00"}},
        {"kind": "decision", "date": "2026-08-10", "ticker": "C",
         "outcome": {"horizons": [{"horizon": 1}]},
         "reflection": {"reflection_status": "no_llm",
                         "generated_at": "2026-08-10T16:02:00"}},
        {"kind": "decision", "date": "2026-08-10", "ticker": "D",
         "outcome": {"horizons": [{"horizon": 1}]},
         "reflection": {"reflection_status": "skipped_no_llm",
                         "generated_at": "2026-08-10T16:03:00"}},
    ]
    _write_memory(memory_path, entries)
    s = compute_outcome_summary()
    assert s["reflections"]["written"] == 1
    assert s["reflections"]["parse_failed"] == 1
    # no_llm + skipped_no_llm 都合到 skipped_no_llm
    assert s["reflections"]["skipped_no_llm"] == 2
    assert s["last_reflection_at"] == "2026-08-10T16:03:00"


def test_compute_outcome_summary_corrupt_line_skipped(memory_path):
    with memory_path.open("w", encoding="utf-8") as f:
        f.write("{not-json\n")
        f.write(json.dumps({"kind": "decision", "date": "2026-08-10", "ticker": "X",
                              "pending": True}) + "\n")
    s = compute_outcome_summary()
    assert s["pending_decisions"] == 1