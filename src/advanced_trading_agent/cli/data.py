"""Subcommand: ``data`` — data operations (cache refresh, health, standalone).

Public entry points:

- :func:`run_standalone_data_agent` — run DataAgent without the workflow
- :func:`refresh_local_cache` — refresh the daily cache
- :func:`refresh_etf_data_cache` — refresh ETF spot/daily caches
- :func:`data_source_health_report` — probe data sources
"""
from __future__ import annotations

import json
import logging
from datetime import date

from ..data_agent.trading_calendar import resolve_market_trade_date

logger = logging.getLogger(__name__)


def run_standalone_data_agent(
    ticker: str,
    *,
    trade_date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    output_dir: str | None = None,
    use_react_planner: bool = False,
    news_keyword: str | None = None,
    use_llm_news_filter: bool = True,
    use_llm_data_review: bool = False,
    fetch_news_full_text: bool = True,
) -> str:
    """Run data collection, cleaning, analysis, and layered persistence only."""
    from ..data_agent.data_agent import DataAgent, DataAgentRequest

    result = DataAgent(results_dir=output_dir).run(
        DataAgentRequest(
            ticker=ticker,
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date,
            output_dir=output_dir,
            use_react_planner=use_react_planner,
            news_keyword=news_keyword,
            use_llm_news_filter=use_llm_news_filter,
            use_llm_data_review=use_llm_data_review,
            fetch_news_full_text=fetch_news_full_text,
        )
    )
    return json.dumps(result.to_dict(), ensure_ascii=False, indent=2)


def refresh_local_cache(
    trade_date: str | None = None,
    *,
    output_dir: str | None = None,
    cache_days: int = 60,
    force_news: bool = False,
) -> str:
    """Refresh the daily cache without running the full agent workflow."""
    from ..data_agent.build_cache import build as build_local_cache

    requested_date = trade_date or str(date.today())
    effective_trade_date = resolve_market_trade_date(trade_date)
    cache_dir = build_local_cache(
        trade_date=effective_trade_date,
        output_dir=output_dir,
        days_back=cache_days,
        compute_signals=True,
        refresh_news=True,
        force_news=force_news,
    )
    payload = {
        "requested_date": requested_date,
        "effective_trade_date": effective_trade_date,
        "cache_dir": str(cache_dir),
        "cache_days": cache_days,
        "force_news": force_news,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def refresh_etf_data_cache(
    trade_date: str | None = None,
    *,
    etf_codes: list[str] | None = None,
    daily_limit: int = 20,
) -> str:
    """Refresh ETF spot/daily caches without running any agent workflow."""
    from ..data_agent.data_health import refresh_etf_cache

    payload = refresh_etf_cache(
        trade_date=trade_date,
        etf_codes=etf_codes,
        daily_limit=daily_limit,
    )
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


def data_source_health_report(trade_date: str | None = None) -> str:
    """Probe required data sources and return an auditable JSON health report."""
    from ..data_agent.data_health import run_data_source_health

    payload = run_data_source_health(trade_date=trade_date)
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)
