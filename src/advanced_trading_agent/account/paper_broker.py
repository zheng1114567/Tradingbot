"""Paper broker — applies ``OrderIntent`` against a market snapshot.

The broker is intentionally thin: it does not duplicate the matcher
logic, and it does not own any portfolio state. The ``Account`` is
owned by the caller and passed in for every submit; the broker only
mutates it through well-defined helpers so tests can drive the same
flow with a stub account.

Why not just call ``ExecutionMatcher`` directly from the workflow?
* The matcher is stateless and returns a result; the broker adds
  the *consequence* (cash debit, position update, realized PnL).
* Separating "is this tradable?" (matcher) from "do the bookkeeping"
  (broker) lets us re-use the matcher in backtests and risk checks
  without dragging an account with us.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any, Mapping

from pydantic import ValidationError

from ..execution.matcher import (
    ExecutionMatcher,
    ExecutionPolicy,
    MarketSnapshot,
    OrderIntent,
    infer_security_type,
)
from .models import Account, Order, OrderStatus, Position, SecurityType

logger = logging.getLogger(__name__)


class PaperBroker:
    """Stateless broker that updates an :class:`Account` in place.

    The class itself has no per-instance state beyond a default
    :class:`ExecutionPolicy`; everything observable lives on the
    account. We accept an explicit policy mostly for tests and to
    let the workflow pass per-ticker overrides (e.g. different
    impact thresholds for ETFs vs stocks) without instantiating a
    second broker.
    """

    def __init__(self, policy: ExecutionPolicy | None = None) -> None:
        self.policy = policy or ExecutionPolicy()
        self._matcher = ExecutionMatcher(self.policy)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def submit(
        self,
        account: Account,
        intent: OrderIntent | Mapping[str, Any],
        snapshot: MarketSnapshot | Mapping[str, Any],
        *,
        decision_id: str | None = None,
    ) -> Order:
        """Match ``intent`` against ``snapshot`` and commit to ``account``.

        On fill: cash is debited/credited (including commission, stamp
        tax, slippage and impact), the position is updated, and a new
        ``Order`` (status=FILLED) is appended to ``account.orders``.

        On reject: no cash/position change; an Order(status=REJECTED)
        is still appended so the audit trail captures the attempt.

        The snapshot may be either a :class:`MarketSnapshot` or any
        mapping compatible with ``ExecutionMatcher.snapshot_from_mapping``
        (DataFrame row, dict, etc.). Passing a mapping is the common
        case in the workflow because tier1/tier2 data lives in dicts.

        ``intent`` may be a :class:`OrderIntent` or any mapping that
        satisfies its Pydantic schema. The broker validates at entry so
        even callers that bypass the HTTP layer cannot smuggle a malformed
        intent past the matcher.
        """
        # Second-layer validation: even if the caller skipped the
        # ``OrderIntent(...)`` constructor (e.g. a dict from a JSON
        # payload), we still run Pydantic here. Failures become
        # REJECTED orders with ``invalid_intent: ...`` in the reason so
        # the audit trail records the attempt.
        order_id = uuid.uuid4().hex
        submitted_at = datetime.now().isoformat()
        if not isinstance(intent, OrderIntent):
            try:
                if hasattr(intent, "model_dump"):
                    payload = intent.model_dump()  # type: ignore[attr-defined]
                elif isinstance(intent, Mapping):
                    payload = dict(intent)
                else:
                    raise TypeError(f"unsupported intent type: {type(intent).__name__}")
                intent = OrderIntent(**payload)
            except (ValidationError, ValueError, TypeError) as exc:
                code = ""
                if isinstance(intent, Mapping):
                    code = str(intent.get("code", "") or "")
                order = Order(
                    id=order_id,
                    code=code,
                    side="buy",
                    submitted_at=submitted_at,
                    trade_date=str(getattr(snapshot, "trade_date", None) or ""),
                )
                order.status = OrderStatus.REJECTED
                order.rejection_reason = f"invalid_intent: {exc}"
                account.orders.append(order)
                account.updated_at = submitted_at
                logger.warning("broker rejected invalid intent: %s", exc)
                return order

        result = self._matcher.match(intent, snapshot)
        trade_date = str(
            getattr(snapshot, "trade_date", None) or intent.trade_date or ""
        )
        security_type: SecurityType = (
            "etf" if result.security_type == "etf" else "stock"
        )
        order = Order(
            id=order_id,
            code=intent.code,
            name=getattr(snapshot, "name", "") if hasattr(snapshot, "name") else "",
            side=intent.side,
            security_type=security_type,
            shares=float(result.shares or 0),
            requested_notional=intent.notional,
            price_field=intent.price_field,
            fill_price=result.price,
            trade_date=trade_date,
            submitted_at=submitted_at,
            decision_id=decision_id,
            participation_rate=result.participation_rate,
        )

        if result.status != "filled":
            order.status = OrderStatus.REJECTED
            order.rejection_reason = result.reason or "matcher rejected"
            account.orders.append(order)
            account.updated_at = submitted_at
            return order

        # Filled: update account.
        order.status = OrderStatus.FILLED
        order.filled_at = submitted_at
        order.cost_bps = float(result.cost_bps or 0)
        order.cost_amount = float(result.cost_amount or 0)

        if intent.side == "buy":
            self._apply_buy(account, order, result)
        else:
            self._apply_sell(account, order, result)

        account.orders.append(order)
        account.updated_at = submitted_at
        order.cash_after = account.cash
        order.position_after_shares = (
            account.positions[intent.code].shares
            if intent.code in account.positions
            else 0.0
        )
        return order

    def mark_to_market(
        self,
        account: Account,
        prices: Mapping[str, float],
        trade_date: str | None = None,
    ) -> None:
        """Update ``last_price`` for any held position whose code appears.

        Positions with no entry in ``prices`` keep their previous mark.
        The broker deliberately does not infer missing prices from
        fallback data sources — that responsibility belongs to the
        caller (so the workflow can decide which vendor to trust).
        """
        ts = datetime.now().isoformat()
        for code, pos in account.positions.items():
            if code in prices and prices[code] is not None:
                pos.last_price = float(prices[code])
                pos.updated_at = ts
        account.updated_at = ts
        if trade_date:
            # Stash for downstream PnL reports; not part of Order.
            setattr(account, "last_mark_date", trade_date)

    # ------------------------------------------------------------------
    # Account mutations
    # ------------------------------------------------------------------

    def _apply_buy(self, account: Account, order: Order, result: Any) -> None:
        """Debit cash (incl. cost) and add/replace the position."""
        notional = float(result.notional or 0)
        if notional <= 0 and order.shares and order.fill_price:
            notional = order.shares * order.fill_price
        cost = float(result.cost_amount or 0)
        cash_out = notional + cost
        if cash_out > account.cash:
            # Matcher's own liquidity check should have caught this; if
            # we get here the policy was permissive enough to let the
            # intent through. Be paranoid and convert to a reject so we
            # never go negative.
            order.status = OrderStatus.REJECTED
            order.rejection_reason = (
                f"insufficient cash: need {cash_out:.2f}, have {account.cash:.2f}"
            )
            order.cash_after = account.cash
            order.position_after_shares = (
                account.positions[order.code].shares
                if order.code in account.positions
                else 0.0
            )
            return
        account.cash -= cash_out

        existing = account.positions.get(order.code)
        if existing is None:
            account.positions[order.code] = Position(
                code=order.code,
                name=order.name,
                security_type=order.security_type,
                shares=order.shares,
                avg_cost=float(order.fill_price or 0),
                last_price=order.fill_price,
                open_at=order.submitted_at,
                last_buy_trade_date=order.trade_date,
                updated_at=order.submitted_at,
            )
        else:
            total_shares = existing.shares + order.shares
            if total_shares > 0:
                existing.avg_cost = (
                    (existing.avg_cost * existing.shares)
                    + (float(order.fill_price or 0) * order.shares)
                ) / total_shares
            existing.shares = total_shares
            existing.security_type = order.security_type
            existing.name = order.name or existing.name
            existing.last_price = order.fill_price
            existing.last_buy_trade_date = order.trade_date
            existing.updated_at = order.submitted_at

    def _apply_sell(self, account: Account, order: Order, result: Any) -> None:
        """Credit cash (net of cost), reduce/close the position, accrue PnL."""
        notional = float(result.notional or 0)
        if notional <= 0 and order.shares and order.fill_price:
            notional = order.shares * order.fill_price
        cost = float(result.cost_amount or 0)
        cash_in = notional - cost
        account.cash += cash_in

        existing = account.positions.get(order.code)
        if existing is None:
            # Short-selling is not supported. The matcher doesn't allow
            # it for retail A-share ETFs either; if we land here it
            # means the position record was lost (e.g. JSONL reset).
            # Close the order as a reject so the audit stays honest.
            account.cash -= cash_in  # give the cash back
            order.status = OrderStatus.REJECTED
            order.rejection_reason = f"no position to sell: {order.code}"
            order.cash_after = account.cash
            return
        if order.shares > existing.shares + 1e-9:
            account.cash -= cash_in
            order.status = OrderStatus.REJECTED
            order.rejection_reason = (
                f"oversell: trying to sell {order.shares} but only "
                f"{existing.shares} held"
            )
            order.cash_after = account.cash
            return

        # T+1: A 股当日买入的份额不可当日卖出 (ExecutionPolicy.enforce_t_plus_1).
        # 保守实现: 若持仓最近一次买入与本次卖出同交易日 → 拒单.
        # 混合批次 (昨买 + 今买) 会被整体拒, 宁严勿放 — 纸面账户不产生非法成交.
        if (
            self.policy.enforce_t_plus_1
            and order.trade_date
            and existing.last_buy_trade_date == order.trade_date
        ):
            account.cash -= cash_in
            order.status = OrderStatus.REJECTED
            order.rejection_reason = (
                f"T+1: {order.code} 当日买入不可当日卖出 "
                f"(last_buy={existing.last_buy_trade_date})"
            )
            order.cash_after = account.cash
            return

        fill_price = float(order.fill_price or 0)
        # Realized PnL = (fill - avg_cost) * sold shares. We credit
        # realized_pnl on the position; the cash is already booked
        # above (which is what the broker actually receives).
        existing.realized_pnl += (fill_price - existing.avg_cost) * order.shares
        existing.shares -= order.shares
        existing.last_price = fill_price
        existing.updated_at = order.submitted_at
        if existing.shares <= 1e-9:
            # Fully closed — drop the position so the next list call
            # is clean. We deliberately keep ``avg_cost`` zeroed.
            existing.shares = 0.0
            existing.avg_cost = 0.0
            del account.positions[order.code]


def build_intent(
    code: str,
    side: str,
    *,
    shares: float | None = None,
    notional: float | None = None,
    trade_date: str | None = None,
    price_field: str = "open",
    security_type: str | None = None,
) -> OrderIntent:
    """Convenience builder that fills in security_type from the code prefix.

    Mirrors :func:`execution.matcher.infer_security_type` so callers
    don't have to import both modules. ``security_type`` overrides the
    heuristic when supplied.
    """
    return OrderIntent(
        code=code,
        side=side,  # type: ignore[arg-type]
        shares=shares,
        notional=notional,
        trade_date=trade_date,
        price_field=price_field,
        security_type=infer_security_type(code, security_type)
        if security_type
        else None,
    )
