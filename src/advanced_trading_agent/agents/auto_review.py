"""Auto-trigger the delayed-reflection review after analysis runs.

Why this module exists
----------------------
``MemoryStore.store_decision`` writes pending rows to ``memory.jsonl``.
Without somebody calling :func:`backtest.scheduler.run_daily_review`, those
rows stay ``pending=True`` forever and the strategy calibration stats in
``review_config`` (``min_samples_to_adjust=30`` etc.) never fire.

This module is the missing wiring: it makes analysis entry points cheap
side-effect resolve pending reflections when there is any work to do, and
skip the work entirely when the store is empty.

Public API
----------
- :func:`run_post_analysis_review` — cheap runner; returns a summary dict.
- :func:`should_run_post_analysis_review` — predicate used to short-circuit
  when no pending entries exist.
- :func:`format_review_status_line` — one-line log helper.
"""
from __future__ import annotations

import logging
import os
from typing import Any

from ..backtest.scheduler import run_daily_review
from .memory_agent import MemoryStore

logger = logging.getLogger(__name__)

_DISABLE_ENV = "ATA_DISABLE_AUTO_REVIEW"


def is_disabled() -> bool:
    """Return True when the user explicitly opted out of auto-review."""
    return os.environ.get(_DISABLE_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def pending_count(store: MemoryStore | None = None) -> int:
    """Count pending decision rows currently in the memory store.

    Cheap O(n) scan over the in-memory entries; no LLM, no I/O beyond the
    single JSONL read. Used to short-circuit the auto-review when the
    store has no work to do.
    """
    store = store or MemoryStore()
    if store._path is None or not store._path.exists():
        return 0
    try:
        entries = store.load()
    except Exception as exc:  # noqa: BLE001 — defensive, never break the caller
        logger.warning("Auto-review: failed to load memory store: %s", exc)
        return 0
    return sum(
        1
        for entry in entries
        if entry.get("kind") == "decision" and entry.get("pending")
    )


def should_run_post_analysis_review(store: MemoryStore | None = None) -> bool:
    """Decide whether to trigger the review pass after the current analysis."""
    if is_disabled():
        return False
    return pending_count(store) > 0


def run_post_analysis_review(
    *,
    price_file: str | None = None,
    as_of: str | None = None,
    store: MemoryStore | None = None,
) -> dict[str, Any]:
    """Resolve pending decisions and write the daily review summary.

    Designed to be called from analysis entry points (analyze_single,
    analyze_sector_etf_watchlist, etc.). Returns a small summary dict so
    callers can surface a one-liner without re-reading the report file.
    The function never raises — review failures must not break the user-
    facing analysis flow.
    """
    if is_disabled():
        return {"status": "skipped", "reason": f"env {_DISABLE_ENV} set"}

    pending = pending_count(store)
    if pending == 0:
        return {"status": "skipped", "reason": "no_pending_entries", "pending": 0}

    try:
        result = run_daily_review(
            price_file=price_file,
            as_of=as_of,
            store=store,
        )
        return {
            "status": "ok",
            "pending": pending,
            "resolved_count": result.resolved_count,
            "remaining_pending": result.pending_count,
            "summary_path": result.summary_path,
            "proposal_count": result.proposal_count,
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("Auto-review failed (non-fatal): %s", exc)
        return {"status": "error", "error": str(exc), "pending": pending}


def format_review_status_line(summary: dict[str, Any]) -> str:
    """Render a single line describing what the auto-review did (or didn't)."""
    status = summary.get("status")
    if status == "ok":
        return (
            f"[auto-review] resolved {summary.get('resolved_count', 0)} "
            f"pending decisions, {summary.get('remaining_pending', 0)} still "
            f"pending, wrote {summary.get('summary_path')}"
        )
    if status == "skipped":
        return f"[auto-review] skipped ({summary.get('reason', '?')})"
    if status == "error":
        return f"[auto-review] failed: {summary.get('error', '?')}"
    return f"[auto-review] unknown status: {summary}"
