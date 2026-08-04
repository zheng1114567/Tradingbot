"""Account / position / order data classes.

All money values are in CNY (¥) and all share counts are floats (A-share
board lots are 100, but ETFs trade in odd lots; we let the matcher
enforce the lot rule). The dataclasses are intentionally simple
(mutable ``field`` where convenient, ``to_dict`` / ``from_dict``
helpers) because they are serialized to JSONL for persistence and
JSON for the web API.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum
from typing import Any, Literal


Side = Literal["buy", "sell"]
SecurityType = Literal["stock", "etf"]


class OrderStatus(str, Enum):
    """Lifecycle states for a submitted paper order.

    * ``pending`` — accepted by the broker, not yet matched
    * ``filled`` — matched against a market snapshot, cash/position updated
    * ``rejected`` — broker rejected (suspended / ST / limit / illiquid)
    * ``cancelled`` — explicitly cancelled before fill
    """

    PENDING = "pending"
    FILLED = "filled"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


@dataclass
class Position:
    """A single held lot for one security.

    ``avg_cost`` is the volume-weighted average fill price for open
    shares only — when ``shares == 0`` the cost basis is reset to 0
    rather than leaving a stale value. ``last_price`` is the most
    recent mark used for unrealized PnL; it is updated by the
    broker on each ``mark_to_market`` call, never by the order
    matcher itself (so backtests can drive it from any data source).
    """

    code: str
    name: str = ""
    security_type: SecurityType = "stock"
    shares: float = 0.0
    avg_cost: float = 0.0
    last_price: float | None = None
    realized_pnl: float = 0.0
    open_at: str | None = None
    last_buy_trade_date: str = ""
    updated_at: str | None = None

    @property
    def market_value(self) -> float:
        """Notional value at ``last_price`` (0 if no mark yet)."""
        if self.last_price is None or self.shares <= 0:
            return 0.0
        return self.shares * self.last_price

    @property
    def unrealized_pnl(self) -> float:
        """Unrealized PnL at ``last_price``."""
        if self.last_price is None or self.shares <= 0:
            return 0.0
        return (self.last_price - self.avg_cost) * self.shares

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Position":
        return cls(
            code=str(raw.get("code", "")),
            name=str(raw.get("name", "")),
            security_type=raw.get("security_type", "stock"),
            shares=float(raw.get("shares", 0) or 0),
            avg_cost=float(raw.get("avg_cost", 0) or 0),
            last_price=raw.get("last_price"),
            realized_pnl=float(raw.get("realized_pnl", 0) or 0),
            open_at=raw.get("open_at"),
            last_buy_trade_date=str(raw.get("last_buy_trade_date", "") or ""),
            updated_at=raw.get("updated_at"),
        )


@dataclass
class Order:
    """A submitted paper order, fully-priced after the matcher runs.

    ``rejection_reason`` is only populated when ``status == REJECTED``.
    Cost fields are basis points * 10000 so they are independent of
    notional; ``cost_amount`` is the absolute CNY cost (commission
    + stamp + slippage + impact). ``decision_id`` is the optional
    workflow decision id that produced this order — it lets the
    audit trail join back from any order to the upstream agent
    reasoning.
    """

    id: str
    code: str
    name: str = ""
    side: Side = "buy"
    security_type: SecurityType = "stock"
    shares: float = 0.0
    requested_notional: float | None = None
    price_field: str = "open"
    fill_price: float | None = None
    status: OrderStatus = OrderStatus.PENDING
    rejection_reason: str = ""
    trade_date: str = ""
    submitted_at: str = ""
    filled_at: str | None = None
    cost_bps: float = 0.0
    cost_amount: float = 0.0
    participation_rate: float | None = None
    decision_id: str | None = None
    cash_after: float | None = None
    position_after_shares: float | None = None

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["status"] = (
            self.status.value if isinstance(self.status, OrderStatus) else self.status
        )
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Order":
        status_raw = raw.get("status", "pending")
        try:
            status = OrderStatus(status_raw)
        except ValueError:
            status = OrderStatus.PENDING
        return cls(
            id=str(raw.get("id", "")),
            code=str(raw.get("code", "")),
            name=str(raw.get("name", "")),
            side=raw.get("side", "buy"),
            security_type=raw.get("security_type", "stock"),
            shares=float(raw.get("shares", 0) or 0),
            requested_notional=raw.get("requested_notional"),
            price_field=raw.get("price_field", "open"),
            fill_price=raw.get("fill_price"),
            status=status,
            rejection_reason=str(raw.get("rejection_reason", "")),
            trade_date=str(raw.get("trade_date", "")),
            submitted_at=str(raw.get("submitted_at", "")),
            filled_at=raw.get("filled_at"),
            cost_bps=float(raw.get("cost_bps", 0) or 0),
            cost_amount=float(raw.get("cost_amount", 0) or 0),
            participation_rate=raw.get("participation_rate"),
            decision_id=raw.get("decision_id"),
            cash_after=raw.get("cash_after"),
            position_after_shares=raw.get("position_after_shares"),
        )


@dataclass
class Account:
    """A single paper-trading account.

    The account is *flat* by design: it has no leverage or margin
    fields, because the project does not yet ship a margin policy.
    ``initial_cash`` is captured at construction so PnL is always
    reportable as ``total_value - initial_cash``.

    ``positions`` is keyed by code for O(1) lookup; iteration order
    is not stable across calls (regular ``dict``), so any UI that
    needs a stable display should sort by code or by market value.
    """

    initial_cash: float = 1_000_000.0
    cash: float = 1_000_000.0
    positions: dict[str, Position] = field(default_factory=dict)
    orders: list[Order] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = ""

    def total_market_value(self) -> float:
        """Sum of ``cash + Σ position.market_value``."""
        return self.cash + sum(p.market_value for p in self.positions.values())

    def total_unrealized_pnl(self) -> float:
        return sum(p.unrealized_pnl for p in self.positions.values())

    def total_realized_pnl(self) -> float:
        return sum(p.realized_pnl for p in self.positions.values())

    def total_pnl(self) -> float:
        return self.total_market_value() - self.initial_cash

    def position(self, code: str) -> Position | None:
        return self.positions.get(code)

    def to_dict(self) -> dict[str, Any]:
        return {
            "initial_cash": self.initial_cash,
            "cash": self.cash,
            "positions": {code: p.to_dict() for code, p in self.positions.items()},
            "orders": [o.to_dict() for o in self.orders],
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Account":
        positions = {
            code: Position.from_dict(p)
            for code, p in (raw.get("positions") or {}).items()
        }
        orders = [Order.from_dict(o) for o in (raw.get("orders") or [])]
        return cls(
            initial_cash=float(raw.get("initial_cash", 1_000_000) or 0),
            cash=float(raw.get("cash", raw.get("initial_cash", 1_000_000)) or 0),
            positions=positions,
            orders=orders,
            created_at=str(raw.get("created_at", "")),
            updated_at=str(raw.get("updated_at", "")),
        )
