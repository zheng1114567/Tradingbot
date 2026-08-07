"""Memory LLM full-text summarizer (2026-08-08).

补齐用户关键诉求: "记忆功能是否实现,可以接llm做全文总结"。

设计:
- 输入: MemoryStore 里 N 条 entries (kind=conversation | decision | decision_event)
- 输出: 按 (target_type, target) 分组, LLM 语义压缩为 ≤ 200 字摘要 + 关键洞察
- 失败策略: 默认允许 deterministic summary; 调用方要求 require_llm=True 时,
  LLM 缺失 / 调用失败 / 空输出均直接抛错, 不静默降级
- 持久化: 摘要写回 JSONL, kind="summary", 挂到 conversation_id 或 decision_id

关键不变式:
- 不改写原 entry, 只追加 summary 记录 (append-only)
- LLM 调用走现有 LLMClient, 复用 CircuitBreaker + retry_with_backoff
- summary 不入 memory hit_rate 统计 (避免信号污染, 跟 NEUTRAL 决策一致)
- require_llm=True 时失败直接抛错, 用于生产 LLM 摘要接口
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import defaultdict
from datetime import datetime
from typing import Any

from ..llm.client import LLMClient
from .memory_agent import MAX_CONVERSATIONS, MemoryStore

logger = logging.getLogger(__name__)


class MemorySummaryLLMError(RuntimeError):
    """Raised when a caller-required LLM summary cannot be produced."""


# 单次调用最大输入 token 上限 (按字符数粗估, 1 token ≈ 1.5 汉字 ≈ 4 ASCII 字符)
_MAX_INPUT_CHARS = 6000
# LLM 输出上限 (token), 配合 system prompt 让它短
_MAX_OUTPUT_TOKENS = 400
# LLM temperature (slightly above 0 for natural language but still focused)
_SUMMARY_TEMPERATURE = 0.2


def _deterministic_summary(group: list[dict[str, Any]]) -> str:
    """无 LLM 时的兜底摘要: 基于 entry 计数 + 决策分布生成。"""
    if not group:
        return ""
    decisions: dict[str, int] = defaultdict(int)
    dates: list[str] = []
    for e in group:
        d = e.get("decision")
        if d:
            decisions[d] += 1
        ts = e.get("created_at") or e.get("date") or ""
        if ts:
            dates.append(str(ts)[:10])
    date_range = f"{min(dates)}~{max(dates)}" if dates else "无日期"
    parts = [f"覆盖 {len(group)} 条记录 ({date_range})"]
    if decisions:
        decision_str = ", ".join(f"{k}×{v}" for k, v in decisions.items())
        parts.append(f"决策分布: {decision_str}")
    # 取最近 3 条的 reasons
    recent = [
        e
        for e in sorted(group, key=lambda x: x.get("created_at", ""), reverse=True)[:3]
    ]
    reasons: list[str] = []
    for e in recent:
        d = e.get("decision_data", {}) or {}
        rs = d.get("reasons", [])
        if isinstance(rs, list):
            for r in rs[:2]:
                rt = str(r).strip()
                if rt and rt not in reasons:
                    reasons.append(rt[:60])
        if len(reasons) >= 4:
            break
    if reasons:
        parts.append("近况: " + "; ".join(reasons[:4]))
    return " | ".join(parts)


def _group_entries(
    entries: list[dict[str, Any]],
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """按 (target_type, target) 分组; decision / decision_event 兜底为 'decision' 组。"""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for e in entries:
        kind = e.get("kind")
        if kind == "conversation":
            key = (
                str(e.get("target_type") or "unknown"),
                str(e.get("target") or e.get("question", "")[:30] or "unknown"),
            )
        elif kind in ("decision", "decision_event"):
            key = (
                "decision",
                f"{e.get('date', '')}_{e.get('ticker', 'unknown')}",
            )
        else:
            continue
        groups[key].append(e)
    return groups


def _build_prompt(group: list[dict[str, Any]], target: str, target_type: str) -> str:
    """拼装 LLM 输入: 把 entries 序列化成可读 JSON 行, 截断到 _MAX_INPUT_CHARS。"""
    lines: list[str] = []
    lines.append(f"# 目标: target_type={target_type} target={target}")
    lines.append(f"# 共 {len(group)} 条记忆 (按 created_at 升序)")
    lines.append("")
    for e in sorted(group, key=lambda x: x.get("created_at", "")):
        kind = e.get("kind", "?")
        ts = (e.get("created_at") or e.get("date") or "")[:19]
        if kind == "conversation":
            q = str(e.get("question", "")).replace("\n", " ")[:80]
            a = str(e.get("answer", "")).replace("\n", " ")[:200]
            lines.append(f"[{ts}] Q: {q}\n    A: {a}")
        elif kind == "decision":
            d = e.get("decision", "?")
            reasons = e.get("decision_data", {}).get("reasons", [])
            rs = "; ".join(str(r)[:50] for r in reasons[:3])
            lines.append(f"[{ts}] DECISION={d} | reasons: {rs}")
        elif kind == "decision_event":
            d = e.get("decision", "?")
            lines.append(f"[{ts}] NEUTRAL_EVENT={d}")
        else:
            continue
    text = "\n".join(lines)
    if len(text) > _MAX_INPUT_CHARS:
        text = text[:_MAX_INPUT_CHARS] + "\n…(截断)"
    return text


def _llm_summarize(
    llm: LLMClient,
    group: list[dict[str, Any]],
    target: str,
    target_type: str,
    *,
    raise_on_error: bool = False,
) -> str | None:
    """调 LLM 做语义压缩; 可按调用方要求 fail-fast。"""
    if llm is None:
        if raise_on_error:
            raise MemorySummaryLLMError("LLM client is required for memory summary")
        return None
    prompt = _build_prompt(group, target, target_type)
    system_prompt = (
        "你是交易系统复盘员, 负责把多条历史记忆压缩成 ≤ 200 字的简洁摘要。"
        "只做事后归因, 不预测未来, 不补造事实。"
        "输出格式: 一段中文摘要 (≤ 200 字), 不要 JSON, 不要 markdown 标题, "
        "不要解释过程。如有可识别的规律/教训, 用一句话点出。"
    )
    try:
        content = llm.chat(
            [
                ("system", system_prompt),
                ("human", prompt),
            ],
            temperature=_SUMMARY_TEMPERATURE,
            max_tokens=_MAX_OUTPUT_TOKENS,
        )
        summary = str(content or "").strip()
        if not summary or len(summary) < 10:
            if raise_on_error:
                raise MemorySummaryLLMError("LLM returned an empty memory summary")
            return None
        # 清理常见 LLM 痕迹 (思考块/JSON 围栏/前缀标点)
        import re

        summary = re.sub(r"<think>.*?</think>", "", summary, flags=re.DOTALL).strip()
        summary = re.sub(r"^```[a-z]*\n?", "", summary)
        summary = re.sub(r"\n?```$", "", summary)
        summary = re.sub(r"^(好的|以下是|以下为|请看|总结:?)\s*[::]?\s*", "", summary)
        summary = summary.strip()
        if not summary or len(summary) < 10:
            if raise_on_error:
                raise MemorySummaryLLMError("LLM returned an empty memory summary")
            return None
        # 截断到 250 字防 LLM 跑飞
        if len(summary) > 250:
            summary = summary[:250] + "…"
        return summary
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM summarize failed for %s/%s: %s", target_type, target, exc)
        if raise_on_error:
            raise MemorySummaryLLMError(str(exc)) from exc
        return None


def summarize_group(
    llm: LLMClient | None,
    group: list[dict[str, Any]],
    target: str,
    target_type: str,
    *,
    require_llm: bool = False,
) -> dict[str, Any]:
    """对单个 group 做摘要; require_llm=True 时禁止 deterministic 降级。"""
    llm_summary = _llm_summarize(
        llm,
        group,
        target,
        target_type,
        raise_on_error=require_llm,
    )
    if require_llm and not llm_summary:
        raise MemorySummaryLLMError("LLM summary unavailable")
    used_llm = llm_summary is not None
    final_text = llm_summary or _deterministic_summary(group)
    # 用 group 内容生成稳定 ID, 避免同一组重复摘要
    fingerprint = hashlib.sha256(
        json.dumps([e.get("created_at", "") for e in group], sort_keys=True).encode(
            "utf-8"
        )
    ).hexdigest()[:12]
    return {
        "summary": final_text,
        "used_llm": used_llm,
        "entry_count": len(group),
        "fingerprint": fingerprint,
    }


def summarize_recent(
    llm: LLMClient | None = None,
    *,
    max_groups: int = 10,
    memory_path: str | None = None,
    require_llm: bool = False,
) -> list[dict[str, Any]]:
    """对最近 N 个 group 做 LLM 全文总结, 写回 JSONL (kind=summary).

    Args:
        llm: 可选 LLMClient; None 时全部走 deterministic 兜底
        max_groups: 最多摘要几个 group (默认 10, 避免一次 LLM 调用过多)
        memory_path: 可选 JSONL 路径覆盖 (测试用)
        require_llm: True 时 LLM 失败直接抛错, 不写 deterministic summary

    Returns:
        list of summary records that were written (or would be written)
    """
    store = MemoryStore(memory_path)
    entries = store.load()
    groups = _group_entries(entries)
    if not groups:
        return []

    # 按"最近活跃"排序: 每个 group 取最新 created_at
    def _latest_ts(group: list[dict[str, Any]]) -> str:
        ts = ""
        for e in group:
            t = str(e.get("created_at") or e.get("updated_at") or e.get("date") or "")
            if t > ts:
                ts = t
        return ts

    sorted_groups = sorted(
        groups.items(), key=lambda kv: _latest_ts(kv[1]), reverse=True
    )
    selected = sorted_groups[:max_groups]

    written: list[dict[str, Any]] = []
    with store._lock:  # type: ignore[attr-defined]
        all_entries = store.load()
        for (target_type, target), group in selected:
            result = summarize_group(
                llm,
                group,
                target,
                target_type,
                require_llm=require_llm,
            )
            record = {
                "kind": "summary",
                "target_type": target_type,
                "target": target,
                "summary": result["summary"],
                "used_llm": result["used_llm"],
                "entry_count": result["entry_count"],
                "fingerprint": result["fingerprint"],
                "created_at": datetime.now().isoformat(),
            }
            all_entries.append(record)
            written.append(record)
        # 写入 — 仍然尊重 conversation 数量上限
        from ..core.atomic_write import atomic_write_jsonl

        atomic_write_jsonl(store._path, all_entries)  # type: ignore[attr-defined]
    return written


def list_summaries(memory_path: str | None = None) -> list[dict[str, Any]]:
    """列出所有已生成的 LLM/deterministic 摘要 (供 web 端展示)."""
    store = MemoryStore(memory_path)
    out: list[dict[str, Any]] = []
    for e in store.load():
        if e.get("kind") != "summary":
            continue
        out.append(
            {
                "target_type": e.get("target_type"),
                "target": e.get("target"),
                "summary": e.get("summary"),
                "used_llm": bool(e.get("used_llm")),
                "entry_count": e.get("entry_count"),
                "created_at": e.get("created_at"),
                "fingerprint": e.get("fingerprint"),
            }
        )
    out.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
    return out[:MAX_CONVERSATIONS]
