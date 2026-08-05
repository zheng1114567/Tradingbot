"""Unit tests for ``account.paper_broker.PaperBroker``.

The broker sits between the matcher and the account. We verify the
mutations it produces (cash debit/credit, position add/reduce, realized
PnL, cost accounting) and the rejection paths the matcher can return.
"""

from __future__ import annotations

import pytest

from advanced_trading_agent.account.models import (
    Account,
    OrderStatus,
)
from advanced_trading_agent.account.paper_broker import PaperBroker, build_intent
from advanced_trading_agent.execution.matcher import (
    MarketSnapshot,
    OrderIntent,
)


def _snapshot(
    code: str = "000001.SZ",
    *,
    trade_date: str = "2026-07-30",
    open: float | None = 12.0,
    close: float | None = 12.1,
    volume: float = 80_000_000,
    amount: float = 1_000_000_000,
    is_limit_up: bool = False,
    is_limit_down: bool = False,
    is_suspended: bool = False,
    name: str = "平安银行",
) -> MarketSnapshot:
    return MarketSnapshot(
        code=code,
        trade_date=trade_date,
        open=open,
        close=close,
        volume=volume,
        amount=amount,
        is_limit_up=is_limit_up,
        is_limit_down=is_limit_down,
        is_suspended=is_suspended,
        name=name,
    )


class TestBuy:
    def test_buy_debits_cash_and_opens_position(self):
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        intent = build_intent(
            "000001.SZ", "buy", notional=100_000, trade_date="2026-07-30"
        )
        order = broker.submit(account, intent, _snapshot(), decision_id="d-1")

        assert order.status == OrderStatus.FILLED
        assert order.shares > 0
        # Cost + notional both come out of cash.
        # notional 取整到一手 (100 股): 100000/12=8333 → 8300 股 = 99,600 元,
        # 不超过请求金额 (修复前会入账 8333.33 股这类 A 股不存在的零碎).
        assert account.cash < 1_000_000 - 99_600 + 1  # tolerance for cost
        pos = account.positions["000001.SZ"]
        assert pos.shares == pytest.approx(order.shares)
        assert pos.avg_cost == pytest.approx(12.0)
        assert pos.last_price == 12.0

    def test_buy_records_decision_id_and_cash_after(self):
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        intent = build_intent("000001.SZ", "buy", notional=50_000)
        order = broker.submit(account, intent, _snapshot(), decision_id="d-99")
        assert order.decision_id == "d-99"
        assert order.cash_after == pytest.approx(account.cash)

    def test_buy_uses_volume_weighted_avg_cost_on_top_up(self):
        # First buy 100 shares @ 10.0, then 100 shares @ 12.0 → avg = 11.0
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        broker.submit(
            account,
            OrderIntent(code="X", side="buy", shares=100, price_field="open"),
            _snapshot(code="X", open=10.0),
        )
        broker.submit(
            account,
            OrderIntent(code="X", side="buy", shares=100, price_field="open"),
            _snapshot(code="X", open=12.0),
        )
        assert account.positions["X"].shares == pytest.approx(200)
        assert account.positions["X"].avg_cost == pytest.approx(11.0)

    def test_buy_rejected_for_insufficient_cash(self):
        # The matcher's liquidity check is by amount; if the account
        # has less cash than the intent, we still re-check at the
        # broker layer so a permissive policy never goes negative.
        account = Account(initial_cash=100, cash=100)
        broker = PaperBroker()
        intent = OrderIntent(
            code="000001.SZ", side="buy", notional=50_000, price_field="open"
        )
        order = broker.submit(account, intent, _snapshot())
        assert order.status == OrderStatus.REJECTED
        assert "insufficient cash" in order.rejection_reason
        # Cash untouched on reject.
        assert account.cash == 100
        # No position opened.
        assert "000001.SZ" not in account.positions


