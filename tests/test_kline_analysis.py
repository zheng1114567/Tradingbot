"""Tests for the K-line analysis module (technical indicators + patterns)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from advanced_trading_agent.data_agent.kline_analysis import (
    _INDICATOR_COLS,
    add_technical_indicators,
    detect_candlestick_patterns,
    kline_summary,
)


def test_technical_indicators_computed():
    dates = pd.date_range("2026-01-01", periods=40, freq="B")
    df = pd.DataFrame(
        {
            "trade_date": dates,
            "open": np.linspace(10.0, 12.0, 40),
            "high": np.linspace(10.5, 12.5, 40),
            "low": np.linspace(9.5, 11.5, 40),
            "close": np.linspace(10.2, 12.2, 40),
        }
    )
    out = add_technical_indicators(df)
    for col in _INDICATOR_COLS:
        assert col in out.columns
    rsi = out["rsi_14"].dropna()
    assert ((rsi >= 0) & (rsi <= 100)).all()
    boll = out.dropna(subset=["boll_upper", "boll_mid", "boll_lower"])
    assert (boll["boll_upper"] >= boll["boll_mid"]).all()
    assert (boll["boll_mid"] >= boll["boll_lower"]).all()
    # 上升趋势 → RSI 应偏强 (> 50 尾部)
    assert out["rsi_14"].dropna().iloc[-1] > 50


def test_candlestick_patterns():
    df = pd.DataFrame(
        {
            "open": [10.0, 10.0, 10.3, 10.8, 10.0],
            "high": [10.4, 10.1, 10.6, 10.9, 10.9],
            "low": [9.8, 9.7, 9.5, 10.2, 9.9],
            "close": [10.01, 9.7, 10.5, 10.2, 10.8],
        }
    )
    out = detect_candlestick_patterns(df)
    assert out.iloc[0]["pattern_doji"]  # 十字星 (实体极小)
    assert out.iloc[2]["pattern_hammer"]  # 下跌后长下影锤子线
    assert out.iloc[4]["pattern_engulfing_bull"]  # 阳包阴
    # 上涨后同形态 → 上吊线而非锤子 (第 3 根为阳线作前置)
    df2 = pd.DataFrame(
        {
            "open": [10.0, 10.0, 10.3, 10.0, 10.3],
            "high": [10.4, 10.1, 10.6, 10.5, 10.6],
            "low": [9.8, 9.7, 9.5, 9.8, 9.5],
            "close": [10.01, 9.7, 10.5, 10.2, 10.5],
        }
    )
    out2 = detect_candlestick_patterns(df2)
    assert out2.iloc[4]["pattern_hanging_man"]
    assert not out2.iloc[4]["pattern_hammer"]


def test_kline_summary_text():
    df = pd.DataFrame(
        {
            "trade_date": ["2026-07-08", "2026-07-09", "2026-07-10"],
            "open": [10.0, 10.2, 10.3],
            "high": [10.5, 10.6, 10.6],
            "low": [9.8, 10.0, 10.1],
            "close": [10.4, 10.4, 10.5],
            "pct_chg": [2.0, 0.0, 1.0],
        }
    )
    s = kline_summary(df, n=3)
    assert s.startswith("K线(")
    assert "收10.5" in s
    assert "MACD" in s
