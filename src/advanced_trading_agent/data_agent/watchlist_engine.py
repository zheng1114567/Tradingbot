"""Unified product core for the daily sector ETF watchlist."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from ..agents.memory_agent import MemoryStore
from ..roundtable.etf_watchlist_runner import RoundtableFactory, run_watchlist_roundtable
from .etf_watchlist import (
    DailyETFWatchlistReport,
    ETFWatchlistLimits,
    build_watchlist_report,
    render_watchlist_markdown,
)
from .sector_etf import SectorETFSelector


@dataclass(frozen=True)
class WatchlistEngineResult:
    """Artifacts produced by the unified watchlist engine."""

    selection: Any
    selection_payload: dict[str, Any]
    report: DailyETFWatchlistReport
    payload: dict[str, Any]
    markdown: str
    timings: dict[str, float]


class WatchlistEngine:
    """Data-quality → factor rank → ETF map → AutoGen → report."""

    def __init__(
        self,
        *,
        selector: SectorETFSelector | None = None,
        memory_store: MemoryStore | None = None,
        limits: ETFWatchlistLimits | None = None,
        refresh_cache: bool = False,
        roundtable_factory: RoundtableFactory | None = None,
    ) -> None:
        self.limits = limits or ETFWatchlistLimits()
        self.selector = selector or SectorETFSelector(
            top_sectors=self.limits.max_roundtable_sectors,
            auto_refresh_cache=refresh_cache,
        )
        self.memory_store = memory_store or MemoryStore()
        self.roundtable_factory = roundtable_factory

    def run(
        self,
        *,
        trade_date: str,
        max_roundtable_sectors: int | None = None,
        store_memory: bool = True,
    ) -> WatchlistEngineResult:
        """Run the authoritative batch ETF watchlist path."""

        started = time.perf_counter()
        if self.roundtable_factory is None:
            from ..config import config
            from ..llm.client import require_llm_api_key

            require_llm_api_key(str(config.get("llm_provider", "qwen")))
        sector_limit = max_roundtable_sectors or self.limits.max_roundtable_sectors
        selection = self.selector.select_with_exclusions(
            trade_date,
            max_roundtable_sectors=sector_limit,
        )
        select_seconds = time.perf_counter() - started
        candidates = selection.watchlist_payloads()

        roundtable = run_watchlist_roundtable(
            trade_date=trade_date,
            candidates=candidates,
            limits=self.limits,
            roundtable_factory=self.roundtable_factory,
        )
        report = build_watchlist_report(
            trade_date=trade_date,
            candidates=candidates,
            excluded=list(getattr(selection, "excluded", []) or []),
            limits=self.limits,
            roundtable_summary=roundtable.summary,
        )

        timings = {
            "select_and_process_seconds": round(select_seconds, 3),
            **roundtable.timings,
        }
        timings["total_pre_render_seconds"] = round(sum(timings.values()), 3)
        payload = report.model_dump(mode="json")
        payload["roundtable_summary"]["timings"] = timings
        payload["roundtable_summary"]["engine_metadata"] = _engine_metadata(payload["roundtable_summary"])
        report = DailyETFWatchlistReport(**payload)
        markdown = render_watchlist_markdown(report)

        if store_memory:
            self._store_memory(report)

        return WatchlistEngineResult(
            selection=selection,
            selection_payload=_selection_payload(selection),
            report=report,
            payload=payload,
            markdown=markdown,
            timings=timings,
        )

    def _store_memory(self, report: DailyETFWatchlistReport) -> None:
        summary = ", ".join(
            f"{d.sector}:{d.status}:{d.primary_etf.code}"
            for d in report.decisions[:8]
        )
        self.memory_store.store_conversation(
            question="每日板块 ETF 观察池",
            answer=summary,
            trade_date=report.trade_date,
            target_type="sector_etf_watchlist",
            target="batch",
            evidence={
                "run_id": report.run_id,
                "decision_count": len(report.decisions),
                "excluded_count": len(report.excluded_sector_candidates),
                "roundtable_summary": report.roundtable_summary,
            },
        )


def _selection_payload(selection: Any) -> dict[str, Any]:
    if hasattr(selection, "to_dict"):
        payload = selection.to_dict()
        if isinstance(payload, dict):
            return payload
    candidates = selection.watchlist_payloads() if hasattr(selection, "watchlist_payloads") else []
    return {
        "trade_date": getattr(selection, "trade_date", ""),
        "candidates": [item.model_dump(mode="json") for item in candidates],
        "excluded": [
            item.model_dump(mode="json") if hasattr(item, "model_dump") else item
            for item in (getattr(selection, "excluded", []) or [])
        ],
    }


def _engine_metadata(roundtable_summary: dict[str, Any]) -> dict[str, Any]:
    timings = roundtable_summary.get("timings") or {}
    return {
        "provider": roundtable_summary.get("provider", ""),
        "mode": roundtable_summary.get("mode", ""),
        "roundtable_engine": roundtable_summary.get("roundtable_engine") or roundtable_summary.get("provider", ""),
        "autogen_requested": bool(roundtable_summary.get("autogen_requested", False)),
        "llm_provider": roundtable_summary.get("llm_provider", ""),
        "model": roundtable_summary.get("model", ""),
        "final_decisions_applied": bool(roundtable_summary.get("final_decisions_applied", False)),
        "backtest_used": bool(roundtable_summary.get("backtest_used", False)),
        "timings": timings,
    }