class TestSell:
    def test_sell_credits_cash_and_reduces_position(self):
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        # Open with a 100-share buy at 10.0
        open_order = broker.submit(
            account,
            OrderIntent(code="000001.SZ", side="buy", shares=100, price_field="open"),
            _snapshot(open=10.0),
        )
        cash_after_open = account.cash
        # Sell the lot at 12.0 on the NEXT trading day (A 股 T+1)
        sell_order = broker.submit(
            account,
            OrderIntent(
                code="000001.SZ",
                side="sell",
                shares=open_order.shares,
                price_field="open",
            ),
            _snapshot(open=12.0, trade_date="2026-07-31"),
        )
        assert sell_order.status == OrderStatus.FILLED
        # We sold at 12.0 so gross proceeds = 12 * 100 = 1200.
        # Cash grew by exactly (sell proceeds - sell cost) since the
        # buy leg is already in cash_after_open.
        assert account.cash == pytest.approx(
            cash_after_open + 1200 - sell_order.cost_amount
        )
        # Position closed.
        assert "000001.SZ" not in account.positions

    def test_sell_realized_pnl_uses_avg_cost(self):
        # Buy 100 @ 10, sell 100 @ 12 → realized = 200, regardless of cost
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        broker.submit(
            account,
            OrderIntent(code="X", side="buy", shares=100, price_field="open"),
            _snapshot(code="X", open=10.0),
        )
        broker.submit(
            account,
            OrderIntent(code="X", side="sell", shares=100, price_field="open"),
            _snapshot(code="X", open=12.0, trade_date="2026-07-31"),
        )
        # Position should be fully closed. The realized PnL is the
        # sum of the position's recorded realized_pnl, which the
        # broker zeros out by removing the position from the dict.
        # What we can still check: cash grew by 200 minus costs.
        # Buy cost = (3 bps commission + 3 bps slippage) of 1000 = 0.6
        # Sell cost = (3 + 10 + 3) of 1200 = 1.92
        # Net cash delta ≈ 200 - 0.6 - 1.92 = 197.48
        # initial_cash was 1_000_000, final cash = 1_000_000 + 200 - 2.52 ≈ 1_000_197.48
        assert account.cash == pytest.approx(1_000_000 + 200 - 2.52, abs=0.5)

    def test_partial_sell_keeps_position_with_lower_shares(self):
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        broker.submit(
            account,
            OrderIntent(code="X", side="buy", shares=100, price_field="open"),
            _snapshot(code="X", open=10.0),
        )
        broker.submit(
            account,
            OrderIntent(code="X", side="sell", shares=40, price_field="open"),
            _snapshot(code="X", open=11.0, trade_date="2026-07-31"),
        )
        # Position still exists with 60 shares, realized PnL = 40
        pos = account.positions.get("X")
        assert pos is not None
        assert pos.shares == pytest.approx(60)
        assert pos.realized_pnl == pytest.approx(40.0)

    def test_oversell_rejected(self):
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        broker.submit(
            account,
            OrderIntent(code="X", side="buy", shares=10, price_field="open"),
            _snapshot(code="X", open=10.0),
        )
        order = broker.submit(
            account,
            OrderIntent(code="X", side="sell", shares=999, price_field="open"),
            _snapshot(code="X", open=11.0),
        )
        assert order.status == OrderStatus.REJECTED
        assert "oversell" in order.rejection_reason
        # Position unchanged.
        assert account.positions["X"].shares == pytest.approx(10)

    def test_sell_with_no_position_rejected(self):
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        order = broker.submit(
            account,
            OrderIntent(code="GHOST", side="sell", shares=10, price_field="open"),
            _snapshot(code="GHOST", open=10.0),
        )
        assert order.status == OrderStatus.REJECTED
        assert "no position" in order.rejection_reason


class TestRejectionPaths:
    def test_limit_up_rejects_buy(self):
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        order = broker.submit(
            account,
            OrderIntent(
                code="000001.SZ", side="buy", notional=10_000, price_field="open"
            ),
            _snapshot(is_limit_up=True),
        )
        assert order.status == OrderStatus.REJECTED
        assert "涨停" in order.rejection_reason

    def test_limit_down_rejects_any_trade(self):
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        order = broker.submit(
            account,
            OrderIntent(code="000001.SZ", side="sell", shares=10, price_field="open"),
            _snapshot(is_limit_down=True),
        )
        assert order.status == OrderStatus.REJECTED
        assert "跌停" in order.rejection_reason

    def test_suspended_rejects(self):
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        order = broker.submit(
            account,
            OrderIntent(
                code="000001.SZ", side="buy", notional=10_000, price_field="open"
            ),
            _snapshot(is_suspended=True),
        )
        assert order.status == OrderStatus.REJECTED
        assert "停牌" in order.rejection_reason


