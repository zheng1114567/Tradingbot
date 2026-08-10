"""Small A-share trading-date helpers.

Primary source: akshare ``tool_trade_date_hist_sina()`` real calendar cached to
``results_dir/calendar/trade_dates.json``. Offline fallback: embedded weekday +
holiday table (``_A_SHARE_HOLIDAYS``). Setting ``ATA_CALENDAR_FETCH=0`` disables
network fetch (used by tests / fully-offline deployments).
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import TypeAlias

from ..config import config
from ..core.atomic_write import atomic_write_json

logger = logging.getLogger(__name__)

DateLike: TypeAlias = str | date | datetime | None

# A-share public-holiday closures (conservative 2024-2026 set; adjust annually).
# Stored as YYYY-MM-DD strings; resolved at lookup time.
_A_SHARE_HOLIDAYS: frozenset[str] = frozenset(
    {
        # 2024
        "2024-01-01",
        "2024-02-09",
        "2024-02-12",
        "2024-02-13",
        "2024-02-14",
        "2024-02-15",
        "2024-02-16",
        "2024-04-04",
        "2024-04-05",
        "2024-05-01",
        "2024-05-02",
        "2024-05-03",
        "2024-06-10",
        "2024-09-16",
        "2024-09-17",
        "2024-10-01",
        "2024-10-02",
        "2024-10-03",
        "2024-10-04",
        "2024-10-07",
        # 2025
        "2025-01-01",
        "2025-01-28",
        "2025-01-29",
        "2025-01-30",
        "2025-01-31",
        "2025-02-03",
        "2025-02-04",
        "2025-04-04",  # 清明 4/4-4/6 休市, 4/7 起开市 (4/7 是交易日)
        "2025-05-01",
        "2025-05-02",
        "2025-05-05",
        "2025-05-31",
        "2025-06-02",
        "2025-10-01",
        "2025-10-02",
        "2025-10-03",
        "2025-10-06",
        "2025-10-07",
        "2025-10-08",
        # 2026 (verified against 沪深北交易所 2026 部分节假日休市安排,
        # 证监办发〔2025〕130号; 2026-08-05 核对修正)
        "2026-01-01",
        "2026-01-02",
        "2026-02-16",
        "2026-02-17",
        "2026-02-18",
        "2026-02-19",
        "2026-02-20",
        "2026-02-23",  # 春节 2/15-2/23 休市, 2/24 起开市
        "2026-04-04",
        "2026-04-06",
        "2026-05-01",
        "2026-05-04",
        "2026-05-05",
        "2026-06-19",  # 端午 6/19-6/21 休市, 6/22 起开市 (6/22 是交易日)
        "2026-09-25",  # 中秋 9/25-9/27 休市, 9/28 起开市 (9/28 是交易日)
        "2026-10-01",
        "2026-10-02",
        "2026-10-05",
        "2026-10-06",
        "2026-10-07",  # 国庆 10/1-10/7 休市, 10/8 起开市 (10/8 是交易日)
    }
)


def is_market_session(value: DateLike = None) -> bool:
    """Return True if *value* is an A-share trading session.

    Uses the real calendar (akshare, cached) when available; otherwise falls
    back to weekday + embedded holiday table. The UI uses it to tell the user
    "today is not a trading day" instead of silently substituting prior data.
    """
    d = _parse_date(value)
    trading_days = _trading_days()
    if trading_days is not None:
        return d.isoformat() in trading_days
    if d.weekday() >= 5:
        return False
    if d.isoformat() in _A_SHARE_HOLIDAYS:
        return False
    return True


def session_state(value: DateLike = None) -> dict[str, str | bool]:
    """Describe the session state of *value*.

    Shape:
      - date: normalized YYYY-MM-DD
      - is_session: True / False
      - reason: "session" | "weekend" | "holiday"
      - previous_session: ISO date of the last trading day on/before *value*
      - next_session: ISO date of the next trading day strictly after *value*

    Used by the web console to show "today is not a trading day — last session
    was X, next is Y" without making the user dig for it.
    """
    d = _parse_date(value)
    iso = d.isoformat()
    is_session = is_market_session(d)
    if is_session:
        reason = "session"
    elif d.weekday() >= 5:
        reason = "weekend"
    else:
        reason = "holiday"
    return {
        "date": iso,
        "is_session": is_session,
        "reason": reason,
        "previous_session": resolve_market_trade_date(d),
        "next_session": next_market_session(d),
    }


def next_market_session(value: DateLike = None) -> str:
    """Return the next A-share trading session strictly after *value*."""
    d = _parse_date(value)
    cursor = d + timedelta(days=1)
    # 60 天上限覆盖春节/国庆等长假; is_market_session 内部用真实日历,
    # 不再有"14 天循环耗尽后纯工作日回退"的节假日误判
    for _ in range(60):
        if is_market_session(cursor):
            return cursor.isoformat()
        cursor += timedelta(days=1)
    while cursor.weekday() >= 5:
        cursor += timedelta(days=1)
    return cursor.isoformat()


def normalize_iso_date(value: DateLike = None) -> str:
    """Return *value* as YYYY-MM-DD, defaulting to today."""
    return _parse_date(value).isoformat()


def compact_date(value: DateLike = None) -> str:
    """Return *value* as YYYYMMDD."""
    return normalize_iso_date(value).replace("-", "")


def resolve_market_trade_date(value: DateLike = None) -> str:
    """Resolve an analysis date to the latest market session on/before it.

    A-share daily/spot data is not produced on weekends or public holidays.
    If callers pass a non-session date, walk back to the prior trading day
    so data-source probes and roundtable inputs do not fail just because the
    default date landed on a closed weekend / holiday.
    """
    current = _parse_date(value)
    # 60 天上限覆盖长假; is_market_session 用真实日历, 不再有"耗尽后回退
    # 到真节假日"的边界错误 (修复 A6 发现)
    for _ in range(60):
        if is_market_session(current):
            return current.isoformat()
        current -= timedelta(days=1)
    # Fallback safety: at least land on a weekday.
    while current.weekday() >= 5:
        current -= timedelta(days=1)
    return current.isoformat()


def effective_data_trade_date(
    value: DateLike = None, now: datetime | None = None
) -> str:
    """Resolve a request date to the latest trade date whose daily bar is
    actually **published**.

    ``resolve_market_trade_date`` only walks back weekends/holidays. This
    additionally treats the *current* session as not-yet-available **before the
    daily-bar publication cutoff** (default 15:30, override
    ``ATA_DATA_PUBLISH_HHMM``). Consequences:

    - 凌晨 / 盘前打开: 请求今日 → 回落到上一交易日, 采集只请求已发布的 K 线,
      不会把"上一交易日"的数据标成当日, 也不会把未发布的当日写进稳定缓存。
    - 下午收盘后: 用当日数据。
    - 未来日期: 数据不可能已发布 → 抛 :class:`FutureDateError`
      (2026-08-13: 此前静默回落, 用户要求未来日期直接报错)。
    - 非交易日 (周末/节假日): 回落到上一交易日 (节假日不是错误, 数据存在)。
    - 显式历史日期: 原样返回。
    """
    d = _parse_date(value)
    now = now or datetime.now()
    today = now.date()
    # 2026-08-10 (未来数据污染修复): 未来校验必须**最先**执行 — 此前放在
    # ``not is_session`` 分支之后, 未来日期若是节假日 (如 2099-01-01 被判定
    # 非交易日) 会走回落分支跳过检查 → build_cache --date 2099 不抛错。
    if d > today:
        raise FutureDateError(
            f"requested trade_date {d.isoformat()} is in the future; "
            f"today is {today.isoformat()}"
        )
    st = session_state(d)
    if not st["is_session"]:
        # 非交易日: previous_session 已是严格之前的交易日
        return st["previous_session"]
    if d > today:
        # 未来会话日: 数据不可能已发布 → 报错 (不再回落)
        raise FutureDateError(
            f"requested trade_date {d.isoformat()} is in the future; "
            f"today is {today.isoformat()}"
        )
    if d == today and now.time() < _data_publish_cutoff():
        # 今日盘前: 当日 K 线尚未发布 → 严格之前的交易日
        # (注意: session_state["previous_session"] 在会话日返回它自己, 不能用)
        return resolve_market_trade_date(d - timedelta(days=1))
    return st["date"]


class FutureDateError(ValueError):
    """请求的交易日晚于今天 — 数据不可能已发布 (2026-08-13)."""



def resolve_data_trade_date(
    value: DateLike = None,
    *,
    now: datetime | None = None,
    max_lookback: int = 8,
    probe_code: str = "000001.SZ",
) -> str:
    """Walk back to the most recent trade date whose **real (live)** daily bar
    is obtainable.

    ``effective_data_trade_date`` is calendar/time based — it can't know
    whether the vendor actually published data (outage / not-yet-published).
    This probes the live daily source directly (baostock, bypassing the local
    cache) and walks back one session at a time until rows exist. It never
    treats "has a local cache entry" as availability.

    Returns the calendar fallback when nothing is found within
    ``max_lookback`` sessions.

    The probe result is cached per (input, calendar-day) — the baostock probe
    opens a socket per call (~1s), and walking back up to 8 sessions on every
    health check is wasteful when the same date is re-resolved within a run.
    """
    now = now or datetime.now()
    day_key = now.date().isoformat()
    val_key = str(value or "")
    cache_key = (val_key, day_key, probe_code, max_lookback)
    cached = _DATA_TRADE_DATE_CACHE.get(cache_key)
    if cached is not None:
        return cached

    try:
        d = effective_data_trade_date(value, now=now)
    except FutureDateError:
        # 未来日期: 数据未发布 → 从最近可探测日回落
        d = resolve_market_trade_date(_parse_date(value) - timedelta(days=1))
    today = now.date()
    # 超过 ~10 个自然日的历史日期: 数据早已发布, 直接返回, 不探测 (快, 不依赖网络)。
    # 只有今天 / 最近几天的日期才需要探测确认 + 回落 (当日未发布 / 供应商缺口)。
    if _parse_date(d) < today - timedelta(days=10):
        _DATA_TRADE_DATE_CACHE[cache_key] = d
        return d
    from .collector import get_daily_baostock
    from .vendor_router import VendorRateLimitError

    for _ in range(max_lookback):
        try:
            rows = get_daily_baostock(probe_code, start_date=d, end_date=d)
            if isinstance(rows, list) and rows:
                _DATA_TRADE_DATE_CACHE[cache_key] = d
                return d
        except VendorRateLimitError:
            # 2026-08-10 (用户反馈 e2e): vendor 连接失败 (凌晨 baostock 无响应) —
            # 逐会话探测无意义 (每次 login 30s), 立即用日历回落, 不再重试。
            break
        except Exception:
            pass
        # 严格向前一个交易日回落 (effective 返回的是 ISO 字符串, 先解析成 date)
        d = resolve_market_trade_date(_parse_date(d) - timedelta(days=1))
    # 2026-08-13: effective_data_trade_date 对未来日期抛 FutureDateError
    # (不再静默回落); resolve_data_trade_date 是探测/回落路径, 未来日期等价
    # 于"数据未发布", 这里捕获后按最近可探测日回落, 不抛给 health 探针。
    try:
        result = effective_data_trade_date(value, now=now)
    except FutureDateError:
        result = resolve_market_trade_date(_parse_date(value) - timedelta(days=1))
    if len(_DATA_TRADE_DATE_CACHE) < 256:
        _DATA_TRADE_DATE_CACHE[cache_key] = result
    return result


def reset_data_trade_date_cache() -> None:
    """Clear the per-day resolved-date cache. Used by tests."""
    _DATA_TRADE_DATE_CACHE.clear()


def _data_publish_cutoff() -> time:
    """Daily-bar publication cutoff (local time). Default 15:30 (A 股收盘 +
    供应商发布缓冲). 用 ``ATA_DATA_PUBLISH_HHMM`` 覆盖."""
    raw = os.environ.get("ATA_DATA_PUBLISH_HHMM", "15:30")
    try:
        hh, mm = (int(x) for x in raw.split(":", 1))
        return time(hh, mm)
    except (ValueError, TypeError):
        return time(15, 30)


def compact_market_trade_date(value: DateLike = None) -> str:
    """Return the resolved market trade date as YYYYMMDD."""
    return resolve_market_trade_date(value).replace("-", "")


def _parse_date(value: DateLike) -> date:
    if value is None:
        return date.today()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value

    raw = str(value).strip()
    clean = raw.replace("-", "")
    if len(clean) != 8 or not clean.isdigit():
        raise ValueError(
            f"Invalid date format: {value!r}. Expected YYYY-MM-DD or YYYYMMDD"
        )
    return datetime.strptime(clean, "%Y%m%d").date()


# ---------------------------------------------------------------------------
# Real trading calendar (akshare) with offline fallback
# ---------------------------------------------------------------------------
_TRADING_DAYS_CACHE: set[str] | None = None
_TRADING_DAYS_LOADED = False
_TRADING_DAYS_LOCK = threading.Lock()

# Per-day resolved live-data trade date (resolve_data_trade_date probe cache).
# Key: (value, day_of_now, probe_code, max_lookback) → resolved ISO date.
_DATA_TRADE_DATE_CACHE: dict[tuple[str, str, str, int], str] = {}


def _calendar_cache_path() -> Path:
    return Path(config.get("results_dir")) / "calendar" / "trade_dates.json"


def _load_cached_calendar() -> set[str] | None:
    """Read cached calendar; return None when stale (current year not covered)."""
    path = _calendar_cache_path()
    try:
        if not path.exists():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        days = {str(d) for d in raw.get("trade_dates", []) if str(d)}
        if not days:
            return None
        if not any(str(d).startswith(str(date.today().year)) for d in days):
            return None  # 新年度未覆盖 → 重新拉取
        return days
    except Exception as exc:
        logger.warning("trade calendar cache read failed: %s", exc)
        return None


def _save_cached_calendar(days: set[str]) -> None:
    path = _calendar_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "fetched_at": datetime.now().isoformat(),
            "trade_dates": sorted(days),
        }
        # 原子写: 崩溃/断电不会损坏日历缓存 (其余缓存写均走 atomic_write)
        atomic_write_json(path, payload)
    except Exception as exc:
        logger.warning("trade calendar cache write failed: %s", exc)


def _fetch_calendar_from_akshare() -> set[str] | None:
    """Pull the real A-share trading calendar via akshare. Offline → None.

    Disabled by ``ATA_CALENDAR_FETCH=0`` (tests / fully-offline deployments).
    """
    if os.environ.get("ATA_CALENDAR_FETCH", "1").lower() not in ("1", "true", "yes"):
        return None
    try:
        import akshare as ak

        df = ak.tool_trade_date_hist_sina()
        if df is None or df.empty:
            return None
        col = "trade_date"
        if col not in df.columns:
            for c in df.columns:
                if "date" in c.lower():
                    col = c
                    break
            else:
                return None
        days = {str(v)[:10] for v in df[col] if str(v)[:10]}
        return days or None
    except Exception as exc:
        logger.warning("akshare trade calendar fetch failed: %s", exc)
        return None


def _trading_days() -> set[str] | None:
    """Return the real trading-day set, or None (offline fallback).

    Loaded once per process (cache → akshare → fallback); thread-safe.
    """
    global _TRADING_DAYS_CACHE, _TRADING_DAYS_LOADED
    if _TRADING_DAYS_LOADED:
        return _TRADING_DAYS_CACHE
    with _TRADING_DAYS_LOCK:
        if _TRADING_DAYS_LOADED:
            return _TRADING_DAYS_CACHE
        days = _load_cached_calendar()
        if days is None:
            days = _fetch_calendar_from_akshare()
            if days:
                _save_cached_calendar(days)
        _TRADING_DAYS_CACHE = days
        _TRADING_DAYS_LOADED = True
        return days


def reset_trading_calendar_cache() -> None:
    """Clear the loaded calendar so the next call re-evaluates. Used by tests."""
    global _TRADING_DAYS_CACHE, _TRADING_DAYS_LOADED
    with _TRADING_DAYS_LOCK:
        _TRADING_DAYS_CACHE = None
        _TRADING_DAYS_LOADED = False


def back_n_trading_days(trade_date: DateLike = None, n: int = 1) -> str | None:
    """Return the ISO date *n* trading days before *trade_date* (inclusive of
    the anchor when it is itself a trading day), or None when the calendar is
    unavailable (offline) or *trade_date* precedes every cached session.

    Used for lookback windows so a backtest still gets ``n`` *trading* days of
    history across long holidays instead of ``n`` natural days.
    """
    anchor = _parse_date(trade_date)
    if anchor is None:
        return None
    days = _trading_days()
    if not days:
        return None
    iso_anchor = anchor.isoformat()
    prior = sorted(d for d in days if d <= iso_anchor)
    if not prior:
        return None
    if len(prior) >= n + 1:
        return prior[-(n + 1)]
    return prior[0]
