"""Command-line interface for advanced_trading_agent.

This package splits the historical ``main.py`` into focused subcommand modules.
The top-level :mod:`advanced_trading_agent.main` is a thin shim that re-exports
``main()`` for backward compatibility (preserves the
``trading-agent = "advanced_trading_agent.main:main"`` entry point).

Subcommand layout
-----------------
- :mod:`.analyze`   — single ticker / batch / full-analysis
- :mod:`.scan`      — market hot-stock scan
- :mod:`.sector_etf`— sector ETF scan / watchlist / single sector analysis
- :mod:`.ask`       — natural-language Q&A
- :mod:`.review`    — post-trade memory review
- :mod:`.data`      — cache refresh / data health / standalone DataAgent
- :mod:`.portfolio` — observation-pool portfolio backtest
- :mod:`.strategy`  — strategy audit queue + approve/reject
- :mod:`._common`   — shared helpers (logger init, date resolve, exception scrubbing)
"""
from __future__ import annotations

from ._common import setup_logging
from .main import main

__all__ = ["main", "setup_logging"]