class TestMarkToMarket:
    def test_mark_to_market_updates_last_price(self):
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        broker.submit(
            account,
            OrderIntent(code="X", side="buy", shares=100, price_field="open"),
            _snapshot(code="X", open=10.0),
        )
        # Mark to 12.0
        broker.mark_to_market(account, {"X": 12.0}, trade_date="2026-07-31")
        pos = account.positions["X"]
        assert pos.last_price == 12.0
        # Unrealized PnL reflects the new mark
        assert pos.unrealized_pnl == pytest.approx(200.0)

    def test_mark_to_market_skips_missing_codes(self):
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        broker.submit(
            account,
            OrderIntent(code="X", side="buy", shares=100, price_field="open"),
            _snapshot(code="X", open=10.0),
        )
        previous = account.positions["X"].last_price
        broker.mark_to_market(account, {"OTHER": 99.0})
        assert account.positions["X"].last_price == previous


class TestBuildIntent:
    def test_etf_prefix_routed_correctly(self):
        # When security_type is omitted the intent is left to the
        # matcher to infer — what we test here is the helper's
        # callability, not the matcher's prefix table.
        intent = build_intent("510500.SH", "buy", notional=1000)
        assert intent.code == "510500.SH"
        assert intent.side == "buy"
        # security_type is None when not supplied; matcher will
        # infer it from the prefix in infer_security_type.
        assert intent.security_type is None

    def test_explicit_etf_security_type_upgrades(self):
        # Passing security_type explicitly routes the intent through
        # the matcher's infer helper. "etf" is honored as-is.
        intent = build_intent("510500.SH", "buy", notional=1000, security_type="etf")
        assert intent.security_type == "etf"

    def test_passes_through_optional_fields(self):
        intent = build_intent(
            "000001.SZ",
            "sell",
            shares=100,
            trade_date="2026-07-30",
            price_field="close",
        )
        assert intent.shares == 100
        assert intent.trade_date == "2026-07-30"
        assert intent.price_field == "close"


class TestTPlusOne:
    def test_same_day_sell_rejected(self):
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        buy = broker.submit(
            account,
            build_intent("000001.SZ", "buy", notional=100_000, trade_date="2026-07-30"),
            _snapshot(trade_date="2026-07-30"),
        )
        assert buy.status == OrderStatus.FILLED
        sell = broker.submit(
            account,
            build_intent("000001.SZ", "sell", shares=100, trade_date="2026-07-30"),
            _snapshot(trade_date="2026-07-30"),
        )
        assert sell.status == OrderStatus.REJECTED
        assert "T+1" in sell.rejection_reason
        assert account.positions["000001.SZ"].shares == buy.shares  # 未减少

    def test_next_day_sell_filled(self):
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        buy = broker.submit(
            account,
            build_intent("000001.SZ", "buy", notional=100_000, trade_date="2026-07-30"),
            _snapshot(trade_date="2026-07-30"),
        )
        assert buy.status == OrderStatus.FILLED
        sell = broker.submit(
            account,
            build_intent("000001.SZ", "sell", shares=100, trade_date="2026-07-31"),
            _snapshot(trade_date="2026-07-31"),
        )
        assert sell.status == OrderStatus.FILLED
        assert account.positions["000001.SZ"].shares == pytest.approx(buy.shares - 100)


class TestNotionalBoardLot:
    def test_notional_buy_rounds_down_to_board_lot(self):
        """回归: notional 下单取整到 100 股一手, 不产生 8333.33 这类零碎股."""
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        intent = build_intent(
            "000001.SZ", "buy", notional=100_000, trade_date="2026-07-30"
        )
        order = broker.submit(account, intent, _snapshot(), decision_id="d-lot")
        assert order.status == OrderStatus.FILLED
        assert order.shares % 100 == 0  # A 股一手
        assert order.shares * 12.0 <= 100_000  # 不超过请求金额
        pos = account.positions["000001.SZ"]
        assert pos.shares == order.shares

    def test_notional_too_small_for_one_lot_rejects(self):
        """回归: 金额不足以买一手的 notional 单被拒, 不再入账 0 股."""
        account = Account(initial_cash=1_000_000, cash=1_000_000)
        broker = PaperBroker()
        intent = build_intent(
            "000001.SZ",
            "buy",
            notional=50,
            trade_date="2026-07-30",  # 50/12 = 4 股
        )
        order = broker.submit(account, intent, _snapshot(), decision_id="d-tiny")
        assert order.status == OrderStatus.REJECTED
        assert "碎股" in (order.rejection_reason or "")
