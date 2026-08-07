"""Account / portfolio / paper-broker package.

This package is the in-memory ledger that backs every trading decision
the workflow produces. The hard-risk layer still vetoes illegal trades
upstream; this layer only commits *legitimate, risk-approved* orders
into a stateful account so that downstream UI, audit and PnL tracking
have something real to read.

Design choices
--------------
* **Single source of truth**: a process-wide ``AccountStore`` singleton
  owns one ``Account``. Tests get their own instance by calling
  ``AccountStore.instance(reset=True)``.
* **Paper-broker only**: no live broker adapter is included. The
  ``PaperBroker`` consumes ``OrderIntent`` + ``MarketSnapshot`` and
  produces a fully-priced ``Order``; live execution is intentionally
  out of scope (it would require a CTP / XTP / OMS integration that
  is environment-specific).
* **No silent magic**: every state mutation returns a new ``Order``
  record with a stable ``id`` so audit logs can join back to the
  exact intent, snapshot, cost breakdown and resulting cash/position
  change.
* **JSONL persistence**: orders are appended to a JSONL file so a
  crash never loses history. The account snapshot is rewritten on
  every commit; cheap enough at the volumes this system produces.
"""

from __future__ import annotations

from .models import (
    Account,
    Order,
    OrderStatus,
    Position,
    SecurityType,
    Side,
)
from .paper_broker import PaperBroker
from .store import AccountStore

__all__ = [
    "Account",
    "Order",
    "OrderStatus",
    "Position",
    "SecurityType",
    "Side",
    "PaperBroker",
    "AccountStore",
]
