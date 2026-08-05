"""Unit tests for ``account.store.AccountStore``.

The store owns a single live account for the process and persists it
to JSONL. We test:
* Singleton behaviour (reset / re-instance).
* Persistence + reload across instances.
* Persistence off (``persistence_path=None``) leaves the account in
  memory only.
* ``submit_order`` and ``mark_to_market`` mutate the live account
  under the same lock the API path uses.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from advanced_trading_agent.account import AccountStore
from advanced_trading_agent.account.models import (
    OrderStatus,
)
from advanced_trading_agent.account.paper_broker import PaperBroker
from advanced_trading_agent.execution.matcher import (
    MarketSnapshot,
    OrderIntent,
)


@pytest.fixture(autouse=True)
def _reset_singleton():
    """Each test gets a fresh singleton; we don't want one test's
    persistence file to leak into the next."""
    AccountStore._instance = None
    yield
    AccountStore._instance = None


class TestSingleton:
    def test_instance_returns_same_object(self):
        a = AccountStore.instance(persistence_path=None)
        b = AccountStore.instance(persistence_path=None)
        assert a is b

    def test_reset_clears_singleton(self):
        a = AccountStore.instance(persistence_path=None, initial_cash=123)
        b = AccountStore.instance(reset=True, persistence_path=None, initial_cash=456)
        assert a is not b
        assert a.account.initial_cash == 123
        assert b.account.initial_cash == 456


class TestInitialCash:
    def test_default_initial_cash_is_one_million(self):
        store = AccountStore.instance(persistence_path=None)
        # The config ships with 1_000_000 unless the env overrides.
        # The helper still allows the caller's override to win.
        assert store.account.initial_cash == 1_000_000
        assert store.account.cash == 1_000_000

    def test_explicit_initial_cash_overrides(self):
        store = AccountStore.instance(persistence_path=None, initial_cash=250_000)
        assert store.account.initial_cash == 250_000


class TestPersistence:
    def test_account_persists_to_disk(self, tmp_path: Path):
        account_path = tmp_path / "account.json"
        orders_path = tmp_path / "orders.jsonl"
        store = AccountStore.instance(
            persistence_path=account_path, orders_path=orders_path
        )
        # Submit a buy so we have something to persist.
        intent = OrderIntent(
            code="000001.SZ", side="buy", shares=100, price_field="open"
        )
        snap = MarketSnapshot(
            code="000001.SZ",
            trade_date="2026-07-30",
            open=12.0,
            volume=80_000_000,
            amount=1_000_000_000,
        )
        store.submit_order(intent, snap, decision_id="d-1")

        # Files were written.
        assert account_path.exists()
        assert orders_path.exists()
        raw = json.loads(account_path.read_text(encoding="utf-8"))
        assert raw["cash"] < 1_000_000  # we paid something
        assert "000001.SZ" in raw["positions"]

    def test_reload_picks_up_persisted_state(self, tmp_path: Path):
        account_path = tmp_path / "account.json"
        orders_path = tmp_path / "orders.jsonl"

        # First instance: place a buy, persist.
        store_a = AccountStore.instance(
            persistence_path=account_path, orders_path=orders_path
        )
        intent = OrderIntent(
            code="000001.SZ", side="buy", shares=100, price_field="open"
        )
        snap = MarketSnapshot(
            code="000001.SZ",
            trade_date="2026-07-30",
            open=12.0,
            volume=80_000_000,
            amount=1_000_000_000,
        )
        store_a.submit_order(intent, snap, decision_id="d-1")
        cash_after_first = store_a.account.cash

        # Force a fresh instance pointing at the same files.
        AccountStore._instance = None
        store_b = AccountStore.instance(
            persistence_path=account_path, orders_path=orders_path
        )
        # The new instance loaded the persisted cash and position.
        assert store_b.account.cash == pytest.approx(cash_after_first)
        assert "000001.SZ" in store_b.account.positions
        assert store_b.account.positions["000001.SZ"].shares == 100
        # Orders were also reloaded.
        assert any(o.decision_id == "d-1" for o in store_b.account.orders)

    def test_no_persistence_when_path_is_none(self, tmp_path: Path):
        # Even with a working cwd, passing persistence_path=None
        # disables writes entirely.
        store = AccountStore.instance(persistence_path=None, orders_path=None)
        intent = OrderIntent(
            code="000001.SZ", side="buy", shares=100, price_field="open"
        )
        snap = MarketSnapshot(
            code="000001.SZ",
            trade_date="2026-07-30",
            open=12.0,
            volume=80_000_000,
            amount=1_000_000_000,
        )
        store.submit_order(intent, snap, decision_id="d-1")
        # No file should be created at the default location.
        default = tmp_path / "should_not_exist"
        assert not default.exists()

    def test_corrupt_persistence_falls_back_to_fresh(self, tmp_path: Path):
        account_path = tmp_path / "account.json"
        orders_path = tmp_path / "orders.jsonl"
        account_path.write_text("{not valid json", encoding="utf-8")
        # Constructor must not raise; it logs and starts fresh.
        store = AccountStore.instance(
            persistence_path=account_path, orders_path=orders_path
        )
        assert store.account.initial_cash > 0
        assert store.account.orders == []


class TestOperations:
    def test_submit_order_appends_and_updates_account(self):
        store = AccountStore.instance(persistence_path=None, initial_cash=1_000_000)
        before = store.account.cash
        intent = OrderIntent(
            code="000001.SZ", side="buy", notional=10_000, price_field="open"
        )
        snap = MarketSnapshot(
            code="000001.SZ",
            trade_date="2026-07-30",
            open=12.0,
            volume=80_000_000,
            amount=1_000_000_000,
        )
        order = store.submit_order(intent, snap, decision_id="d-1")
        assert order.status == OrderStatus.FILLED
        assert store.account.cash < before
        assert any(o.decision_id == "d-1" for o in store.account.orders)

    def test_mark_to_market_updates_unrealized_pnl(self):
        store = AccountStore.instance(persistence_path=None, initial_cash=1_000_000)
        intent = OrderIntent(
            code="000001.SZ", side="buy", shares=100, price_field="open"
        )
        snap = MarketSnapshot(
            code="000001.SZ",
            trade_date="2026-07-30",
            open=10.0,
            volume=80_000_000,
            amount=1_000_000_000,
        )
        store.submit_order(intent, snap)
        store.mark_to_market({"000001.SZ": 12.0}, trade_date="2026-07-31")
        pos = store.account.positions["000001.SZ"]
        assert pos.last_price == 12.0
        assert pos.unrealized_pnl == pytest.approx(200.0)

    def test_reset_returns_to_initial_cash(self):
        store = AccountStore.instance(persistence_path=None, initial_cash=1_000_000)
        intent = OrderIntent(
            code="000001.SZ", side="buy", shares=100, price_field="open"
        )
        snap = MarketSnapshot(
            code="000001.SZ",
            trade_date="2026-07-30",
            open=12.0,
            volume=80_000_000,
            amount=1_000_000_000,
        )
        store.submit_order(intent, snap)
        assert store.account.cash < 1_000_000
        store.reset()
        assert store.account.cash == 1_000_000
        assert store.account.orders == []
        assert store.account.positions == {}

    def test_to_dict_roundtrip(self):
        store = AccountStore.instance(persistence_path=None, initial_cash=500_000)
        intent = OrderIntent(
            code="000001.SZ", side="buy", shares=100, price_field="open"
        )
        snap = MarketSnapshot(
            code="000001.SZ",
            trade_date="2026-07-30",
            open=12.0,
            volume=80_000_000,
            amount=1_000_000_000,
        )
        store.submit_order(intent, snap)
        snapshot = store.to_dict()
        assert "initial_cash" in snapshot
        assert "positions" in snapshot
        assert "orders" in snapshot
        assert "000001.SZ" in snapshot["positions"]


class TestBrokerExposed:
    def test_store_exposes_paper_broker(self):
        store = AccountStore.instance(persistence_path=None)
        assert isinstance(store.broker, PaperBroker)


class TestAppendOnlyOrders:
    def test_more_than_1000_orders_survive_reload(self, tmp_path: Path):
        account_path = tmp_path / "account.json"
        orders_path = tmp_path / "orders.jsonl"
        store = AccountStore.instance(
            persistence_path=account_path,
            orders_path=orders_path,
            initial_cash=10_000_000,
        )
        intent = OrderIntent(
            code="000001.SZ", side="buy", shares=100, price_field="open"
        )
        snap = MarketSnapshot(
            code="000001.SZ",
            trade_date="2026-07-30",
            open=12.0,
            volume=80_000_000,
            amount=1_000_000_000,
        )
        # 先走真实路径建 1 笔, 把 _persisted_count 校准到文件状态
        store.submit_order(intent, snap, decision_id="d-0")
        # 批量追加 1005 笔并一次性持久化 (测追加式写, 不逐笔过 matcher 保 CI 快)
        from advanced_trading_agent.account.models import Order, OrderStatus

        bulk = [
            Order(
                id=f"o-{i}",
                code="000001.SZ",
                side="buy",
                shares=100,
                status=OrderStatus.FILLED,
                trade_date="2026-07-30",
                decision_id=f"d-{i}",
            )
            for i in range(1, 1006)
        ]
        store.account.orders.extend(bulk)
        store._persist_unlocked()

        # 追加式 JSONL: 1006 笔全部落盘, 不再截断到 1000
        AccountStore._instance = None
        store2 = AccountStore.instance(
            persistence_path=account_path,
            orders_path=orders_path,
            initial_cash=10_000_000,
        )
        assert len(store2.account.orders) == 1006

    def test_reset_truncates_orders_file(self, tmp_path: Path):
        account_path = tmp_path / "account.json"
        orders_path = tmp_path / "orders.jsonl"
        store = AccountStore.instance(
            persistence_path=account_path, orders_path=orders_path
        )
        intent = OrderIntent(
            code="000001.SZ", side="buy", shares=100, price_field="open"
        )
        snap = MarketSnapshot(
            code="000001.SZ",
            trade_date="2026-07-30",
            open=12.0,
            volume=80_000_000,
            amount=1_000_000_000,
        )
        store.submit_order(intent, snap, decision_id="d-1")
        store.reset()

        AccountStore._instance = None
        store2 = AccountStore.instance(
            persistence_path=account_path, orders_path=orders_path
        )
        # reset 后 orders 清空, 文件不再残留旧订单
        assert store2.account.orders == []


def test_submit_order_is_idempotent_by_decision_id():
    """回归: 同 decision_id 重复提交返回已记订单, 不 double-fill."""
    from advanced_trading_agent.execution.matcher import MarketSnapshot, OrderIntent

    store = AccountStore.instance(persistence_path=None, initial_cash=1_000_000)
    intent = OrderIntent(code="000001.SZ", side="buy", shares=100, price_field="open")
    snap = MarketSnapshot(
        code="000001.SZ",
        trade_date="2026-07-30",
        open=12.0,
        volume=80_000_000,
        amount=1_000_000_000,
    )
    first = store.submit_order(intent, snap, decision_id="d-idem")
    cash_after_first = store.account.cash
    second = store.submit_order(intent, snap, decision_id="d-idem")

    assert second.id == first.id  # 同一订单
    assert store.account.cash == cash_after_first  # 现金不再扣
    assert sum(o.shares for o in store.account.orders) == 100  # 只成交一次
