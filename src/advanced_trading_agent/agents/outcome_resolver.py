"""Deterministic outcome resolver — Sprint 0 / ADR-0035 / T7.

对 ``MemoryStore.load_entries()`` 中 ``kind=='decision'`` 且 ``pending=true`` 的条目,
按 horizon ∈ {1,3,5,10} 读取 ``DailyStore``, 计算 raw_return / benchmark_return /
excess_return / max_drawdown / tradable。LLM reflection 留待 ADR-0035 后续 task;
本模块只做 deterministic 部分。

失败行为: 单条 pending 解析失败不阻塞其他条目; 记录 ``errors[]``。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from ..config import config
from ..core.atomic_write import atomic_write_jsonl
from .memory_agent import MemoryStore

logger = logging.getLogger(__name__)

DEFAULT_HORIZONS = (1, 3, 5, 10)
DEFAULT_BENCHMARK = "000300.SH"  # 沪深 300


def _coerce_date(s: Any) -> date | None:
    if isinstance(s, date):
        return s
    if isinstance(s, datetime):
        return s.date()
    if isinstance(s, str):
        try:
            return date.fromisoformat(s[:10])
        except ValueError:
            return None
    return None


def _next_trade_dates(start: date, count: int) -> list[date]:
    """简单日历：跳过周末；不感知 A 股节假日（与 data_agent/trading_calendar 解耦）。

    高级调用方应在 trade_date 已是交易日的前提下使用; resolver 不强制重排。
    """
    out: list[date] = []
    d = start
    while len(out) < count:
        d = d + timedelta(days=1)
        if d.weekday() < 5:  # Mon=0..Fri=4
            out.append(d)
    return out


@dataclass
class OutcomeRow:
    horizon: int
    target_trade_date: str | None
    raw_return: float | None
    benchmark_return: float | None
    excess_return: float | None
    max_drawdown: float | None
    tradable: bool
    unresolved_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class ResolverSummary:
    resolved: int = 0
    skipped_pending_unready: int = 0
    errors: list[str] = field(default_factory=list)


def _read_close(daily_store, ticker: str, on_date: date) -> float | None:
    """读取指定 ticker 在 on_date 当天的 close; 无数据返回 None。"""
    if daily_store is None:
        return None
    df = daily_store.read_range(ticker, start=on_date.isoformat(), end=on_date.isoformat())
    if df is None or df.empty:
        return None
    if "close" not in df.columns:
        return None
    val = df["close"].iloc[0]
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _read_window(daily_store, ticker: str, start: date, end: date) -> list[float]:
    if daily_store is None:
        return []
    df = daily_store.read_range(ticker, start=start.isoformat(), end=end.isoformat())
    if df is None or df.empty or "close" not in df.columns:
        return []
    return [float(v) for v in df["close"].tolist() if v is not None]


def _max_drawdown(prices: list[float]) -> float | None:
    if len(prices) < 2:
        return None
    peak = prices[0]
    max_dd = 0.0
    for p in prices:
        if p > peak:
            peak = p
        if peak > 0:
            dd = (p - peak) / peak
            if dd < max_dd:
                max_dd = dd
    return max_dd


def _resolve_one_pending(
    entry: dict[str, Any],
    *,
    daily_store,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
    benchmark: str = DEFAULT_BENCHMARK,
) -> dict[str, Any]:
    """对一条 pending decision 计算 outcome; 返回更新后的 entry 副本。"""
    decision_data = entry.get("decision_data", {}) or {}
    code = (
        entry.get("ticker")
        or decision_data.get("code")
        or decision_data.get("target")
        or ""
    )
    trade_date_str = entry.get("date") or decision_data.get("trade_date")
    start = _coerce_date(trade_date_str)
    if not start or not code:
        return {
            **entry,
            "outcome": {
                "unresolved_reason": "missing_trade_date_or_code",
                "resolved_at": datetime.now().isoformat(),
            },
            "pending": False,
            "updated_at": datetime.now().isoformat(),
        }

    base_close = _read_close(daily_store, code, start)
    if base_close is None:
        return {
            **entry,
            "outcome": {
                "unresolved_reason": "no_base_price",
                "trade_date": start.isoformat(),
                "code": code,
                "resolved_at": datetime.now().isoformat(),
            },
            "pending": False,
            "updated_at": datetime.now().isoformat(),
        }

    horizon_results: list[OutcomeRow] = []
    for h in horizons:
        target_dates = _next_trade_dates(start, h)
        target = target_dates[-1] if target_dates else None
        if not target:
            horizon_results.append(OutcomeRow(horizon=h, target_trade_date=None,
                                              raw_return=None, benchmark_return=None,
                                              excess_return=None, max_drawdown=None,
                                              tradable=False, unresolved_reason="no_target_date"))
            continue
        # raw return
        raw_close = _read_close(daily_store, code, target)
        if raw_close is None:
            horizon_results.append(OutcomeRow(horizon=h, target_trade_date=target.isoformat(),
                                              raw_return=None, benchmark_return=None,
                                              excess_return=None, max_drawdown=None,
                                              tradable=False, unresolved_reason="no_target_close"))
            continue
        # window for drawdown
        window = _read_window(daily_store, code, start, target)
        mdd = _max_drawdown(window)

        # benchmark
        bench_close = _read_close(daily_store, benchmark, target)
        if bench_close is None:
            excess = None
            bench_ret = None
        else:
            bench_base = _read_close(daily_store, benchmark, start)
            if bench_base is None or bench_base == 0:
                bench_ret = None
                excess = None
            else:
                bench_ret = (bench_close - bench_base) / bench_base if bench_base else None
                raw_ret = (raw_close - base_close) / base_close
                excess = raw_ret - bench_ret if bench_ret is not None else None

        raw_ret = (raw_close - base_close) / base_close if base_close else None
        tradable = raw_close > 0 and base_close > 0  # placeholder; 实际由 hard_risk 决定
        horizon_results.append(OutcomeRow(
            horizon=h,
            target_trade_date=target.isoformat(),
            raw_return=raw_ret,
            benchmark_return=bench_ret,
            excess_return=excess,
            max_drawdown=mdd,
            tradable=tradable,
        ))

    return {
        **entry,
        "outcome": {
            "horizons": [r.to_dict() for r in horizon_results],
            "resolved_at": datetime.now().isoformat(),
            "benchmark": benchmark,
        },
        "pending": False,
        "updated_at": datetime.now().isoformat(),
    }


def resolve_pending_outcomes(
    memory_store: MemoryStore,
    *,
    daily_store=None,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
    benchmark: str = DEFAULT_BENCHMARK,
) -> ResolverSummary:
    """扫描 memory_store 中所有 pending decision, 结算到 outcome; 写回 JSONL."""
    summary = ResolverSummary()
    if memory_store._path is None:
        summary.errors.append("memory_path_not_configured")
        return summary
    entries = memory_store.load_entries()
    updates: list[dict[str, Any]] = []
    for entry in entries:
        if entry.get("kind") != "decision" or not entry.get("pending"):
            continue
        try:
            updated = _resolve_one_pending(entry, daily_store=daily_store,
                                            horizons=horizons, benchmark=benchmark)
            updates.append(updated)
            summary.resolved += 1
        except Exception as exc:  # noqa: BLE001 - 不让单条失败阻塞其他条目
            summary.errors.append(f"{entry.get('ticker')}/{entry.get('date')}: {type(exc).__name__}: {exc}")
            logger.warning("resolve_pending_outcomes failed for %s: %s", entry.get("ticker"), exc)

    if updates:
        # 把更新后的 entries 与未动 entries 合并后重写
        updated_keys = {(e.get("kind"), e.get("date"), e.get("ticker")): e for e in updates}
        merged: list[dict[str, Any]] = []
        for e in entries:
            key = (e.get("kind"), e.get("date"), e.get("ticker"))
            merged.append(updated_keys.get(key, e))
        try:
            atomic_write_jsonl(memory_store._path, merged)
        except OSError as exc:
            summary.errors.append(f"write_failed: {exc}")
    return summary


__all__ = [
    "DEFAULT_HORIZONS",
    "DEFAULT_BENCHMARK",
    "ResolverSummary",
    "OutcomeRow",
    "resolve_pending_outcomes",
    "_resolve_one_pending",  # 测试用
]