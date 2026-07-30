"""多智能体量化交易分析系统 — 入口薄壳

历史背景
=========
本模块原本是 ~1000 行的单文件 CLI 入口 (含 20 个子函数 + 一个 ``main()``)。
为提升可维护性, 全部命令已拆分到 :mod:`advanced_trading_agent.cli` 子包,
按职责组织成 8 个 subcommand 模块。

本文件现在只做两件事:

1. **向后兼容导出** — 仍然从 ``advanced_trading_agent.main`` 暴露关键函数
   (例如 ``_infer_sector_from_question``) 供测试和老脚本使用。
2. **重导出 ``main``** — 保留 ``trading-agent = advanced_trading_agent.main:main``
   的 console-script 入口, 行为与新子命令完全一致。

新增功能请直接修改 :mod:`advanced_trading_agent.cli` 下的对应子模块。
"""
from __future__ import annotations

# Re-export for backward compatibility ---------------------------------------
# Tests and any third-party scripts that import from advanced_trading_agent.main
# should keep working. The CLI surface itself lives in advanced_trading_agent.cli.
from .cli._common import compact_exception, get_llm, setup_logging
from .cli.analyze import (
    analyze_batch,
    analyze_from_bundle,
    analyze_single,
    run_full_data_analysis,
)
from .cli.ask import _infer_sector_from_question, ask_llm
from .cli.data import (
    data_source_health_report,
    refresh_etf_data_cache,
    refresh_local_cache,
    run_standalone_data_agent,
)
from .cli.main import main
from .cli.portfolio import backtest_portfolio
from .cli.review import review_memory
from .cli.scan import scan_and_analyze
from .cli.sector_etf import (
    analyze_sector_etf,
    analyze_sector_etf_watchlist,
    scan_sector_etfs,
)
from .cli.strategy import audit_strategy_proposal, list_strategy_audit_queue

__all__ = [
    # CLI entry point
    "main",
    "setup_logging",
    # analyze
    "analyze_single",
    "analyze_batch",
    "analyze_from_bundle",
    "run_full_data_analysis",
    # scan
    "scan_and_analyze",
    # sector-etf
    "scan_sector_etfs",
    "analyze_sector_etf",
    "analyze_sector_etf_watchlist",
    # ask
    "ask_llm",
    # review
    "review_memory",
    # data
    "run_standalone_data_agent",
    "refresh_local_cache",
    "refresh_etf_data_cache",
    "data_source_health_report",
    # portfolio
    "backtest_portfolio",
    # strategy
    "list_strategy_audit_queue",
    "audit_strategy_proposal",
    # shared helpers
    "compact_exception",
    "get_llm",
    # backward-compat (legacy module-level function)
    "_infer_sector_from_question",
]

# Alias for tests that historically did ``from advanced_trading_agent.main
# import _compact_exception``. The actual symbol lives in cli._common now.
_compact_exception = compact_exception
