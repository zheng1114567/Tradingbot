"""Subcommand: ``analyze`` — single ticker / batch / full-data analysis.

Three public entry points:

- :func:`analyze_single` — analyze one ticker (workflow only)
- :func:`analyze_batch` — analyze a list of tickers concurrently
- :func:`run_full_data_analysis` — DataAgent + workflow in one shot
- :func:`analyze_from_bundle` (private) — used by :mod:`.scan`
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from ..config import config
from ..core.atomic_write import atomic_write_text
from ..data_agent.trading_calendar import resolve_market_trade_date

if TYPE_CHECKING:
    from ..data_agent.scanner import ScanBundle

logger = logging.getLogger(__name__)


def analyze_single(
    ticker: str,
    trade_date: str | None = None,
    debug: bool = False,
    skip_backtest: bool = False,
) -> str:
    """Analyze a single ticker via the full LangGraph workflow.

    Args:
        ticker: stock code like ``"000001.SZ"``.
        trade_date: trade date, default today.
        debug: print debug info.
        skip_backtest: skip Backtest Agent.

    Returns:
        Markdown analysis report.
    """
    from ..graph.workflow import TradingSystem

    trade_date = resolve_market_trade_date(trade_date)
    logger.info("Analyzing %s on %s...", ticker, trade_date)

    system = TradingSystem(debug=debug)
    final_state, report = system.analyze(
        ticker,
        trade_date,
        skip_backtest=skip_backtest,
    )

    return report


def analyze_batch(
    tickers_file: str,
    debug: bool = False,
    max_workers: int = 4,
    skip_backtest: bool = False,
) -> list[str]:
    """Batch analyze a list of tickers concurrently.

    Args:
        tickers_file: file with one ticker per line.
        debug: print debug info.
        max_workers: max concurrent workers (default 4).
        skip_backtest: skip Backtest Agent.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    with open(tickers_file, "r", encoding="utf-8") as f:
        tickers = [line.strip() for line in f if line.strip()]

    results: list[tuple[int, str]] = []
    logger.info("Batch analyzing %d tickers (max_workers=%d)...", len(tickers), max_workers)

    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as executor:
        future_map = {
            executor.submit(
                analyze_single,
                ticker,
                debug=debug,
                skip_backtest=skip_backtest,
            ): (idx, ticker)
            for idx, ticker in enumerate(tickers)
        }
        for future in as_completed(future_map):
            idx, ticker = future_map[future]
            try:
                report = future.result()
                results.append((idx, report))
                logger.info("=== Done %s ===", ticker)
            except Exception as e:
                logger.error("Failed %s: %s", ticker, e)
                results.append((idx, f"# {ticker}\n\n**失败**: {e}"))

    reports = [report for _, report in sorted(results, key=lambda item: item[0])]

    from pathlib import Path
    summary_path = Path(config.get("results_dir")) / "batch_summary.md"
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(summary_path, "\n\n---\n\n".join(reports))
    logger.info("Batch summary saved to %s", summary_path)

    return reports


def run_full_data_analysis(
    ticker: str,
    *,
    trade_date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    output_dir: str | None = None,
    use_react_planner: bool = True,
    news_keyword: str | None = None,
    sector_keyword: str | None = None,
    use_llm_news_filter: bool = True,
    use_llm_data_review: bool = False,
    fetch_news_full_text: bool = True,
    skip_backtest: bool = False,
    lookback_days: int = 90,
    store_memory: bool = False,
    compact: bool = True,
) -> str:
    """采集数据并运行完整 LangGraph 分析工作流。"""
    import json

    from ..data_agent.cli import summarize_run
    from ..pipeline import run_full_analysis

    result = run_full_analysis(
        ticker=ticker,
        trade_date=trade_date,
        start_date=start_date,
        end_date=end_date,
        output_dir=output_dir,
        use_react_planner=use_react_planner,
        news_keyword=news_keyword,
        sector_keyword=sector_keyword,
        use_llm_news_filter=use_llm_news_filter,
        use_llm_data_review=use_llm_data_review,
        fetch_news_full_text=fetch_news_full_text,
        skip_backtest=skip_backtest,
        lookback_days=lookback_days,
    )
    payload = result.to_dict()
    output = summarize_run(payload) if compact else payload
    return json.dumps(output, ensure_ascii=False, indent=2, default=str)


def analyze_from_bundle(
    ticker: str,
    trade_date: str,
    bundle: "ScanBundle",
    debug: bool = False,
    skip_backtest: bool = False,
) -> str:
    """Run DataAgent with pre-collected data, then feed tier1/tier2 to TradingSystem.

    Used by :mod:`.scan` after the scanner has already collected raw data, so
    DataAgent only performs structured processing.
    """
    from ..data_agent.data_agent import DataAgent, DataAgentRequest
    from ..graph.workflow import TradingSystem

    da_result = DataAgent().run(
        DataAgentRequest(
            ticker=ticker,
            trade_date=trade_date,
            start_date=trade_date,
            end_date=trade_date,
            include_market=True,
            include_capital_flow=True,
            include_news=True,
            include_factors=True,
            include_risk=True,
            use_react_planner=False,
        ),
        scan_package=bundle.package_for_ticker(ticker),
    )

    payload = da_result.final_data.get("analysis", {}).get("agent_payload", {})
    tier1 = payload.get("tier1_data", {})
    tier2 = payload.get("tier2_data", {})

    system = TradingSystem(debug=debug)
    _, report = system.analyze(
        ticker,
        trade_date,
        tier1_data=tier1,
        tier2_data=tier2,
        skip_backtest=skip_backtest,
    )
    return report
