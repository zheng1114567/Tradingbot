"""Outcome summary helpers — Sprint 1 / ADR-0038.

扫描 memory JSONL 统计 pending / resolved / reflections。
不调 LLM / 不重算 outcome, 仅扫描已存数据。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import config

logger = logging.getLogger(__name__)


def _memory_path() -> Path | None:
    """memory_path 优先从 config 取, 否则用默认 results_dir/memory.jsonl."""
    configured = config.get("memory_path") if hasattr(config, "get") else None
    if configured:
        return Path(configured).expanduser()
    base = config.get("results_dir") if hasattr(config, "get") else None
    if base:
        candidate = Path(base) / "memory.jsonl"
        if candidate.exists():
            return candidate
    return Path("data/results/memory.jsonl")


def compute_outcome_summary() -> dict[str, Any]:
    """扫描 memory JSONL, 返回 outcome_summary dict."""
    path = _memory_path()
    if path is None or not path.exists():
        return {
            "pending_decisions": 0,
            "outcomes_resolved": 0,
            "outcomes_unresolved": {},
            "reflections": {
                "written": 0, "parse_failed": 0,
                "skipped_no_llm": 0, "skipped_disabled": 0,
            },
            "last_resolved_at": None,
            "last_reflection_at": None,
            "memory_path": str(path) if path else None,
        }

    pending = 0
    resolved = 0
    unresolved: dict[str, int] = {}
    refl_written = 0
    refl_parse_failed = 0
    refl_skipped_no_llm = 0
    refl_skipped_disabled = 0
    last_resolved: datetime | None = None
    last_reflection: datetime | None = None

    try:
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(entry, dict):
                    continue
                if entry.get("kind") != "decision":
                    continue
                if entry.get("pending"):
                    pending += 1
                    continue
                outcome = entry.get("outcome") or {}
                if outcome.get("horizons"):
                    resolved += 1
                else:
                    reason = outcome.get("unresolved_reason") or "unknown"
                    unresolved[reason] = unresolved.get(reason, 0) + 1

                # outcome 时间戳
                ts = outcome.get("resolved_at")
                if isinstance(ts, str):
                    try:
                        dt = datetime.fromisoformat(ts)
                        if last_resolved is None or dt > last_resolved:
                            last_resolved = dt
                    except ValueError:
                        pass

                reflection = entry.get("reflection") or {}
                status = reflection.get("reflection_status")
                if status == "ok":
                    refl_written += 1
                elif status == "parse_fail":
                    refl_parse_failed += 1
                elif status == "no_llm":
                    refl_skipped_no_llm += 1
                elif status == "skipped_no_llm":
                    refl_skipped_no_llm += 1
                ts = reflection.get("generated_at")
                if isinstance(ts, str):
                    try:
                        dt = datetime.fromisoformat(ts)
                        if last_reflection is None or dt > last_reflection:
                            last_reflection = dt
                    except ValueError:
                        pass
    except OSError as exc:
        return {"error": f"memory_read_failed: {exc}"}

    return {
        "pending_decisions": pending,
        "outcomes_resolved": resolved,
        "outcomes_unresolved": unresolved,
        "reflections": {
            "written": refl_written,
            "parse_failed": refl_parse_failed,
            "skipped_no_llm": refl_skipped_no_llm,
            "skipped_disabled": refl_skipped_disabled,
        },
        "last_resolved_at": last_resolved.isoformat() if last_resolved else None,
        "last_reflection_at": last_reflection.isoformat() if last_reflection else None,
        "memory_path": str(path),
    }


__all__ = ["compute_outcome_summary"]