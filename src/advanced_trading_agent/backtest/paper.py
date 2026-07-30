"""Paper-trading ledger for post-signal evaluation."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from ..core.atomic_write import atomic_write_jsonl
from ..execution import ExecutionMatcher, OrderIntent


@dataclass(frozen=True)
class PaperLedgerResult:
    """Summary of one ledger update."""

    recorded_count: int
    resolved_count: int
    summary: dict[str, Any]


class PaperTradingLedger:
    """JSONL ledger that records signals and resolves them against prices."""

    def __init__(self, path: str, matcher: ExecutionMatcher | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.matcher = matcher or ExecutionMatcher()

    def load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        rows: list[dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows

    def record_and_resolve(
        self,
        *,
        signals: pd.DataFrame | list[dict[str, Any]],
        prices: pd.DataFrame | list[dict[str, Any]],
        holding_days: int = 5,
    ) -> PaperLedgerResult:
        signals_df = pd.DataFrame(signals)
        prices_df = pd.DataFrame(prices)
        if signals_df.empty:
            return PaperLedgerResult(0, 0, {"trade_count": 0})

        prices_df = prices_df.copy()
        prices_df["trade_date"] = pd.to_datetime(prices_df["trade_date"])
        rows = self.load()
        recorded = 0
        resolved = 0

        for _, signal in signals_df.iterrows():
            code = str(signal.get("code", ""))
            code_prices = prices_df[prices_df["code"] == code].sort_values("trade_date").reset_index(drop=True)
            trade = _resolve_trade(signal, code_prices, holding_days, self.matcher)
            row = {
                "status": "resolved" if trade else "pending",
                "signal": signal.to_dict(),
                "trade": trade or {},
            }
            rows.append(row)
            recorded += 1
            if trade:
                resolved += 1

        atomic_write_jsonl(self.path, rows)
        trade_rows = [row["trade"] for row in rows if row.get("trade")]
        returns = [float(row.get("return", 0.0) or 0.0) for row in trade_rows]
        return PaperLedgerResult(
            recorded_count=recorded,
            resolved_count=resolved,
            summary={
                "trade_count": len(trade_rows),
                "win_rate": sum(1 for ret in returns if ret > 0) / len(returns) if returns else 0.0,
                "avg_return": sum(returns) / len(returns) if returns else 0.0,
            },
        )


def _resolve_trade(
    signal: pd.Series,
    prices: pd.DataFrame,
    holding_days: int,
    matcher: ExecutionMatcher | None = None,
) -> dict[str, Any] | None:
    if prices.empty:
        return None
    matcher = matcher or ExecutionMatcher()
    signal_date = pd.Timestamp(signal.get("signal_date"))
    future = prices[prices["trade_date"] > signal_date].reset_index(drop=True)
    if len(future) < holding_days:
        return None
    entry = future.iloc[0]
    exit_row = future.iloc[holding_days - 1]
    code = str(signal.get("code", ""))
    buy = matcher.match(
        OrderIntent(
            code=code,
            side="buy",
            trade_date=pd.Timestamp(entry["trade_date"]).date().isoformat(),
            notional=float(signal.get("notional", 100_000.0) or 100_000.0),
            price_field="open",
            security_type=signal.get("security_type"),
        ),
        entry,
    )
    if not buy.tradable or buy.price is None or buy.shares is None:
        return None
    sell = matcher.match(
        OrderIntent(
            code=code,
            side="sell",
            trade_date=pd.Timestamp(exit_row["trade_date"]).date().isoformat(),
            shares=buy.shares,
            price_field="close",
            security_type=buy.security_type,
        ),
        exit_row,
    )
    if not sell.tradable or sell.price is None:
        return None
    net_return = (sell.price - buy.price) / buy.price - (buy.cost_bps + sell.cost_bps) / 10000
    return {
        "code": code,
        "signal_date": signal_date.date().isoformat(),
        "entry_date": pd.Timestamp(entry["trade_date"]).date().isoformat(),
        "exit_date": pd.Timestamp(exit_row["trade_date"]).date().isoformat(),
        "entry_price": buy.price,
        "exit_price": sell.price,
        "entry_cost_bps": buy.cost_bps,
        "exit_cost_bps": sell.cost_bps,
        "cost_bps": buy.cost_bps + sell.cost_bps,
        "return": net_return,
        "alpha_source": signal.get("alpha_source", ""),
        "score": float(signal.get("score", 0.0) or 0.0),
    }
