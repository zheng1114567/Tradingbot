"""多智能体量化交易分析系统 — 入口薄壳。

.. deprecated:: 0.3.0
    CLI 入口与 REPL 已于 2026-07-31 删除。所有用户场景请走 web console
    (``python -m advanced_trading_agent.web.console``)。

2026-08-08: core/cli_helpers.py (死链) 已删, 本模块不再 re-export 业务函数;
仅保留 config 与通用工具 re-export 供少量历史测试引用。
"""

from __future__ import annotations

from .config import config  # noqa: F401  # re-exported for main_mod.config.update
from .core._common import compact_exception, get_llm, setup_logging  # noqa: F401

__all__ = [
    "compact_exception",
    "config",
    "get_llm",
    "setup_logging",
]


if __name__ == "__main__":
    # 向后兼容: python -m advanced_trading_agent.main → 启动 web console
    from .web.console import main as _web_main

    raise SystemExit(_web_main())
