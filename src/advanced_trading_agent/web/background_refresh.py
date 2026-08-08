"""Background local-cache refresh for the web console (ADR-0028).

Warm the cache at startup and refresh it automatically after the daily close
so the first roundtable question does not trigger a 3-6 minute lazy build
(see ``console._stream_build_cache_progress``).

Two phases run on a single daemon thread started by
``start_background_refresh()``:

1. **Startup preheat** — one immediate ``build_cache.build(None)``. ``build``
   resolves ``None`` to the nearest trading day and is idempotent: when the
   cache is already fresh it returns in seconds.
2. **After-hours loop** — every 60s, once the local time passes 15:30, refresh
   the current trading day if it has not been refreshed yet
   (``_REFRESHED_DATES``), picking up the day's published close data.

Guarantees:

- ``start_background_refresh()`` is idempotent (module-level flag).
- Build calls serialize on ``_BUILD_LOCK`` so the preheat and the scheduled
  loop can never run concurrently.
- Every failure is logged and swallowed — the daemon thread never propagates
  an exception into the web process.
- Disabled via ``ATA_BACKGROUND_REFRESH=0|false|no|off`` (default on); tests
  set this in ``tests/conftest.py``.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, time as dtime

from ..data_agent import build_cache
from ..data_agent.trading_calendar import resolve_market_trade_date

logger = logging.getLogger(__name__)

# 盘后刷新窗口: 每日 15:30 (A 股收盘后日线发布的保守时点, 与
# trading_calendar.effective_data_trade_date 的发布截止默认值一致)
_AFTER_HOURS_CUTOFF = dtime(15, 30)
# 定时循环轮询间隔 (秒)
_POLL_INTERVAL_S = 60

# ── 模块级单例状态 (进程内唯一) ─────────────────────────────────
_STARTED = False
_START_LOCK = threading.Lock()
_THREAD: threading.Thread | None = None
# build_cache 并发互斥: 预热与定时刷新绝不能同时跑
_BUILD_LOCK = threading.Lock()
# 已刷新交易日 (归一后) 标记: 同一天不重复跑
_REFRESHED_DATES: set[str] = set()


def background_refresh_enabled() -> bool:
    """True unless ``ATA_BACKGROUND_REFRESH`` is 0/false/no/off (default on)."""
    return os.environ.get("ATA_BACKGROUND_REFRESH", "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def start_background_refresh() -> threading.Thread | None:
    """Start the background refresh daemon thread; idempotent.

    Returns the thread, or ``None`` when the feature is disabled via
    ``ATA_BACKGROUND_REFRESH`` or the thread is already running.
    """
    if not background_refresh_enabled():
        logger.info("background cache refresh disabled (ATA_BACKGROUND_REFRESH=0)")
        return None
    global _STARTED, _THREAD
    with _START_LOCK:
        if _STARTED:
            return _THREAD
        t = threading.Thread(
            target=_refresh_loop, daemon=True, name="background-refresh"
        )
        _THREAD = t
        _STARTED = True
        t.start()
        return t


def _refresh_loop() -> None:
    """Daemon body: startup preheat, then a 60s after-hours refresh loop."""
    logger.info("background cache refresh: startup preheat (idempotent)")
    _run_build(None)
    while True:
        time.sleep(_POLL_INTERVAL_S)
        try:
            _maybe_after_hours_refresh(datetime.now())
        except Exception as exc:  # noqa: BLE001 - 后台线程绝不抛出
            logger.warning("background refresh loop iteration failed: %s", exc)


def _maybe_after_hours_refresh(now: datetime) -> bool:
    """Run one after-hours refresh when the window is open and the resolved
    trade date has not been refreshed yet. Returns True when a build ran."""
    if now.time() < _AFTER_HOURS_CUTOFF:
        return False
    resolved = resolve_market_trade_date(now.date().isoformat())
    if resolved in _REFRESHED_DATES:
        return False
    _run_build(now.date().isoformat(), mark=True)
    return True


def _run_build(trade_date: str | None, *, mark: bool = False) -> None:
    """Run one ``build_cache.build`` under ``_BUILD_LOCK``; never raises.

    On success the resolved (normalized) trade date is recorded in
    ``_REFRESHED_DATES`` when *mark* is True — the after-hours loop uses this
    to avoid rebuilding the same trading day.
    """
    try:
        resolved = resolve_market_trade_date(trade_date)
    except Exception as exc:  # noqa: BLE001
        logger.warning("background refresh: cannot resolve trade date: %s", exc)
        return
    with _BUILD_LOCK:
        try:
            build_cache.build(trade_date=trade_date)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "background cache refresh failed for %s: %s", trade_date, exc
            )
            return
    if mark:
        _REFRESHED_DATES.add(resolved)
