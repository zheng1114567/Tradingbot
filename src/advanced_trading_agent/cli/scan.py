"""Subcommand: ``scan`` — market hot-stock scan and deep analysis.

Single public entry point: :func:`scan_and_analyze`.

Behavior
--------
Uses ``MarketScanner.scan_and_collect()`` to fetch raw data for top
candidates in the same pass, eliminating redundant vendor calls when
DataAgent runs later. An LLM-generated market summary is included at
the top of the report. Results are cached by ``trade_date`` — re-running
the same date returns the cached report immediately unless ``force=True``.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ..config import config
from ..core.atomic_write import atomic_write_text
from ..data_agent.trading_calendar import resolve_market_trade_date
from .analyze import analyze_from_bundle

if TYPE_CHECKING:
    from ..data_agent.scanner import ScanBundle

logger = logging.getLogger(__name__)


def scan_and_analyze(
    top_n: int = 10,
    trade_date: str | None = None,
    debug: bool = False,
    skip_backtest: bool = False,
    force: bool = False,
    refresh_cache: bool = True,
) -> str:
    """Scan for hot stocks, collect data during scan, then analyze top candidates.

    Returns a consolidated Markdown report.
    """
    from pathlib import Path

    from ..data_agent.scanner import MarketScanner

    trade_date = resolve_market_trade_date(trade_date)
    results_dir = config.get("results_dir")
    results_dir.mkdir(parents=True, exist_ok=True)
    scan_path = results_dir / f"scan_report_{trade_date}.md"

    # Cache hit: return existing report for the same trade date
    if scan_path.exists() and not force:
        logger.info(
            "Scan report already exists for %s, returning cached. Use --force to re-scan.",
            trade_date,
        )
        return scan_path.read_text(encoding="utf-8")

    scanner = MarketScanner(top_sectors=5, top_n=top_n, auto_refresh_cache=refresh_cache)
    bundle = scanner.scan_and_collect(trade_date, top_n=top_n)

    if not bundle.results:
        return "# Market Scan\n\nNo hot stocks found."

    llm_summary = scanner.summarize_with_llm(bundle.results)

    lines = [
        "# 市场扫描与深度分析报告",
        "",
        f"**交易日期**: {trade_date}",
        "",
        "---",
        "",
        "## 市场综述 (AI)",
        "",
        llm_summary,
        "",
        "---",
        "",
        scanner.format_results(bundle.results),
        "",
        "---",
        "",
        f"## 逐标深度分析 (Top {min(len(bundle.results), top_n)})",
        "",
    ]

    for i, r in enumerate(bundle.results[:top_n], 1):
        logger.info("Analyzing %d/%d: %s %s", i, len(bundle.results[:top_n]), r.ticker, r.name)
        lines.append(f"### {i}. {r.ticker} {r.name} (score: {r.score:.1f})")
        lines.append(f"*{r.reason}*")
        lines.append("")
        try:
            report = analyze_from_bundle(
                r.ticker,
                trade_date,
                bundle,
                debug=debug,
                skip_backtest=skip_backtest,
            )
            lines.append(report)
        except Exception as exc:
            logger.error("Analysis failed for %s: %s", r.ticker, exc)
            lines.append(f"**Analysis failed**: {exc}")
        lines.append("")
        lines.append("---")
        lines.append("")

    report = "\n".join(lines)
    atomic_write_text(scan_path, report)
    logger.info("Scan report saved to %s", scan_path)

    return report
