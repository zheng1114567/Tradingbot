"""Subcommand: ``review`` — post-trade memory review.

Public entry point: :func:`review_memory`.
"""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from ..agents.memory_agent import MemoryStore
from ..backtest.review import ReviewEngine
from ..config import config
from ..core.atomic_write import atomic_write_text

logger = logging.getLogger(__name__)


def review_memory(
    price_file: str | None = None,
    as_of: str | None = None,
) -> str:
    """Resolve pending decisions and print alpha-source performance advice.

    Args:
        price_file: optional CSV with at least
            ``code/trade_date/open/close/volume/amount``. If omitted, only
            already-resolved entries are summarized.
        as_of: ISO date limiting which resolved entries are visible
            (point-in-time correctness).
    """
    store = MemoryStore()
    reviewer = ReviewEngine()

    if price_file:
        price_df = pd.read_csv(price_file)
        if "trade_date" in price_df.columns:
            price_df["trade_date"] = pd.to_datetime(price_df["trade_date"])

        def price_loader(ticker: str, signal_date: str):
            if "code" not in price_df.columns:
                return price_df
            return price_df[price_df["code"] == ticker].copy()

        reviewer.resolve_due(store, price_loader=price_loader, as_of=as_of)

    summary = reviewer.summarize_entries(store.load_entries())
    report = reviewer.format_summary(summary)
    review_path = Path(config.get("results_dir")) / "review_summary.md"
    review_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(review_path, report)
    return report
