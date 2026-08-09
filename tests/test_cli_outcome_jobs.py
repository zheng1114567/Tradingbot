"""cli.outcome_jobs 模块入口 — Sprint 1 / ADR-0039."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from advanced_trading_agent.cli import outcome_jobs


def test_main_unknown_command_exits():
    with pytest.raises(SystemExit) as e:
        outcome_jobs.main(["garbage"])
    assert e.value.code == 2


def test_main_resolve_no_memory_path_exits_2(capsys):
    with patch("advanced_trading_agent.agents.memory_agent.MemoryStore") as MockMem:
        MockMem.return_value._path = None
        rc = outcome_jobs.main(["resolve", "--memory-path", ""])
    assert rc == 2
    err = capsys.readouterr().err
    assert "memory_path not configured" in err


def test_main_resolve_calls_resolver(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ATA_DISABLE_LLM", "1")
    mem_path = tmp_path / "memory.jsonl"
    mem_path.write_text("", encoding="utf-8")
    fake_summary = MagicMock(resolved=3, errors=[])

    with patch("advanced_trading_agent.agents.outcome_resolver.resolve_pending_outcomes",
               return_value=fake_summary):
        rc = outcome_jobs.main(["resolve", "--memory-path", str(mem_path)])
    assert rc == 0


def test_main_reflect_calls_writer(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ATA_DISABLE_LLM", "1")
    mem_path = tmp_path / "memory.jsonl"
    mem_path.write_text("", encoding="utf-8")
    fake_summary = MagicMock(written=2, parse_failed=0, skipped_no_llm=1,
                              skipped_disabled=0, errors=[])

    with patch("advanced_trading_agent.agents.reflection_writer.write_reflections",
               return_value=fake_summary):
        rc = outcome_jobs.main(["reflect", "--memory-path", str(mem_path)])
    assert rc == 0


def test_main_all_calls_both(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ATA_DISABLE_LLM", "1")
    mem_path = tmp_path / "memory.jsonl"
    mem_path.write_text("", encoding="utf-8")
    resolve_summary = MagicMock(resolved=1, errors=[])
    reflect_summary = MagicMock(written=1, parse_failed=0, skipped_no_llm=0,
                                 skipped_disabled=0, errors=[])

    with patch("advanced_trading_agent.agents.outcome_resolver.resolve_pending_outcomes",
               return_value=resolve_summary), \
         patch("advanced_trading_agent.agents.reflection_writer.write_reflections",
               return_value=reflect_summary):
        rc = outcome_jobs.main(["all", "--memory-path", str(mem_path)])
    assert rc == 0


def test_safe_run_reflection_writer_no_path_skips(tmp_path, caplog):
    from advanced_trading_agent.data_agent import build_cache as bc

    with patch("advanced_trading_agent.agents.memory_agent.MemoryStore") as MockMem:
        MockMem.return_value._path = None
        import logging
        with caplog.at_level(logging.INFO, logger="advanced_trading_agent.data_agent.build_cache"):
            bc._safe_run_reflection_writer(tmp_path / "cache")
    assert any("reflection_writer: memory_path not configured" in r.message
                for r in caplog.records)


def test_safe_run_reflection_writer_swallows_exception(tmp_path, caplog):
    from advanced_trading_agent.data_agent import build_cache as bc

    with patch("advanced_trading_agent.agents.memory_agent.MemoryStore") as MockMem, \
         patch("advanced_trading_agent.agents.reflection_writer.write_reflections",
               side_effect=RuntimeError("boom")):
        MockMem.return_value._path = str(tmp_path / "mem.jsonl")
        import logging
        with caplog.at_level(logging.WARNING, logger="advanced_trading_agent.data_agent.build_cache"):
            bc._safe_run_reflection_writer(tmp_path / "cache")
    assert any("reflection_writer failed" in r.message for r in caplog.records)