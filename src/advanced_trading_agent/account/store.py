"""Process-wide account store with optional JSONL persistence.

The store owns the single live ``Account`` for the running process. The
workflow calls ``AccountStore.instance().account`` on every node that
needs to read portfolio state, and ``submit()`` to push new orders.
A second JSONL file captures the order stream so a crash never loses
the audit trail; the account snapshot is rewritten on every commit.

Single-instance behaviour is intentional: paper trading has no reason
to run multiple accounts in one process. Tests get their own world by
calling ``AccountStore.instance(reset=True)`` (and may pass
``persistence_path=None`` to avoid touching disk).
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from ..config import config
from ..core.atomic_write import append_jsonl, atomic_write_json, atomic_write_jsonl
from .models import Account
from .paper_broker import PaperBroker

logger = logging.getLogger(__name__)


def _default_initial_cash() -> float:
    """Read ``account.initial_cash`` from the global config, fall back to 1M."""
    raw = config.get("account_config", {}) or {}
    try:
        return float(raw.get("initial_cash", 1_000_000))
    except (TypeError, ValueError):
        return 1_000_000


class AccountStore:
    """Thread-safe in-memory account + JSONL persistence.

    Concurrency model: every public method takes a short-lived lock
    (``_lock``). The lock is *process-local*; the JSONL file is the
    cross-process source of truth but we don't currently lock that
    against external writers. In practice the web console is single
    process and the CLI is single-user, so this is fine.
    """

    _instance: "AccountStore | None" = None
    _instance_lock = threading.Lock()

    def __init__(
        self,
        *,
        persistence_path: str | Path | None = None,
        orders_path: str | Path | None = None,
        initial_cash: float | None = None,
    ) -> None:
        cash = initial_cash if initial_cash is not None else _default_initial_cash()
        self.account = Account(initial_cash=cash, cash=cash)
        self.broker = PaperBroker()
        self._lock = threading.Lock()
        cfg = config.get("account_config", {}) or {}
        default_root = (
            Path(str(config.get("results_dir", "./data/results"))) / "account"
        )
        self._account_path = (
            Path(persistence_path)
            if persistence_path
            else default_root / "account.json"
        )
        self._orders_path = (
            Path(orders_path) if orders_path else default_root / "orders.jsonl"
        )
        # Caller explicitly passed ``persistence_path=None`` → they want an
        # in-memory-only store. Disable disk persistence so ``_load`` does
        # not silently overwrite ``self.account`` from the default
        # ``data/results/account/account.json`` file.
        caller_disabled = persistence_path is None or orders_path is None
        self._enabled = (
            bool(cfg.get("persistence_enabled", True)) and not caller_disabled
        )
        # 已在 JSONL 里持久化的订单数 — 追加式写靠它定位新订单
        self._persisted_count = 0
        if self._enabled:
            self._load()
            self._persisted_count = len(self.account.orders)

    # ------------------------------------------------------------------
    # Singleton
    # ------------------------------------------------------------------

    @classmethod
    def instance(cls, *, reset: bool = False, **kwargs: Any) -> "AccountStore":
        """Return the process-wide store, optionally resetting it.

        ``reset=True`` is a hammer meant for tests; production callers
        should not use it because it throws away the live account and
        reloads from disk (or, if persistence is disabled, creates a
        fresh one with default initial cash).
        """
        with cls._instance_lock:
            if reset or cls._instance is None:
                cls._instance = cls(**kwargs)
            return cls._instance

    # ------------------------------------------------------------------
    # Trading API
    # ------------------------------------------------------------------

    def submit_order(
        self,
        intent: Any,
        snapshot: Any,
        *,
        decision_id: str | None = None,
    ) -> Any:
        """Match the intent, update the account, persist, return the new Order.

        Idempotent by ``decision_id``: a retry / double-click carrying the same
        decision id returns the already-recorded order instead of double-filling.
        Manual orders (no ``decision_id``) are never deduped.
        """
        with self._lock:
            if decision_id:
                existing = next(
                    (o for o in self.account.orders if o.decision_id == decision_id),
                    None,
                )
                if existing is not None:
                    return existing
            order = self.broker.submit(
                self.account, intent, snapshot, decision_id=decision_id
            )
            self._persist_unlocked()
        return order

    def mark_to_market(
        self,
        prices: dict[str, float],
        trade_date: str | None = None,
    ) -> None:
        with self._lock:
            self.broker.mark_to_market(self.account, prices, trade_date=trade_date)
            self._persist_unlocked()

    def reset(self) -> None:
        """Wipe the live account back to default initial cash."""
        with self._lock:
            self.account = Account(
                initial_cash=self.account.initial_cash,
                cash=self.account.initial_cash,
            )
            self._persist_unlocked()

    def to_dict(self) -> dict[str, Any]:
        """Snapshot the account + recent orders for the API."""
        with self._lock:
            return self.account.to_dict()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _persist_unlocked(self) -> None:
        if not self._enabled:
            return
        try:
            self._account_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(self._account_path, self.account.to_dict())
            orders = [o.to_dict() for o in self.account.orders]
            if len(orders) >= self._persisted_count:
                # 追加式: 只写新增订单, 不重写整个文件 (避免截断丢历史)
                new_orders = orders[self._persisted_count :]
                if new_orders:
                    append_jsonl(self._orders_path, new_orders)
            else:
                # orders 被清除 (reset): 截断重写为空
                atomic_write_jsonl(self._orders_path, orders)
            self._persisted_count = len(orders)
        except Exception as exc:  # pragma: no cover - disk failure
            logger.warning("account persistence failed: %s", exc)

    def _load(self) -> None:
        if not self._enabled:
            return
        try:
            if not self._account_path.exists():
                return
            raw = json.loads(self._account_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            loaded = Account.from_dict(raw)
            # If the on-disk account was created with a different
            # initial_cash (config changed), keep the existing positions
            # but resync cash to current policy.
            self.account = loaded
            # Reload orders from the append-only JSONL (all orders, no cap).
            if self._orders_path.exists():
                rows = []
                for line in self._orders_path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
                from .models import Order

                self.account.orders = [Order.from_dict(r) for r in rows]
        except Exception as exc:  # pragma: no cover - corrupt file
            logger.warning("account load failed, starting fresh: %s", exc)
            cash = self.account.initial_cash
            self.account = Account(initial_cash=cash, cash=cash)
