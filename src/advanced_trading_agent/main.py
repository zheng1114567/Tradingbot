"""多智能体量化交易分析系统 — 入口薄壳 re-export.

.. deprecated:: 0.3.0
    CLI 入口 (``python -m advanced_trading_agent.main``) 与 REPL
    (``interactive_cli.py``) 已于 2026-07-31 删除 (见
    ``docs/research/launch-readiness-2026-07-31.md`` § 12)。所有用户场景请
    走 web console (``python -m advanced_trading_agent.web.console``)。

本模块保留下来只为向后兼容：

- :mod:`.web.console` 内部通过 ``advanced_trading_agent.main`` 拉业务函数
  作为服务层入口
- 测试套件 (``test_etf_watchlist.py`` / ``test_pipeline.py``) 习惯用
  ``import advanced_trading_agent.main as main_mod`` 然后调
  ``main_mod.analyze_sector_etf_watchlist(...)`` / ``main_mod.config``
- 老脚本可能 import ``_infer_sector_from_question`` / ``_compact_exception`` 等
  兼容符号

**所有业务函数实际定义在** :mod:`.core.cli_helpers` **和**
:mod:`.core._common` **。这里只做 re-export。**
"""

from __future__ import annotations

from .config import config  # noqa: F401  # re-exported for main_mod.config.update
from .core._common import compact_exception, get_llm, setup_logging
from .core.cli_helpers import (
    # analyze
    analyze_batch,
    analyze_from_bundle,
    analyze_single,
    run_full_data_analysis,
    # scan
    scan_and_analyze,
    # sector-etf
    analyze_sector_etf,
    analyze_sector_etf_watchlist,
    scan_sector_etfs,
    # ask
    _infer_sector_from_question,
    ask_llm,
    # review
    review_memory,
    # data
    data_source_health_report,
    refresh_etf_data_cache,
    refresh_local_cache,
    run_standalone_data_agent,
    # portfolio
    backtest_portfolio,
    # strategy
    audit_strategy_proposal,
    list_strategy_audit_queue,
)

__all__ = [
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
    "setup_logging",
    # config
    "config",
    # backward-compat (legacy module-level function)
    "_infer_sector_from_question",
    "_compact_exception",
]

# Legacy alias for tests/scripts that historically did
# ``from advanced_trading_agent.main import _compact_exception``. The actual
# symbol lives in :mod:`.core._common` now.
_compact_exception = compact_exception
