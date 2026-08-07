"""Tests for short_term_signals._momentum_accel.

Regression (2026-08-08): Series.pct_change 默认 fill_method='pad' 已弃用,
会抛 FutureWarning (pandas 未来版本移除)。改为显式 fill_method=None,
行为等价 (前导 NA 不 pad, 由 pd.isna 检查兜底)。
"""

from __future__ import annotations

import warnings

import pandas as pd

from advanced_trading_agent.data_agent.short_term_signals import (
    ShortTermSignalEngine,
)


def _make_engine() -> ShortTermSignalEngine:
    return ShortTermSignalEngine()


def _close_series(growth: float, n: int = 60) -> pd.DataFrame:
    """单调递增收盘价序列 (growth>1 表示上涨)."""
    base = pd.Series(100.0, index=range(n))
    for i in range(1, n):
        base.iloc[i] = base.iloc[i - 1] * growth
    return pd.DataFrame({"close": base})


def test_momentum_accel_bullish_does_not_raise():
    """上涨序列 → 返回信号, 且不抛 FutureWarning (pct_change fill_method)."""
    df = _close_series(1.01)
    with warnings.catch_warnings():
        warnings.simplefilter("error", FutureWarning)
        sig = _make_engine()._momentum_accel("600000.SH", df)
    assert sig is not None
    assert sig.direction in ("bullish", "bearish", "neutral")


def test_momentum_accel_returns_signal_without_warning():
    """下跌序列 → 返回信号, 不抛 FutureWarning (方向语义属策略逻辑, 不在本测试范围)."""
    df = _close_series(0.99)
    with warnings.catch_warnings():
        warnings.simplefilter("error", FutureWarning)
        sig = _make_engine()._momentum_accel("600000.SH", df)
    assert sig is not None
    assert sig.direction in ("bullish", "bearish", "neutral")


def test_momentum_accel_short_history_returns_none():
    """不足 25 根 K 线 → None (数据不足不硬判)."""
    df = _close_series(1.01, n=20)
    sig = _make_engine()._momentum_accel("600000.SH", df)
    assert sig is None
