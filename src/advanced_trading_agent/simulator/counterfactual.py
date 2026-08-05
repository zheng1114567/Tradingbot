"""
对照模拟器 — 「当时跟着钱盾会怎样」

功能:
- 输入: 用户实际持仓 (ticker + 数量 + 成本价) + 起始日期 + 结束日期
- 行为: 读 memory_agent JSONL 历史决策 + 每日收盘价, 模拟两种持仓
    - 实际: 持仓从起始日不变
    - 钱盾: 按钱盾 signal 调整持仓
        - RECOMMEND → 持仓 > 0 时保留; == 0 时买入 100 股
        - REJECT → 清仓
        - WATCH/NEUTRAL → 不动
- 输出: 每日 portfolio_value (实际 vs 钱盾) + summary (总收益 / 跑赢基准)

设计原则:
- 不接实盘, 不改持仓, 只读 memory + 拉 get_daily 历史价
- 现金余额: 实际不动用; 钱盾在买入/卖出时更新现金
- P&L = Σ(shares × close) + cash
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

from ..agents.memory_agent import MemoryStore
from ..data_agent.vendor_router import route_to_vendor

logger = logging.getLogger(__name__)


def _load_decision_history(start: str, end: str) -> dict[tuple[str, str], str]:
    """从 memory JSONL 读 [start, end] 区间内的决策.

    返回: {(ticker, date): decision_value}  -- e.g. {("000001.SZ", "2026-07-31"): "RECOMMEND"}
    """
    out: dict[tuple[str, str], str] = {}
    try:
        memory = MemoryStore()
        entries = memory.load()
    except Exception as exc:
        logger.warning("Memory load failed: %s", exc)
        return out
    for entry in entries:
        if entry.get("kind") != "decision":
            continue
        d = str(entry.get("date") or "")
        t = str(entry.get("ticker") or "")
        dec = str(entry.get("decision") or "")
        if not d or not t or not dec:
            continue
        if start <= d <= end:
            out[(t, d)] = dec
    return out


def _get_close_history(code: str, start: str, end: str) -> dict[str, float]:
    """从 vendor 拉 (code, start..end) 每日 close; 失败回退空 dict.

    返回: {date_iso: close_price}
    """
    out: dict[str, float] = {}
    try:
        trace: list[dict[str, Any]] = []
        result = route_to_vendor(
            "get_daily",
            code=code,
            start_date=start,
            end_date=end,
            _route_trace=trace,
        )
    except Exception as exc:
        logger.warning("get_daily failed for %s: %s", code, exc)
        return out
    if not isinstance(result, list):
        return out
    for row in result:
        d = str(row.get("date") or row.get("trade_date") or "")
        c = row.get("close")
        if not d or c is None:
            continue
        try:
            out[d] = float(c)
        except (TypeError, ValueError):
            continue
    return out


def _iter_dates(start: str, end: str) -> list[str]:
    """生成 [start, end] 闭区间日期列表 (含周末 — 周末 close 沿用前一交易日 close)."""
    s = date.fromisoformat(start)
    e = date.fromisoformat(end)
    if e < s:
        return []
    out: list[str] = []
    cur = s
    while cur <= e:
        out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _apply_qiandun_action(
    current_shares: int,
    decision: str | None,
    close: float,
    cash: float,
    *,
    unit_shares: int = 100,
) -> tuple[int, float, str]:
    """根据当日钱盾决策调整持仓.

    规则:
    - RECOMMEND + shares == 0 → 买入 unit_shares (现金足够时)
    - REJECT + shares > 0 → 清仓 (按 close 卖出全部)
    - WATCH/NEUTRAL/None → 不动

    返回: (new_shares, new_cash, action_label)
    """
    if decision is None:
        return current_shares, cash, "hold"
    # memory 存的是 DecisionType.value (中文 "推荐"/"拒绝"), 兼容英文字面量;
    # 之前只比英文 "RECOMMEND"/"REJECT", 生产里恒不匹配 → 钱盾永远不动.
    dec = str(decision).strip().upper()
    if dec in {"RECOMMEND", "推荐"}:
        if current_shares == 0 and cash >= close * unit_shares:
            return unit_shares, cash - close * unit_shares, "buy"
        return current_shares, cash, "hold"
    if dec in {"REJECT", "拒绝"}:
        if current_shares > 0:
            proceeds = current_shares * close
            return 0, cash + proceeds, "sell"
        return current_shares, cash, "hold"
    # WATCH / NEUTRAL / 其它
    return current_shares, cash, "hold"


def run_counterfactual(
    holdings: list[dict[str, Any]],
    start_date: str,
    end_date: str,
    *,
    unit_shares: int = 100,
) -> dict[str, Any]:
    """运行对照模拟.

    Args:
        holdings: [{code, shares, cost_basis}, ...]  -- 用户实际持仓快照
        start_date: 起始日 (YYYY-MM-DD)
        end_date: 结束日 (YYYY-MM-DD)
        unit_shares: 钱盾信号触发时, 每次买入的股数 (默认 100)

    Returns:
        {
            "dates": [date_iso, ...],
            "actual_curve": [portfolio_value, ...],
            "qiandun_curve": [portfolio_value, ...],
            "actions": [{date, code, action, decision, shares_after, cash_after}, ...],
            "summary": {
                "actual_final": float,
                "qiandun_final": float,
                "outperformance": float,  # qiandun - actual
                "outperformance_pct": float,  # (qiandun - actual) / |actual|
            }
        }
    """
    if not holdings or not start_date or not end_date or start_date > end_date:
        return {
            "dates": [],
            "actual_curve": [],
            "qiandun_curve": [],
            "actions": [],
            "summary": {
                "actual_final": 0.0,
                "qiandun_final": 0.0,
                "outperformance": 0.0,
                "outperformance_pct": 0.0,
            },
            "error": "invalid input",
        }

    # 1. 拉决策历史
    decision_history = _load_decision_history(start_date, end_date)
    if not decision_history:
        logger.info(
            "no decision history in [%s, %s]; 钱盾 = 持仓不动", start_date, end_date
        )

    # 2. 拉每个持仓标的的日线
    close_cache: dict[str, dict[str, float]] = {}
    for h in holdings:
        code = str(h.get("code") or "").strip()
        if not code:
            continue
        close_cache[code] = _get_close_history(code, start_date, end_date)

    # 3. 计算每日 portfolio value
    dates = _iter_dates(start_date, end_date)
    actual_curve: list[float] = []
    qiandun_curve: list[float] = []
    actions: list[dict[str, Any]] = []

    # 实际持仓: 全程不变, 用 daily close 估值
    # 钱盾持仓: 按每日决策调整, 现金余额跟着变
    actual_total_cost = sum(
        float(h.get("shares", 0)) * float(h.get("cost_basis", 0)) for h in holdings
    )
    qiandun_cash_start = 0.0
    qiandun_initial_buy = sum(
        float(h.get("shares", 0)) * float(h.get("cost_basis", 0)) for h in holdings
    )
    # 钱盾从同等现金 + 初始持仓开始 (这样能公平对比)
    qiandun_cash = qiandun_cash_start
    qiandun_shares: dict[str, int] = {
        str(h.get("code") or ""): int(h.get("shares", 0)) for h in holdings
    }

    last_known_close: dict[str, float] = {}
    for d in dates:
        actual_value = 0.0
        qiandun_value = 0.0
        for h in holdings:
            code = str(h.get("code") or "").strip()
            shares = int(h.get("shares", 0))
            if not code or shares <= 0:
                continue
            close = close_cache.get(code, {}).get(d)
            if close is None:
                # 周末/节假日: 沿用前一交易日 close
                close = last_known_close.get(code, float(h.get("cost_basis", 0)))
            else:
                last_known_close[code] = close
            # 实际持仓估值
            actual_value += shares * close
            # 钱盾持仓: 如果当日有决策, 先调整再估值
            decision = decision_history.get((code, d))
            new_shares, qiandun_cash, action_label = _apply_qiandun_action(
                qiandun_shares.get(code, 0),
                decision,
                close,
                qiandun_cash,
                unit_shares=unit_shares,
            )
            if new_shares != qiandun_shares.get(code, 0):
                qiandun_shares[code] = new_shares
                actions.append(
                    {
                        "date": d,
                        "code": code,
                        "action": action_label,
                        "decision": decision or "—",
                        "shares_after": new_shares,
                        "cash_after": round(qiandun_cash, 2),
                        "close": round(close, 4),
                    }
                )
            qiandun_value += new_shares * close
        # 加上现金
        qiandun_value += qiandun_cash
        actual_curve.append(round(actual_value, 2))
        qiandun_curve.append(round(qiandun_value, 2))

    # 4. 汇总
    actual_final = actual_curve[-1] if actual_curve else 0.0
    qiandun_final = qiandun_curve[-1] if qiandun_curve else 0.0
    outperformance = qiandun_final - actual_final
    outperformance_pct = (
        (outperformance / abs(actual_final) * 100.0) if actual_final else 0.0
    )

    return {
        "dates": dates,
        "actual_curve": actual_curve,
        "qiandun_curve": qiandun_curve,
        "actions": actions,
        "summary": {
            "actual_final": round(actual_final, 2),
            "qiandun_final": round(qiandun_final, 2),
            "outperformance": round(outperformance, 2),
            "outperformance_pct": round(outperformance_pct, 2),
            "decisions_used": len(decision_history),
            "actions_taken": len(actions),
            "holdings_count": len(holdings),
            "initial_buy": round(qiandun_initial_buy, 2),
            "actual_cost_basis": round(actual_total_cost, 2),
        },
    }
