"""Shared A-share / ETF execution matcher.

This module is intentionally small at the interface and strict in behavior:
backtests, paper trading and risk checks should all ask the same matcher whether
a buy/sell intent is executable instead of each path approximating execution on
its own.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field, model_validator


Side = Literal["buy", "sell"]
SecurityType = Literal["stock", "etf"]
ExecutionStatus = Literal["filled", "rejected"]


@dataclass(frozen=True)
class ExecutionPolicy:
    """Execution assumptions shared across backtest, paper ledger and risk.

    A-share specific rules added in Phase 0.2:

    * ``min_lot_stocks`` / ``min_lot_etfs`` enforce board-lot sizes. A-share
      stocks trade in 100-share board lots; some ETFs also trade in 100.
    * ``min_commission_cny`` floors the per-order commission to the brokerage
      minimum (5 CNY is the A-share retail norm).
    * ``enforce_t_plus_1`` is the upstream flag the broker uses to reject
      same-day sells of newly bought lots. The matcher itself doesn't gate it
      because the matcher's view is one snapshot per day.
    """

    min_amount_cny: float = 10_000_000
    min_volume: float = 1
    commission_bps: float = 3
    stamp_tax_bps: float = 10
    slippage_bps: float = 3
    etf_commission_bps: float = 3
    etf_stamp_tax_bps: float = 0
    etf_slippage_bps: float = 3
    max_order_participation: float = 0.10
    max_abs_etf_premium_discount_pct: float = 2.0
    # A-share specific (Phase 0.2). Defaults are the retail A-share norms; the
    # matcher enforces the integer-lot check only when these are > 0 so tests
    # that exercise partial fills or odd lots can opt out.
    min_lot_stocks: int = 100
    min_lot_etfs: int = 100
    min_commission_cny: float = 5.0
    enforce_t_plus_1: bool = True


class OrderIntent(BaseModel):
    """A requested execution before matching.

    Pydantic v2 model with strict input invariants:

    * ``code`` non-empty
    * ``side`` is buy or sell
    * ``shares`` / ``notional`` finite, non-negative, and **mutually exclusive**
    * ``price_field`` is open or close

    A bare intent with neither ``shares`` nor ``notional`` is rejected. Negative,
    NaN or infinite values raise ``ValidationError`` at construction time so the
    broker never has to guess how to silently clamp.
    """

    model_config = ConfigDict(
        # Keep frozen-like behaviour: callers can construct but not mutate.
        # Pydantic's ``frozen`` raises on attribute assignment, which matches
        # the previous ``@dataclass(frozen=True)`` contract for the happy path.
        frozen=True,
        extra="forbid",
        validate_assignment=False,
    )

    code: str = Field(min_length=1)
    side: Side
    trade_date: str | date | None = None
    shares: float | None = None
    notional: float | None = None
    price_field: Literal["open", "close"] = "open"
    security_type: SecurityType | None = None

    @model_validator(mode="after")
    def _validate(self) -> "OrderIntent":
        if self.shares is not None:
            if not math.isfinite(self.shares):
                raise ValueError(f"shares must be finite, got {self.shares}")
            if self.shares < 0:
                raise ValueError(f"shares must be non-negative, got {self.shares}")
        if self.notional is not None:
            if not math.isfinite(self.notional):
                raise ValueError(f"notional must be finite, got {self.notional}")
            if self.notional < 0:
                raise ValueError(f"notional must be non-negative, got {self.notional}")
        if self.shares is None and self.notional is None:
            raise ValueError("shares or notional required")
        if self.shares is not None and self.notional is not None:
            raise ValueError("shares and notional are mutually exclusive")
        return self


@dataclass(frozen=True)
class MarketSnapshot:
    """One-day market state used by the matcher."""

    code: str = ""
    trade_date: str | date | None = None
    open: float | None = None
    close: float | None = None
    volume: float | None = None
    amount: float | None = None
    is_limit_up: bool = False
    is_limit_down: bool = False
    is_suspended: bool = False
    is_st: bool = False
    is_delisting: bool = False
    premium_discount_pct: float | None = None
    status: str = ""
    name: str = ""
    security_type: SecurityType | None = None


@dataclass(frozen=True)
class ExecutionResult:
    """Outcome of matching one order intent against one market snapshot."""

    status: ExecutionStatus
    tradable: bool
    reason: str = ""
    code: str = ""
    side: Side = "buy"
    trade_date: str | date | None = None
    security_type: SecurityType = "stock"
    price: float | None = None
    shares: float | None = None
    notional: float | None = None
    commission_bps: float = 0
    stamp_tax_bps: float = 0
    slippage_bps: float = 0
    impact_bps: float = 0
    cost_bps: float = 0
    cost_amount: float = 0
    participation_rate: float | None = None


def infer_security_type(
    code: str, explicit: SecurityType | str | None = None
) -> SecurityType:
    """Infer stock vs ETF from explicit value or common A-share ETF prefixes."""

    if str(explicit or "").lower() in {"etf", "fund"}:
        return "etf"
    normalized = str(code or "").strip().upper()
    raw = normalized.split(".")[0]
    if raw.startswith(("15", "16", "51", "56", "58", "59")):
        return "etf"
    return "stock"


def is_a_share_listing(code: str) -> bool:
    """Return True for normal 6-digit A-share / ETF symbols.

    Unit tests and some internal fixtures use synthetic symbols like ``X``.
    Those should still exercise broker bookkeeping without inheriting
    China-market board-lot and minimum-commission rules.
    """
    normalized = str(code or "").strip().upper()
    raw = normalized.split(".")[0]
    suffix = normalized.split(".", 1)[1] if "." in normalized else ""
    return raw.isdigit() and len(raw) == 6 and suffix in {"", "SH", "SZ", "BJ"}


class ExecutionMatcher:
    """A-share/ETF matcher for daily bar simulations and risk checks."""

    def __init__(self, policy: ExecutionPolicy | None = None):
        self.policy = policy or ExecutionPolicy()

    def match(
        self, intent: OrderIntent, market: MarketSnapshot | Mapping[str, Any]
    ) -> ExecutionResult:
        """Match an order intent against a market snapshot."""

        snapshot = (
            market
            if isinstance(market, MarketSnapshot)
            else self.snapshot_from_mapping(market, code=intent.code)
        )
        code = intent.code or snapshot.code
        security_type = infer_security_type(
            code, intent.security_type or snapshot.security_type
        )
        price = self._execution_price(intent, snapshot)
        requested_notional = self._notional(intent, price)
        shares = self._resolved_shares(
            intent, price, requested_notional, code, security_type
        )
        # notional 路径: 实际成交金额 = 取整后股数 × 价格, 记账/费用与之对齐,
        # 避免 10000 元请求只成交 800 股却按 10000 扣现金.
        notional = requested_notional
        if intent.shares is None and shares is not None and price:
            notional = shares * price
        reason = self._reject_reason(
            intent, snapshot, price, security_type, shares=shares
        )
        participation_rate = self._participation_rate(intent, snapshot, price)

        if (
            not reason
            and participation_rate is not None
            and participation_rate > self.policy.max_order_participation
        ):
            reason = (
                f"订单金额/日成交额 {participation_rate:.1%} "
                f"> 上限 {self.policy.max_order_participation:.0%}"
            )

        if reason:
            return ExecutionResult(
                status="rejected",
                tradable=False,
                reason=reason,
                code=code,
                side=intent.side,
                trade_date=snapshot.trade_date or intent.trade_date,
                security_type=security_type,
                price=price,
                participation_rate=participation_rate,
            )

        commission_bps, stamp_tax_bps, slippage_bps = self._cost_components(
            intent.side, security_type
        )
        impact_bps = self._impact_bps(participation_rate)

        # A-share retail commission floor (5 CNY per order): commission_amount
        # = max(notional * commission_bps / 10_000, min_commission_cny).
        # Synthetic/non-A-share fixture symbols keep pure bps costs so broker
        # tests can isolate bookkeeping from exchange-specific constraints.
        if notional and notional > 0:
            commission_amount = notional * commission_bps / 10_000
            if is_a_share_listing(code):
                commission_amount = max(
                    commission_amount,
                    self.policy.min_commission_cny,
                )
            effective_commission_bps = commission_amount / notional * 10_000
        else:
            commission_amount = 0.0
            effective_commission_bps = commission_bps
        cost_amount = (
            commission_amount
            + (notional or 0) * (stamp_tax_bps + slippage_bps + impact_bps) / 10_000
        )
        cost_bps = effective_commission_bps + stamp_tax_bps + slippage_bps + impact_bps

        return ExecutionResult(
            status="filled",
            tradable=True,
            code=code,
            side=intent.side,
            trade_date=snapshot.trade_date or intent.trade_date,
            security_type=security_type,
            price=price,
            shares=shares,
            notional=notional,
            commission_bps=effective_commission_bps,
            stamp_tax_bps=stamp_tax_bps,
            slippage_bps=slippage_bps,
            impact_bps=impact_bps,
            cost_bps=cost_bps,
            cost_amount=cost_amount,
            participation_rate=participation_rate,
        )

    @staticmethod
    def snapshot_from_mapping(
        row: Mapping[str, Any], *, code: str = ""
    ) -> MarketSnapshot:
        """Build a snapshot from a pandas row/dict with mixed Chinese/English keys."""

        def first(*keys: str) -> Any:
            for key in keys:
                try:
                    value = row.get(key)  # type: ignore[attr-defined]
                except AttributeError:
                    value = None
                if value is not None:
                    return value
            return None

        name = str(first("name", "名称", "证券简称") or "")
        status = str(first("status", "交易状态", "状态") or "")
        return MarketSnapshot(
            code=str(first("code", "代码") or code or ""),
            trade_date=first("trade_date", "date", "日期"),
            open=_to_float(first("open", "开盘")),
            close=_to_float(first("close", "收盘", "latest_price", "最新价")),
            volume=_to_float(first("volume", "vol", "成交量")),
            amount=_to_float(first("amount", "turnover", "成交额")),
            is_limit_up=_to_bool(first("is_limit_up", "limit_up", "涨停")),
            is_limit_down=_to_bool(first("is_limit_down", "limit_down", "跌停")),
            is_suspended=_to_bool(first("is_suspended", "suspended", "停牌"))
            or "停牌" in status
            or "停牌" in name,
            is_st=_to_bool(first("is_st", "st")) or "ST" in name.upper(),
            is_delisting=_to_bool(first("is_delisting", "delisting", "退市"))
            or "退市" in name,
            premium_discount_pct=_to_float(
                first(
                    "premium_discount_pct",
                    "premium_discount",
                    "折溢价率",
                    "溢价率",
                    "折价率",
                )
            ),
            status=status,
            name=name,
            security_type=first("security_type", "asset_type"),
        )

    def trade_cost_bps(
        self, *, side: Side, security_type: SecurityType | str = "stock"
    ) -> float:
        """Return total explicit cost bps for a side without impact."""

        commission_bps, stamp_tax_bps, slippage_bps = self._cost_components(
            side, infer_security_type("", security_type)
        )
        return commission_bps + stamp_tax_bps + slippage_bps

    def _reject_reason(
        self,
        intent: OrderIntent,
        snapshot: MarketSnapshot,
        price: float | None,
        security_type: SecurityType,
        *,
        shares: float | None = None,
    ) -> str:
        if price is None or price <= 0:
            return "成交价缺失或非正"
        if snapshot.is_suspended:
            return "停牌不可成交"
        if intent.side == "buy" and snapshot.is_st:
            return "ST/*ST 不可买入"
        if intent.side == "buy" and snapshot.is_delisting:
            return "退市风险不可买入"
        if snapshot.is_limit_up and intent.side == "buy":
            return "涨停不可买"
        if snapshot.is_limit_down:
            return "跌停不可交易"
        # A-share board-lot rule. A 0-share intent is treated as a no-op
        # (skip the check) so callers that build sentinel "test" intents with
        # shares=0 don't trip the rule; only positive-but-sub-lot shares are
        # rejected as 碎股. Uses the *resolved* share count so notional intents
        # are validated too.
        code = intent.code or snapshot.code
        if shares is not None and shares > 0 and is_a_share_listing(code):
            min_lot = (
                self.policy.min_lot_etfs
                if security_type == "etf"
                else self.policy.min_lot_stocks
            )
            if min_lot > 0 and shares < min_lot:
                return f"碎股: 至少 {min_lot} {security_type}"
        if (
            shares is not None
            and shares == 0
            and intent.shares is None
            and is_a_share_listing(code)
        ):
            min_lot = (
                self.policy.min_lot_etfs
                if security_type == "etf"
                else self.policy.min_lot_stocks
            )
            if min_lot > 0:
                return f"碎股: 金额不足以买入一手 (至少 {min_lot} {security_type})"
        if snapshot.volume is None or snapshot.volume < self.policy.min_volume:
            return "成交量缺失或为零"
        if snapshot.amount is None or snapshot.amount < self.policy.min_amount_cny:
            return "成交额缺失或过低"
        if (
            security_type == "etf"
            and snapshot.premium_discount_pct is not None
            and abs(snapshot.premium_discount_pct)
            > self.policy.max_abs_etf_premium_discount_pct
        ):
            return (
                f"ETF 溢折价 {snapshot.premium_discount_pct:+.2f}% "
                f"超过阈值 {self.policy.max_abs_etf_premium_discount_pct:.2f}%"
            )
        return ""

    def _execution_price(
        self, intent: OrderIntent, snapshot: MarketSnapshot
    ) -> float | None:
        if intent.price_field == "close":
            return snapshot.close or snapshot.open
        return snapshot.open or snapshot.close

    def _cost_components(
        self, side: Side, security_type: SecurityType
    ) -> tuple[float, float, float]:
        if security_type == "etf":
            commission_bps = self.policy.etf_commission_bps
            stamp_tax_bps = self.policy.etf_stamp_tax_bps if side == "sell" else 0
            slippage_bps = self.policy.etf_slippage_bps
        else:
            commission_bps = self.policy.commission_bps
            stamp_tax_bps = self.policy.stamp_tax_bps if side == "sell" else 0
            slippage_bps = self.policy.slippage_bps
        return commission_bps, stamp_tax_bps, slippage_bps

    def _notional(self, intent: OrderIntent, price: float | None) -> float | None:
        # Pydantic has already validated shares/notional are finite and
        # non-negative, so we no longer silently clamp. Negative values
        # raise at OrderIntent construction; if we get here, both are >= 0.
        if intent.notional is not None:
            return float(intent.notional)
        if intent.shares is not None and price is not None:
            return float(intent.shares) * price
        return None

    def _resolved_shares(
        self,
        intent: OrderIntent,
        price: float | None,
        notional: float | None,
        code: str,
        security_type: SecurityType,
    ) -> float | None:
        """Resolve the executed share count.

        ``intent.shares`` is used verbatim. A notional intent is converted to
        whole shares and, for A-share listings, rounded *down* to a board lot
        (100-share multiple) so fractional / illegal quantities like 990.099 or
        150 shares never book. Returns ``None`` when there is no resolvable
        quantity.
        """
        if intent.shares is not None:
            return float(intent.shares)
        if notional is None or price is None or price <= 0:
            return None
        shares = int(notional / price)
        if is_a_share_listing(code):
            min_lot = (
                self.policy.min_lot_etfs
                if security_type == "etf"
                else self.policy.min_lot_stocks
            )
            if min_lot > 0:
                shares = (shares // min_lot) * min_lot
        return float(shares)

    def _participation_rate(
        self, intent: OrderIntent, snapshot: MarketSnapshot, price: float | None
    ) -> float | None:
        notional = self._notional(intent, price)
        if notional is None or snapshot.amount is None or snapshot.amount <= 0:
            return None
        return notional / snapshot.amount

    @staticmethod
    def _impact_bps(participation_rate: float | None) -> float:
        if participation_rate is None:
            return 0
        return max(0.0, participation_rate * 10_000 * 0.02)


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        if str(value).strip() == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    text = str(value).strip().lower()
    return text in {"1", "true", "yes", "y", "是", "停牌", "涨停", "跌停"}
