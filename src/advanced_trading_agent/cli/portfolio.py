"""Subcommand: ``portfolio`` — observation-pool portfolio backtest.

Public entry point: :func:`backtest_portfolio`.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pandas as pd

from ..backtest.portfolio import ObservationPortfolioBacktester
from ..config import config
from ..core.atomic_write import atomic_write_text

logger = logging.getLogger(__name__)


def backtest_portfolio(signals_file: str, price_file: str) -> str:
    """Run observation-pool portfolio backtest from signal and price CSV files.

    Writes a Markdown summary to ``portfolio_backtest_summary.md`` and the
    full NAV / trade series to CSV next to it.
    """
    signals = pd.read_csv(signals_file)
    prices = pd.read_csv(price_file)
    result = ObservationPortfolioBacktester().run(signals, prices)
    lines = [
        "# 观察池组合回测",
        "",
        f"- 总收益: {result.summary.get('total_return', 0):+.2%}",
        f"- 最大回撤: {result.summary.get('max_drawdown', 0):.2%}",
        f"- 交易数: {result.summary.get('trade_count', 0)}",
        f"- 胜率: {result.summary.get('win_rate', 0):.1%}",
        f"- 单笔平均收益: {result.summary.get('avg_trade_return', 0):+.2%}",
    ]
    report = "\n".join(lines)
    results_dir = Path(config.get("results_dir"))
    results_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_text(results_dir / "portfolio_backtest_summary.md", report)
    result.nav.to_csv(results_dir / "portfolio_nav.csv", index=False)
    result.trades.to_csv(results_dir / "portfolio_trades.csv", index=False)
    return report
