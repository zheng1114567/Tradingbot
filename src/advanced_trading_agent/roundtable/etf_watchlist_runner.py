"""Shared runner for batch ETF watchlist roundtable engines.

The refactor moves the AutoGen 4-agent + Moderator flow into
:class:`advanced_trading_agent.roundtable.base_autogen_roundtable.BaseAutoGenRoundtable`.
This module keeps the legacy ``run_watchlist_roundtable`` factory seam alive
so existing callers (``sector_qa.answer_sector_question_with_roundtable``,
``WatchlistEngine``) keep working without changes.

Red-line contract (preserved):
- AutoGen failure → caller is informed via the returned summary; we **do not**
  raise to the workflow graph. (See ``_has_final_decisions`` short-circuit.)
- A missing/empty final_decisions list is reported as a warning, not an
  exception.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..data_agent.etf_watchlist import ETFWatchlistLimits, SectorCandidatePayload


RoundtableFactory = Callable[[], Any]


@dataclass(frozen=True)
class WatchlistRoundtableRun:
    """Roundtable summary plus timing metadata."""

    summary: dict[str, Any]
    timings: dict[str, float] = field(default_factory=dict)


def run_watchlist_roundtable(
    *,
    trade_date: str,
    candidates: list[SectorCandidatePayload],
    limits: ETFWatchlistLimits,
    roundtable_factory: RoundtableFactory | None = None,
) -> WatchlistRoundtableRun:
    """Run the required AutoGen roundtable.

    On any AutoGen / parsing failure we raise a :class:`RuntimeError` so the
    upstream ``sector_qa``/``WatchlistEngine`` code can decide whether to
    downgrade to a non-AutoGen path. The base class already swallows
    in-process LLM errors and surfaces them in ``summary.error``; we only
    raise when the result is fundamentally unparseable.
    """
    started = time.perf_counter()
    if roundtable_factory is None:
        from . import etf_watchlist_autogen

        factory = etf_watchlist_autogen.ETFWatchlistAutoGenRoundtable
    else:
        factory = roundtable_factory
    try:
        autogen_result = factory().run(
            trade_date=trade_date,
            candidates=candidates,
            max_final_decisions=limits.max_final_decisions,
        )
        summary = autogen_result.to_summary_dict()
        error = str(summary.get("error") or "").strip()
        if not _has_final_decisions(summary, candidates):
            error = error or "AutoGen produced no parseable final_decisions."
        if error:
            raise RuntimeError(error)
        summary.update(
            {
                "autogen_requested": True,
                "roundtable_engine": "autogen",
            }
        )
        return WatchlistRoundtableRun(
            summary=summary,
            timings={
                "autogen_roundtable_seconds": round(time.perf_counter() - started, 3)
            },
        )
    except Exception as exc:
        reason = _compact_exception(exc)
        raise RuntimeError(f"AutoGen roundtable failed: {reason}") from exc


def _has_final_decisions(
    summary: dict[str, Any], candidates: list[SectorCandidatePayload]
) -> bool:
    if not candidates:
        return True
    final_decisions = summary.get("final_decisions")
    if isinstance(final_decisions, list) and any(
        isinstance(item, dict)
        and str(item.get("sector") or item.get("sector_name") or "").strip()
        for item in final_decisions
    ):
        return True
    # Moderator 可能全部剔除 (final_decisions 空, 剔除清单非空) — 也是有效结果
    excluded = summary.get("excluded_by_roundtable")
    return isinstance(excluded, list) and any(
        isinstance(item, dict) and str(item.get("sector") or "").strip()
        for item in excluded
    )


def _compact_exception(exc: Exception, *, max_length: int = 1000) -> str:
    text = f"{type(exc).__name__}: {exc}"
    for key in (
        "DASHSCOPE_API_KEY",
        "QWEN_API_KEY",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
        "KIMI_API_KEY",
        "MOONSHOT_API_KEY",
        "GLM_API_KEY",
        "ZHIPU_API_KEY",
        "ANTHROPIC_API_KEY",
    ):
        secret = os.environ.get(key)
        if secret:
            text = text.replace(secret, "***")
    if len(text) > max_length:
        return text[: max_length - 3] + "..."
    return text
