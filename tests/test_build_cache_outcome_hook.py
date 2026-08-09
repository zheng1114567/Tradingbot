"""build_cache 钩子 _safe_run_outcome_resolver 验证 — Sprint 0 / ADR-0035 T7.5."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from advanced_trading_agent.data_agent import build_cache as bc


def test_safe_run_outcome_resolver_calls_resolver(tmp_path, caplog):
    """build_cache 末尾会调一次 resolve_pending_outcomes; 异常被吞."""
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()

    fake_summary = MagicMock(resolved=3, errors=["x"])

    with patch("advanced_trading_agent.agents.memory_agent.MemoryStore") as MockMem, \
         patch("advanced_trading_agent.agents.outcome_resolver.resolve_pending_outcomes",
               return_value=fake_summary) as mock_resolve, \
         patch("advanced_trading_agent.data_agent.build_cache.DailyStore") as MockDS:
        MockMem.return_value._path = str(tmp_path / "mem.jsonl")
        MockDS.return_value = MagicMock()
        with caplog.at_level(logging.INFO, logger="advanced_trading_agent.data_agent.build_cache"):
            bc._safe_run_outcome_resolver(cache_dir)
        assert mock_resolve.called

    assert any("outcome_resolver: resolved=3" in r.message for r in caplog.records)


def test_safe_run_outcome_resolver_no_path_skips(tmp_path, caplog):
    """memory_path 未配置 → skip, 不调 resolver."""
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()

    with patch("advanced_trading_agent.agents.memory_agent.MemoryStore") as MockMem, \
         patch("advanced_trading_agent.agents.outcome_resolver.resolve_pending_outcomes") as mock_resolve:
        MockMem.return_value._path = None
        bc._safe_run_outcome_resolver(cache_dir)
        assert not mock_resolve.called


def test_safe_run_outcome_resolver_swallows_exception(tmp_path, caplog):
    """resolver 抛错 → log warning, 不抛."""
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()

    with patch("advanced_trading_agent.agents.memory_agent.MemoryStore") as MockMem, \
         patch("advanced_trading_agent.agents.outcome_resolver.resolve_pending_outcomes",
               side_effect=RuntimeError("boom")):
        MockMem.return_value._path = str(tmp_path / "mem.jsonl")
        with caplog.at_level(logging.WARNING, logger="advanced_trading_agent.data_agent.build_cache"):
            bc._safe_run_outcome_resolver(cache_dir)
    assert any("outcome_resolver failed" in r.message for r in caplog.records)