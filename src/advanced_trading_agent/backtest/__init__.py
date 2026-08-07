"""
回测包初始化 — 保留生产在用的 backtest/engine.py (单 ETF 回测, console 链路)。

2026-08-08: portfolio/review/scheduler/data_qa/metrics/paper/alpha/experiment
均为死链 (仅 cli_helpers/backtest_tools 引用, 二者已删), 已移除。
"""

from .engine import BacktestEngine, BacktestResult

__all__ = ["BacktestEngine", "BacktestResult"]
