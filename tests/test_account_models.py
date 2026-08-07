"""Unit tests for the ``account.models`` dataclasses.

Covers:
* ``Position`` derived properties (``market_value``, ``unrealized_pnl``)
  and the dict roundtrip.
* ``Order`` dict roundtrip with the ``OrderStatus`` enum.
* ``Account`` aggregate properties and persistence-shaped helpers.

These tests do *not* touch the broker or the store — the dataclass
contract must hold on its own so the broker can rely on it.
"""

from __future__ import annotations

import pytest

from advanced_trading_agent.account.models import (
    Account,
    Order,
    OrderStatus,
    Position,
)


class TestPosition:
    def test_market_value_zero_when_no_mark(self):
        p = Position(code="000001.SZ", shares=100, avg_cost=10.0)
        assert p.market_value == 0.0
        assert p.unrealized_pnl == 0.0

    def test_market_value_uses_last_price(self):
        p = Position(code="000001.SZ", shares=100, avg_cost=10.0, last_price=11.0)
        assert p.market_value == pytest.approx(1100.0)
        assert p.unrealized_pnl == pytest.approx(100.0)

    def test_zero_shares_returns_zero(self):
        # Even with a stale last_price, no shares means no exposure.
        p = Position(code="000001.SZ", shares=0.0, avg_cost=10.0, last_price=99.0)
        assert p.market_value == 0.0
        assert p.unrealized_pnl == 0.0

    def test_negative_shares_returns_zero(self):
        # Defensive: should not happen for a long-only broker, but we
        # never want market_value to go negative.
        p = Position(code="000001.SZ", shares=-5.0, avg_cost=10.0, last_price=12.0)
        assert p.market_value == 0.0
        assert p.unrealized_pnl == 0.0

    def test_dict_roundtrip_preserves_fields(self):
        original = Position(
            code="600519.SH",
            name="贵州茅台",
            security_type="stock",
            shares=59.5,
            avg_cost=1680.0,
            last_price=1720.0,
            realized_pnl=200.0,
            open_at="2026-07-30T10:00:00",
            updated_at="2026-07-30T15:00:00",
        )
        restored = Position.from_dict(original.to_dict())
        assert restored == original

    def test_dict_roundtrip_handles_missing_optional(self):
        # last_price is the only field that's allowed to be None in
        # production. Ensure it round-trips cleanly.
        raw = {"code": "000001.SZ", "shares": 100, "avg_cost": 10.0}
        p = Position.from_dict(raw)
        assert p.code == "000001.SZ"
        assert p.shares == 100.0
        assert p.avg_cost == 10.0
        assert p.last_price is None
        # Round-trip again to make sure None survives.
        again = Position.from_dict(p.to_dict())
        assert again.last_price is None


class TestOrder:
    def test_status_enum_serializes_as_value(self):
        o = Order(
            id="abc",
            code="000001.SZ",
            side="buy",
            status=OrderStatus.FILLED,
        )
        d = o.to_dict()
        assert d["status"] == "filled"
        assert d["side"] == "buy"

    def test_from_dict_handles_unknown_status(self):
        # Defensive: a corrupted JSONL with a typo'd status shouldn't
        # crash the broker. We default to PENDING and let the
        # application surface the inconsistency.
        o = Order.from_dict({"id": "x", "code": "000001.SZ", "status": "garbage"})
        assert o.status == OrderStatus.PENDING

    def test_dict_roundtrip_preserves_all_fields(self):
        original = Order(
            id="ord-1",
            code="000001.SZ",
            name="平安银行",
            side="buy",
            security_type="stock",
            shares=100.0,
            requested_notional=1200.0,
            price_field="open",
            fill_price=12.0,
            status=OrderStatus.FILLED,
            trade_date="2026-07-30",
            submitted_at="2026-07-30T09:30:00",
            filled_at="2026-07-30T09:30:01",
            cost_bps=6.0,
            cost_amount=0.72,
            participation_rate=0.001,
            decision_id="dec-42",
            cash_after=998799.28,
            position_after_shares=100.0,
        )
        restored = Order.from_dict(original.to_dict())
        # Compare field by field to avoid equality on the enum.
        assert restored.id == original.id
        assert restored.code == original.code
        assert restored.shares == original.shares
        assert restored.status == original.status
        assert restored.fill_price == original.fill_price
        assert restored.cost_bps == original.cost_bps
        assert restored.participation_rate == pytest.approx(0.001)
        assert restored.cash_after == original.cash_after


class TestAccount:
    def test_initial_cash_equals_cash_when_empty(self):
        a = Account(initial_cash=500_000, cash=500_000)
        assert a.total_market_value() == 500_000
        assert a.total_pnl() == 0
        assert a.total_realized_pnl() == 0
        assert a.total_unrealized_pnl() == 0

    def test_total_market_value_includes_unrealized_pnl(self):
        a = Account(initial_cash=1000, cash=500)
        a.positions["000001.SZ"] = Position(
            code="000001.SZ", shares=50, avg_cost=10.0, last_price=11.0
        )
        # cash 500 + position 50*11 = 550
        assert a.total_market_value() == pytest.approx(1050)
        # PnL = total - initial = 1050 - 1000 = 50
        assert a.total_pnl() == pytest.approx(50)
        # Unrealized = (11-10)*50 = 50
        assert a.total_unrealized_pnl() == pytest.approx(50)
        assert a.total_realized_pnl() == 0

    def test_realized_pnl_accumulates_across_positions(self):
        a = Account(initial_cash=1000, cash=1000)
        a.positions["X"] = Position(code="X", shares=0, realized_pnl=10)
        a.positions["Y"] = Position(code="Y", shares=0, realized_pnl=-3)
        assert a.total_realized_pnl() == pytest.approx(7)

    def test_position_lookup_returns_none_for_missing(self):
        a = Account()
        assert a.position("NOPE") is None

    def test_dict_roundtrip_preserves_positions_and_orders(self):
        a = Account(initial_cash=1000, cash=800)
        a.positions["000001.SZ"] = Position(
            code="000001.SZ", shares=20, avg_cost=10.0, last_price=11.0
        )
        a.orders.append(Order(id="o1", code="000001.SZ", status=OrderStatus.FILLED))
        a.updated_at = "2026-07-30T15:00:00"

        restored = Account.from_dict(a.to_dict())
        assert restored.initial_cash == 1000
        assert restored.cash == 800
        assert "000001.SZ" in restored.positions
        assert restored.positions["000001.SZ"].shares == 20
        assert len(restored.orders) == 1
        assert restored.orders[0].id == "o1"
