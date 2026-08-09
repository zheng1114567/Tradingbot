"""Outcome 的 LLM reflection — Sprint 1 / ADR-0037.

为 ``outcome`` 已结算的 decision 调一次 LLM, 输出 2-4 句 lesson
(plain prose, 禁止 markdown / bullet / header), 写入 entry.reflection.

参照 [TradingAgents reflect_on_final_decision](https://github.com/TauricResearch/TradingAgents)
(2-4 句锁死格式); 失败合同:
- LLM 不可用 / disabled  -> reflection_status="no_llm" / "skipped_no_llm"
- LLM 返回空 / parse 失败 -> reflection_status="parse_fail"
- 单条失败不阻塞其他
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable

from ..core.atomic_write import atomic_write_jsonl
from .memory_agent import MemoryStore

logger = logging.getLogger(__name__)

PROMPT_VERSION = "v1"
MAX_PROMPT_CHARS = 1500
ALLOWED_HEADERS = re.compile(r"(^|\n)\s*(#+\s|[-*]\s|\d+\.\s)")  # banned: # / - * / 1.


def _llm_disabled() -> bool:
    return os.environ.get("ATA_DISABLE_LLM", "0") == "1"


def _has_llm_key() -> bool:
    for k in ("DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "QWEN_API_KEY",
              "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "MINIMAX_API_KEY"):
        if os.environ.get(k):
            return True
    return False


def build_reflection_prompt(entry: dict[str, Any]) -> str:
    """生成 reflection prompt。锁定输出格式: 2-4 句 plain prose."""
    decision_data = entry.get("decision_data") or {}
    outcome = entry.get("outcome") or {}
    horizons = outcome.get("horizons") or []
    # 取第一个已结算的 horizon (1d) 做锚点; 其余补充上下文
    primary = next((h for h in horizons if h.get("horizon") == 1), horizons[0] if horizons else {})
    primary_exc = primary.get("excess_return")
    primary_raw = primary.get("raw_return")
    primary_mdd = primary.get("max_drawdown")

    reasons = decision_data.get("reasons") or []
    if isinstance(reasons, list):
        reasons_str = "; ".join(reasons[:3])[:200]
    else:
        reasons_str = str(reasons)[:200]

    parts = [
        "你是一位事后复盘的资深交易员。",
        "下面是一条已结算的决策记录。请用 2-4 句中文 plain prose（**禁止 markdown / bullet / 标题**）解释：",
        "1) 这条决策的判断为何对或错；2) 下次类似情境应该如何修正。",
        "",
        f"- ticker: {entry.get('ticker', 'unknown')}",
        f"- trade_date: {entry.get('date', 'unknown')}",
        f"- decision: {entry.get('decision', 'unknown')}",
        f"- 1 日 excess_return: {primary_exc}",
        f"- 1 日 raw_return: {primary_raw}",
        f"- 1 日 max_drawdown: {primary_mdd}",
        f"- 入场理由: {reasons_str}",
        "",
        "输出格式约束: 连续 2-4 句中文，中间用句号/逗号，禁止换行 + 列表符号。",
    ]
    prompt = "\n".join(parts)
    if len(prompt) > MAX_PROMPT_CHARS:
        prompt = prompt[:MAX_PROMPT_CHARS]
    return prompt


def _parse_reflection_response(text: str) -> str:
    """从 LLM 响应里提取 lesson 文本。
    - 去除 markdown 头/列表符号（防 prompt 漂移时格式破坏）;
    - 截取最长 4 句。
    """
    if not text:
        return ""
    # 去除 markdown 头 (## / ###)
    text = re.sub(r"(?m)^#+\s.*$", "", text)
    # 去除 bullet 头
    text = re.sub(r"(?m)^\s*[-*]\s+", "", text)
    # 去除编号列表 (1. 2.)
    text = re.sub(r"(?m)^\s*\d+\.\s+", "", text)
    # 去除 thinking 包裹
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    # 规范化换行: 避免 bullet 移除后残留的多行结构
    text = re.sub(r"\s*\n\s*", " ", text)
    # 截取前 4 句 (中文 / 英文句号)
    sentences = re.split(r"(?<=[。.!?！？])", text)
    sentences = [s.strip() for s in sentences if s.strip()]
    return "".join(sentences[:4]).strip()


def _format_contains_banned(text: str) -> bool:
    return bool(ALLOWED_HEADERS.search(text))


@dataclass
class ReflectionSummary:
    written: int = 0
    skipped_no_llm: int = 0
    skipped_disabled: int = 0
    parse_failed: int = 0
    errors: list[str] = field(default_factory=list)


def _call_llm(prompt: str, llm: Any) -> str:
    """LLM 调用包装。优先用传入 llm; 否则建一个最小 client。"""
    if llm is None:
        from ..llm.client import LLMClient

        llm = LLMClient()
    # 优先 chat(); 失败抛错由上层吞
    if hasattr(llm, "chat"):
        return llm.chat(prompt)
    if hasattr(llm, "invoke"):
        return llm.invoke(prompt)
    raise RuntimeError("llm has no chat/invoke")


def _write_reflection_for_entry(
    entry: dict[str, Any],
    *,
    llm: Any = None,
    model_name: str = "default",
) -> dict[str, Any]:
    """对单条 entry 写 reflection; 返回更新后的 entry。"""
    if _llm_disabled():
        return {
            **entry,
            "reflection": {
                **(entry.get("reflection") or {}),
                "reflection_status": "skipped_no_llm",
                "generated_at": datetime.now().isoformat(),
            },
        }

    prompt = build_reflection_prompt(entry)
    raw = ""
    status = "ok"
    try:
        raw = _call_llm(prompt, llm) or ""
    except Exception as exc:  # noqa: BLE001
        logger.warning("reflection LLM call failed for %s: %s", entry.get("ticker"), exc)
        return {
            **entry,
            "reflection": {
                **(entry.get("reflection") or {}),
                "reflection_status": "no_llm",
                "error": str(exc),
                "generated_at": datetime.now().isoformat(),
            },
        }

    lesson = _parse_reflection_response(raw)
    if not lesson or _format_contains_banned(lesson):
        status = "parse_fail"
        lesson = ""  # 不留半残 lesson
    return {
        **entry,
        "reflection": {
            **(entry.get("reflection") or {}),
            "lesson": lesson,
            "generated_at": datetime.now().isoformat(),
            "model": model_name,
            "prompt_version": PROMPT_VERSION,
            "reflection_status": status,
        },
    }


def write_reflections(
    memory_store: MemoryStore,
    *,
    llm: Any = None,
    only_pending_outcome: bool = True,
    batch_size: int = 16,
) -> ReflectionSummary:
    """扫描 memory_store 中 outcome 已结算但 reflection 为空的 entries, 写 lesson。

    Returns ReflectionSummary.
    """
    summary = ReflectionSummary()
    if _llm_disabled():
        summary.skipped_disabled = 1  # 全批跳过, 只标一次
        return summary
    if not _has_llm_key() and llm is None:
        summary.skipped_no_llm = 1
        return summary
    if memory_store._path is None:
        summary.errors.append("memory_path_not_configured")
        return summary

    entries = memory_store.load_entries()
    # 过滤: outcome 已结算 + reflection 缺 lesson
    candidates = []
    for e in entries:
        if e.get("kind") != "decision":
            continue
        if e.get("pending", True):
            continue
        outcome = e.get("outcome") or {}
        if not outcome.get("horizons"):
            continue
        reflection = e.get("reflection") or {}
        if only_pending_outcome and reflection.get("lesson"):
            continue
        candidates.append(e)

    # batch 处理: 串行调 LLM (token rate-limit 控制); 但每条 entry 失败独立.
    updates: dict[tuple, dict[str, Any]] = {}
    for entry in candidates:
        try:
            updated = _write_reflection_for_entry(entry, llm=llm)
            updates[(updated.get("kind"), updated.get("date"), updated.get("ticker"))] = updated
            status = updated.get("reflection", {}).get("reflection_status")
            if status == "ok":
                summary.written += 1
            elif status == "parse_fail":
                summary.parse_failed += 1
            elif status == "no_llm":
                summary.skipped_no_llm += 1
            elif status == "skipped_no_llm":
                summary.skipped_no_llm += 1
        except Exception as exc:  # noqa: BLE001
            summary.errors.append(f"{entry.get('ticker')}/{entry.get('date')}: {type(exc).__name__}: {exc}")
            logger.warning("write_reflection failed for %s: %s", entry.get("ticker"), exc)

    if updates:
        # 重写 JSONL
        merged: list[dict[str, Any]] = []
        for e in entries:
            key = (e.get("kind"), e.get("date"), e.get("ticker"))
            merged.append(updates.get(key, e))
        try:
            atomic_write_jsonl(memory_store._path, merged)
        except OSError as exc:
            summary.errors.append(f"write_failed: {exc}")
    return summary


__all__ = [
    "write_reflections",
    "build_reflection_prompt",
    "_parse_reflection_response",
    "ReflectionSummary",
    "PROMPT_VERSION",
]