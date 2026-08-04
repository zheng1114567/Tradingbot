"""K线分析: 技术指标 (MACD/KDJ/RSI/BOLL) + 蜡烛图形态检测.

从日 OHLC 计算经典技术指标与常见蜡烛图形态, 供因子管线与 Agent 消费。
纯 pandas 实现, 无第三方 TA 库依赖 (项目约束: 不加重型依赖)。

- :func:`add_technical_indicators` — MACD / RSI(14) / KDJ(9,3,3) / BOLL(20,2)
- :func:`detect_candlestick_patterns` — 十字星/锤子/上吊/吞没/晨星/乌云盖顶/长影线
- :func:`kline_summary` — 紧凑文本摘要, 供 Agent prompt 注入

约定: 输入 DataFrame 必须含 open/high/low/close 列 (数值, 已清洗)。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

_INDICATOR_COLS = (
    "macd",
    "macd_signal",
    "macd_hist",
    "rsi_14",
    "kdj_k",
    "kdj_d",
    "kdj_j",
    "boll_upper",
    "boll_mid",
    "boll_lower",
)

_PATTERN_COLS = (
    "pattern_doji",
    "pattern_hammer",
    "pattern_hanging_man",
    "pattern_engulfing_bull",
    "pattern_engulfing_bear",
    "pattern_morning_star",
    "pattern_dark_cloud",
    "pattern_long_lower_shadow",
    "pattern_long_upper_shadow",
)


def _require_ohlc(df: pd.DataFrame) -> None:
    missing = [c for c in ("open", "high", "low", "close") if c not in df.columns]
    if missing:
        raise ValueError(f"K线分析需要 OHLC 列, 缺少: {missing}")


def add_technical_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """在 *df* 副本上追加 MACD/RSI/KDJ/BOLL 指标列。"""
    _require_ohlc(df)
    out = df.copy()
    close = pd.to_numeric(out["close"], errors="coerce")

    # MACD (12, 26, 9)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    signal = macd.ewm(span=9, adjust=False).mean()
    out["macd"] = macd
    out["macd_signal"] = signal
    out["macd_hist"] = macd - signal

    # RSI(14) — Wilder 平滑
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    avg_gain = gain.ewm(alpha=1 / 14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, adjust=False).mean()
    with np.errstate(divide="ignore", invalid="ignore"):
        rsi = 100 - 100 / (1 + avg_gain / avg_loss)
    # 纯涨无跌 → 100; 完全无波动 (0/0) → 50 中性
    rsi = rsi.where(avg_loss != 0, 100.0).fillna(50.0)
    out["rsi_14"] = rsi

    # KDJ (9, 3, 3)
    low_n = pd.to_numeric(out["low"], errors="coerce").rolling(9).min()
    high_n = pd.to_numeric(out["high"], errors="coerce").rolling(9).max()
    rsv = (close - low_n) / (high_n - low_n).replace(0, np.nan) * 100
    k = rsv.ewm(alpha=1 / 3, adjust=False).mean()
    d = k.ewm(alpha=1 / 3, adjust=False).mean()
    out["kdj_k"] = k
    out["kdj_d"] = d
    out["kdj_j"] = 3 * k - 2 * d

    # BOLL (20, 2)
    mid = close.rolling(20).mean()
    std = close.rolling(20).std()
    out["boll_mid"] = mid
    out["boll_upper"] = mid + 2 * std
    out["boll_lower"] = mid - 2 * std
    return out


def detect_candlestick_patterns(df: pd.DataFrame) -> pd.DataFrame:
    """在 *df* 副本上追加蜡烛图形态布尔列 (True = 当日该形态成立)。"""
    _require_ohlc(df)
    out = df.copy()
    o = pd.to_numeric(out["open"], errors="coerce")
    h = pd.to_numeric(out["high"], errors="coerce")
    lo = pd.to_numeric(out["low"], errors="coerce")
    c = pd.to_numeric(out["close"], errors="coerce")

    body = (c - o).abs()
    rng = (h - lo).replace(0, np.nan)
    body_pct = body / rng
    upper_shadow = h - pd.concat([o, c], axis=1).max(axis=1)
    lower_shadow = pd.concat([o, c], axis=1).min(axis=1) - lo
    up = c > o
    down = c < o

    out["pattern_doji"] = body_pct < 0.1
    long_body = body > 0
    out["pattern_long_lower_shadow"] = (lower_shadow >= 2 * body) & long_body
    out["pattern_long_upper_shadow"] = (upper_shadow >= 2 * body) & long_body

    prev_up = up.shift(1).fillna(False).astype(bool)  # 显式 bool, 防 ~ 变 -2
    hammer_shape = (lower_shadow >= 2 * body) & (upper_shadow <= body) & long_body
    out["pattern_hammer"] = hammer_shape & ~prev_up  # 下跌后
    out["pattern_hanging_man"] = hammer_shape & prev_up  # 上涨后

    prev_c = c.shift(1)
    prev_o = o.shift(1)
    prev_body = prev_c - prev_o
    cur_body = c - o
    out["pattern_engulfing_bull"] = (
        up
        & (prev_body < 0)
        & (cur_body.abs() >= prev_body.abs())
        & (c >= prev_c)
        & (o <= prev_o)
    )
    out["pattern_engulfing_bear"] = (
        down
        & (prev_body > 0)
        & (cur_body.abs() >= prev_body.abs())
        & (c <= prev_c)
        & (o >= prev_o)
    )

    # 早晨之星: 前2根阴, 前1根小实体(星), 当前阳且收在前2根中点上方
    prev2_c = c.shift(2)
    prev2_o = o.shift(2)
    prev2_down = prev2_c < prev2_o
    prev1_star = (body_pct.shift(1) < 0.3) & (c.shift(1) < o.shift(1))
    prev2_mid = (prev2_c + prev2_o) / 2
    out["pattern_morning_star"] = up & prev2_down & prev1_star & (c > prev2_mid)

    # 乌云盖顶: 前1根阳, 当前阴收在前1根中点下方
    prev_mid = (prev_c + prev_o) / 2
    out["pattern_dark_cloud"] = (
        down & prev_up.fillna(False) & (c < prev_mid) & (o > prev_mid)
    )

    return out


def kline_summary(df: pd.DataFrame, n: int = 5) -> str:
    """生成最近 *n* 根 K 线的紧凑摘要 (指标 + 形态), 供 Agent prompt 注入。

    输出形如::

        K线(最近5日): 2026-07-10 收10.5(+2.3%) MACD0.12/RSI62/KDJ(68,55,95)/BOLL10.8-10.2-9.6; 形态:锤子线
    """
    if df.empty:
        return "(无K线数据)"
    _require_ohlc(df)
    frame = add_technical_indicators(df)
    frame = detect_candlestick_patterns(frame)
    last = frame.tail(n)
    lines: list[str] = []
    for _, row in last.iterrows():
        ts = row.get("trade_date", row.get("date", row.name))
        close_v = _fmt(row.get("close"))
        pct = row.get("pct_chg", None)
        pct_s = (
            f"{pct:+.1f}%" if isinstance(pct, (int, float)) and pd.notna(pct) else ""
        )
        macd = _fmt(row.get("macd"))
        rsi = _fmt(row.get("rsi_14"))
        kdj = f"KDJ({_fmt(row.get('kdj_k'))},{_fmt(row.get('kdj_d'))},{_fmt(row.get('kdj_j'))})"
        boll = f"BOLL{_fmt(row.get('boll_upper'))}-{_fmt(row.get('boll_mid'))}-{_fmt(row.get('boll_lower'))}"
        patterns = [
            name.replace("pattern_", "")
            for name in _PATTERN_COLS
            if bool(row.get(name, False))
        ]
        pattern_s = ("; 形态:" + ",".join(patterns)) if patterns else ""
        lines.append(
            f"{ts} 收{close_v}{pct_s} MACD{macd}/RSI{rsi}/{kdj}/{boll}{pattern_s}"
        )
    if not lines:
        return "(无K线数据)"
    return "K线(" + str(n) + "日): " + " | ".join(lines)


def _fmt(value: Any, ndigits: int = 2) -> str:
    if value is None or (
        isinstance(value, float) and (np.isnan(value) or np.isinf(value))
    ):
        return "-"
    try:
        return f"{float(value):.{ndigits}f}"
    except (TypeError, ValueError):
        return str(value)
