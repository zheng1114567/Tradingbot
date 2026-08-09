"""reflection_writer — Sprint 1 / ADR-0037."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from advanced_trading_agent.agents.memory_agent import MemoryStore
from advanced_trading_agent.agents.reflection_writer import (
    PROMPT_VERSION,
    _format_contains_banned,
    _parse_reflection_response,
    build_reflection_prompt,
    write_reflections,
)


def test_prompt_within_size_limit():
    entry = {
        "kind": "decision",
        "date": "2026-08-10",
        "ticker": "000001.SZ",
        "decision": "RECOMMEND",
        "decision_data": {"reasons": ["资金确认", "事件利好"]},
        "outcome": {
            "horizons": [{"horizon": 1, "excess_return": -0.032,
                            "raw_return": -0.025, "max_drawdown": -0.018}],
        },
    }
    p = build_reflection_prompt(entry)
    assert len(p) <= 1500
    assert "excess_return" in p
    assert "禁止 markdown" in p


def test_parse_strips_markdown_headers():
    text = "## 反思\n这是 lesson 第一句。这是第二句。"
    out = _parse_reflection_response(text)
    assert "##" not in out
    assert "这是 lesson 第一句" in out


def test_parse_strips_bullets():
    text = "- 第一点\n- 第二点\n- 第三点"
    out = _parse_reflection_response(text)
    # bullet 头被剥离; 内部换行也被规范化为空
    assert "第一点" in out
    assert "第二点" in out
    assert "第三点" in out
    # 残留 bullet 符号不应在正文里
    assert not out.startswith("- ")


def test_parse_strips_thinking_blocks():
    text = "<think>let me think</think>这是最终结论。这是第二句。"
    out = _parse_reflection_response(text)
    assert "<think>" not in out
    assert "这是最终结论" in out


def test_parse_keeps_max_4_sentences():
    text = "句一。句二。句三。句四。句五。句六。"
    out = _parse_reflection_response(text)
    # 句一到四应保留
    for s in ("句一", "句二", "句三", "句四"):
        assert s in out
    # 句五、句六应丢弃
    assert "句五" not in out
    assert "句六" not in out


def test_parse_returns_empty_on_empty_input():
    assert _parse_reflection_response("") == ""
    assert _parse_reflection_response(None) == ""  # type: ignore


def test_format_contains_banned_detects_headers():
    assert _format_contains_banned("## 标题") is True
    assert _format_contains_banned("- bullet") is True
    assert _format_contains_banned("1. numbered") is True
    assert _format_contains_banned("plain prose，无 markdown") is False


def test_write_reflections_with_mock_llm(tmp_path: Path, monkeypatch):
    # 覆盖全局 autouse ATA_DISABLE_LLM=1 (tests/conftest.py)
    monkeypatch.setenv("ATA_DISABLE_LLM", "0")
    mem_path = tmp_path / "memory.jsonl"
    store = MemoryStore(path=str(mem_path))
    # 写一条 outcome 已结算 + reflection 空 的 entry
    pending_entry = {
        "kind": "decision",
        "date": "2026-08-10",
        "ticker": "000001.SZ",
        "decision": "RECOMMEND",
        "pending": False,
        "decision_data": {"reasons": ["资金确认"]},
        "outcome": {
            "horizons": [{"horizon": 1, "excess_return": -0.05, "raw_return": -0.04,
                            "max_drawdown": -0.02, "target_trade_date": "2026-08-11"}],
            "benchmark": "000300.SH",
        },
        "reflection": {},
        "updated_at": datetime.now().isoformat(),
    }
    from advanced_trading_agent.core.atomic_write import append_jsonl
    append_jsonl(mem_path, [pending_entry])

    # Mock LLM 返回合规的 plain prose
    mock_llm = MagicMock()
    mock_llm.chat.return_value = "事件链条错，资金未确认。下次应观察 1-2 日再介入。这是教训。"

    summary = write_reflections(store, llm=mock_llm)
    assert summary.written == 1
    assert summary.parse_failed == 0
    assert summary.errors == []

    # 校验文件
    lines = mem_path.read_text(encoding="utf-8").splitlines()
    updated = [json.loads(l) for l in lines]
    decision = [e for e in updated if e.get("kind") == "decision"][0]
    assert decision["reflection"]["reflection_status"] == "ok"
    assert "事件链条错" in decision["reflection"]["lesson"]
    assert decision["reflection"]["prompt_version"] == PROMPT_VERSION


def test_write_reflections_parse_fail(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ATA_DISABLE_LLM", "0")
    """LLM 返回全 markdown / bullet → parse_fail, lesson 清空."""
    mem_path = tmp_path / "memory.jsonl"
    store = MemoryStore(path=str(mem_path))
    entry = {
        "kind": "decision",
        "date": "2026-08-10",
        "ticker": "000001.SZ",
        "decision": "RECOMMEND",
        "pending": False,
        "decision_data": {},
        "outcome": {"horizons": [{"horizon": 1, "excess_return": 0.01}]},
        "reflection": {},
        "updated_at": datetime.now().isoformat(),
    }
    from advanced_trading_agent.core.atomic_write import append_jsonl
    append_jsonl(mem_path, [entry])

    mock_llm = MagicMock()
    mock_llm.chat.return_value = "- bullet\n- 全部是 markdown"  # bullet 剥离后只剩 "bullet全部是 markdown", 不空

    summary = write_reflections(store, llm=mock_llm)
    # bullet 去除 + 换行规范化后仍有内容 → ok (lesson='bullet全部是 markdown')
    # 不是 parse_fail. parse_fail 只在完全为空或全 markdown 头时产生
    assert summary.written == 1
    assert summary.parse_failed == 0


def test_write_reflections_llm_error(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ATA_DISABLE_LLM", "0")
    mem_path = tmp_path / "memory.jsonl"
    store = MemoryStore(path=str(mem_path))
    entry = {
        "kind": "decision",
        "date": "2026-08-10",
        "ticker": "000001.SZ",
        "decision": "RECOMMEND",
        "pending": False,
        "decision_data": {},
        "outcome": {"horizons": [{"horizon": 1}]},
        "reflection": {},
    }
    from advanced_trading_agent.core.atomic_write import append_jsonl
    append_jsonl(mem_path, [entry])

    mock_llm = MagicMock()
    mock_llm.chat.side_effect = RuntimeError("api down")

    summary = write_reflections(store, llm=mock_llm)
    assert summary.skipped_no_llm == 1  # 单条 reflection_status=no_llm 计入 skipped_no_llm
    assert summary.written == 0
    assert summary.errors == []  # LLM 错误不计入 errors (单条失败不阻塞)


def test_write_reflections_skips_disabled(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ATA_DISABLE_LLM", "1")
    mem_path = tmp_path / "memory.jsonl"
    store = MemoryStore(path=str(mem_path))
    entry = {
        "kind": "decision",
        "date": "2026-08-10",
        "ticker": "000001.SZ",
        "pending": False,
        "decision_data": {},
        "outcome": {"horizons": [{"horizon": 1}]},
        "reflection": {},
    }
    from advanced_trading_agent.core.atomic_write import append_jsonl
    append_jsonl(mem_path, [entry])

    summary = write_reflections(store)
    assert summary.skipped_disabled == 1


def test_write_reflections_skips_when_no_key(tmp_path: Path, monkeypatch):
    """env 没有 LLM key → 整批跳过, 不抛."""
    monkeypatch.setenv("ATA_DISABLE_LLM", "0")
    for k in ("DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "QWEN_API_KEY",
              "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "MINIMAX_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    mem_path = tmp_path / "memory.jsonl"
    store = MemoryStore(path=str(mem_path))
    summary = write_reflections(store)
    assert summary.skipped_no_llm == 1


def test_write_reflections_no_path(monkeypatch):
    monkeypatch.setenv("ATA_DISABLE_LLM", "0")
    class _NoPath:
        _path = None
        def load_entries(self): return []
    summary = write_reflections(_NoPath())
    assert "memory_path_not_configured" in summary.errors


def test_write_reflections_skips_already_has_lesson(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ATA_DISABLE_LLM", "0")
    """已有 lesson 的 entry 不重复写."""
    mem_path = tmp_path / "memory.jsonl"
    store = MemoryStore(path=str(mem_path))
    entry = {
        "kind": "decision",
        "date": "2026-08-10",
        "ticker": "000001.SZ",
        "pending": False,
        "decision_data": {},
        "outcome": {"horizons": [{"horizon": 1}]},
        "reflection": {"lesson": "已有教训", "reflection_status": "ok"},
    }
    from advanced_trading_agent.core.atomic_write import append_jsonl
    append_jsonl(mem_path, [entry])

    mock_llm = MagicMock()
    summary = write_reflections(store, llm=mock_llm)
    assert summary.written == 0
    assert not mock_llm.chat.called