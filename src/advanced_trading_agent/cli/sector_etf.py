"""Subcommand: ``sector-etf`` — sector ETF scan / watchlist / single-sector analysis.

Three public entry points:

- :func:`scan_sector_etfs` — scan all sectors and map to tradable ETFs
- :func:`analyze_sector_etf` — run the full LangGraph sector ETF pipeline
- :func:`analyze_sector_etf_watchlist` — batch sector ETF observation pool

Caching behavior
----------------
All three write Markdown + JSON to ``results_dir/`` keyed by trade date.
Re-running for the same date returns the cached report unless ``force=True``.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from ..config import config
from ..core.atomic_write import atomic_write_json, atomic_write_text
from ..data_agent.trading_calendar import resolve_market_trade_date
from ._common import compact_exception

logger = logging.getLogger(__name__)


def scan_sector_etfs(
    trade_date: str | None = None,
    *,
    sector: str | None = None,
    top_n: int = 8,
    force: bool = False,
    refresh_cache: bool = False,
) -> str:
    """Scan sectors first and return JSON-first ETF watchlist candidates."""
    from ..data_agent.etf_watchlist import build_watchlist_report, render_watchlist_markdown
    from ..data_agent.sector_etf import SectorETFSelector

    trade_date = resolve_market_trade_date(trade_date)
    results_dir = Path(config.get("results_dir"))
    results_dir.mkdir(parents=True, exist_ok=True)
    suffix = sector.replace("/", "_") if sector else "all"
    report_path = results_dir / f"sector_etf_report_{trade_date}_{suffix}.md"
    json_path = results_dir / f"sector_etf_report_{trade_date}_{suffix}.json"

    if report_path.exists() and json_path.exists() and not force:
        return report_path.read_text(encoding="utf-8")

    selector = SectorETFSelector(top_sectors=top_n, auto_refresh_cache=refresh_cache)
    selection = selector.select_with_exclusions(
        trade_date,
        sector_query=sector,
        max_roundtable_sectors=top_n,
    )
    report = build_watchlist_report(
        trade_date=trade_date,
        candidates=selection.watchlist_payloads(),
        excluded=selection.excluded,
    )
    markdown = render_watchlist_markdown(report)
    atomic_write_text(report_path, markdown)
    atomic_write_json(json_path, report.model_dump(mode="json"))
    return markdown


def analyze_sector_etf(
    sector: str,
    trade_date: str | None = None,
    *,
    question: str | None = None,
    store_memory: bool = True,
    refresh_cache: bool = False,
) -> str:
    """Run the full LangGraph sector ETF pipeline."""
    from ..graph.sector_etf_workflow import SectorETFTradingSystem

    trade_date = resolve_market_trade_date(trade_date)
    _state, report = SectorETFTradingSystem(refresh_cache=refresh_cache).analyze(
        sector,
        question=question,
        trade_date=trade_date,
        store_memory=store_memory,
    )
    return report


def analyze_sector_etf_watchlist(
    trade_date: str | None = None,
    *,
    max_roundtable_sectors: int = 5,
    store_memory: bool = True,
    force: bool = False,
    json_output: bool = False,
    refresh_cache: bool = False,
) -> str:
    """Run the batch sector ETF observation-pool workflow with AutoGen roundtable."""
    from ..agents.memory_agent import MemoryStore
    from ..data_agent.etf_watchlist import build_watchlist_report, render_watchlist_markdown
    from ..data_agent.sector_etf import SectorETFSelector
    from ..roundtable.etf_watchlist_autogen import ETFWatchlistAutoGenRoundtable

    trade_date = resolve_market_trade_date(trade_date)
    results_dir = Path(config.get("results_dir"))
    results_dir.mkdir(parents=True, exist_ok=True)
    report_path = results_dir / f"sector_etf_watchlist_{trade_date}.md"
    json_path = results_dir / f"sector_etf_watchlist_{trade_date}.json"

    if report_path.exists() and json_path.exists() and not force:
        if json_output:
            return json.dumps(
                json.loads(json_path.read_text(encoding="utf-8")),
                ensure_ascii=False,
                indent=2,
            )
        return report_path.read_text(encoding="utf-8")

    started = time.perf_counter()
    selector = SectorETFSelector(
        top_sectors=max_roundtable_sectors,
        auto_refresh_cache=refresh_cache,
    )
    selection = selector.select_with_exclusions(
        trade_date,
        max_roundtable_sectors=max_roundtable_sectors,
    )
    select_seconds = time.perf_counter() - started

    roundtable_started = time.perf_counter()
    try:
        autogen_result = ETFWatchlistAutoGenRoundtable().run(
            trade_date=trade_date,
            candidates=selection.watchlist_payloads(),
            max_final_decisions=3,
        )
        roundtable_summary = autogen_result.to_summary_dict()
    except Exception as exc:
        logger.warning("AutoGen roundtable failed, falling back: %s", compact_exception(exc))
        roundtable_summary = {
            "provider": "deterministic_fallback",
            "mode": "no_roundtable",
            "autogen_requested": True,
            "fallback_reason": compact_exception(exc),
            "note": "AutoGen roundtable failed; sector selector scoring used as fallback.",
        }

    report = build_watchlist_report(
        trade_date=trade_date,
        candidates=selection.watchlist_payloads(),
        excluded=selection.excluded,
        roundtable_summary=roundtable_summary,
    )
    roundtable_seconds = time.perf_counter() - roundtable_started
    payload = report.model_dump(mode="json")
    payload["roundtable_summary"]["timings"] = {
        "select_and_process_seconds": round(select_seconds, 3),
        "autogen_roundtable_seconds": round(roundtable_seconds, 3),
        "total_pre_render_seconds": round(time.perf_counter() - started, 3),
    }
    markdown = render_watchlist_markdown(report)

    if store_memory:
        summary = ", ".join(
            f"{d.sector}:{d.status}:{d.primary_etf.code}"
            for d in report.decisions[:8]
        )
        MemoryStore().store_conversation(
            question="每日板块 ETF 观察池",
            answer=summary,
            trade_date=report.trade_date,
            target_type="sector_etf_watchlist",
            target="batch",
            evidence={
                "run_id": report.run_id,
                "decision_count": len(report.decisions),
                "excluded_count": len(report.excluded_sector_candidates),
            },
        )

    atomic_write_text(report_path, markdown)
    atomic_write_json(json_path, payload)
    return json.dumps(payload, ensure_ascii=False, indent=2) if json_output else markdown
