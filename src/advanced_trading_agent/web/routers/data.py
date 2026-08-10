"""Data API routes — ``/api/v1/data/*``.

Split from web/console.py (2026-08-07). Data source health check and
cache refresh endpoints.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ..dependencies import (
    _invalid_trade_date_response,
    _normalize_iso_trade_date,
)
from ..security import safe_error_message

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/data", tags=["data"])


def _build_cache_readiness_snapshot(trade_date: str | None) -> dict[str, Any]:
    """Return the local market-wide cache readiness snapshot.

    The shallow vendor probes in ``run_data_source_health`` answer "can the
    route get representative data?".  Market-hotspot analysis also needs a
    fuller local cache (sector ranking, risk snapshot, daily parquet coverage).
    Keep that second check explicit so a single successful daily probe cannot
    make an incomplete cache look production-ready.
    """
    from ...data_agent.cache_readiness import build_local_cache_readiness

    return build_local_cache_readiness(trade_date)


def _apply_cache_readiness(payload: dict[str, Any], readiness: dict[str, Any]) -> None:
    """Merge market-wide local-cache readiness into the data health payload."""
    payload["cache_readiness"] = readiness
    coverage = payload.setdefault("coverage", {})
    status = str(readiness.get("status") or "unknown")
    coverage["cache_readiness_status"] = status
    coverage["cache_readiness_score"] = int(readiness.get("score") or 0)

    daily_item = next(
        (
            item
            for item in readiness.get("items", []) or []
            if isinstance(item, dict) and item.get("id") == "daily_manifest"
        ),
        {},
    )
    if daily_item:
        coverage["daily_cache_files"] = int(daily_item.get("count") or 0)
        coverage["daily_cache_detail"] = str(daily_item.get("detail") or "")

    current = str(payload.get("overall_status") or "unavailable")
    if status == "missing_required":
        payload["overall_status"] = "insufficient"
    elif status == "degraded" and current == "ok":
        payload["overall_status"] = "degraded"


class CacheRefreshRequest(BaseModel):
    trade_date: str | None = None
    cache_days: int | str | None = None
    force_news: bool | None = None
    live_confirmed: bool | None = None


@router.get("/health")
async def api_data_health(trade_date: str | None = Query(None)):
    """Probe required data sources and return an auditable health report.

    Non-trading-day behavior: when the requested date is a weekend or A-share
    public holiday, the report is marked ``data_available=false`` and the
    effective trade date is left as the **requested** date (no silent
    fallback to last Friday). The previous / next session dates are exposed
    so the UI can show "today is not a trading day — last session was X,
    next is Y" and the user can deliberately pick a different date.

    v3.1+ (W2b): ``run_data_source_health`` 内部已 asyncio 化 (每 probe 独立
    8s 超时)。这里直接 await 异步版本, 探针经 ``asyncio.to_thread`` 跑在事件
    循环线程池, 不阻塞 loop; 外层 5s 兜底。
    """
    from ...data_agent.data_health import _run_data_source_health_async
    from ...data_agent.trading_calendar import session_state, resolve_market_trade_date

    # 内部每探针超时 15s (data_health.PROBE_TIMEOUT_S), 6 探针并发 gather 最坏 ~15s;
    # 外层必须留足余量, 否则健康检查总被 5s 砍成 unavailable, gate 永远显示"缓存未命中"。
    # 前端 checkDataGate 的 AbortController 是 30s, 这里取 25s 留余量。
    HEALTH_PROBE_TIMEOUT_S = 25.0
    probe_timed_out = False
    probe_error: str | None = None
    try:
        payload = await asyncio.wait_for(
            _run_data_source_health_async(trade_date=trade_date),
            timeout=HEALTH_PROBE_TIMEOUT_S,
        )
        if not isinstance(payload, dict):
            return JSONResponse(content=jsonable_encoder(payload))
    except asyncio.TimeoutError:
        # Vendor fallback chain hung (akshare/eastmoney offline) — return
        # a minimal payload so the UI can still render the gate.
        probe_timed_out = True
        td = resolve_market_trade_date(trade_date)
        payload = {
            "requested_date": trade_date or date.today().isoformat(),
            "trade_date": td,
            "effective_trade_date": td,
            "overall_status": "unavailable",
            "coverage": {
                "daily_probe_rows": 0,
                "daily_coverage_status": "missing",
                "news_probe_count": 0,
                "news_ok_count": 0,
                "news_coverage_status": "missing",
                "ticker_news_status": "unavailable",
                "sector_news_status": "unavailable",
            },
            "probes": {},
        }
    except Exception as exc:  # pragma: no cover - defensive
        probe_error = exc
        logger.error("run_data_source_health crashed: %s", probe_error)
        td = resolve_market_trade_date(trade_date)
        payload = {
            "requested_date": trade_date or date.today().isoformat(),
            "trade_date": td,
            "effective_trade_date": td,
            "overall_status": "unavailable",
            "coverage": {
                "daily_probe_rows": 0,
                "news_probe_count": 0,
                "news_ok_count": 0,
            },
            "probes": {},
        }
    # ADR-0030/0031: envelope summary (proxy / legacy / last_ingested_at)
    try:
        from ...data_agent.envelope_summary import compute_envelope_summary

        # 2026-08-14 (web 卡死修复): 全目录扫描丢线程池, 不阻塞事件循环
        payload["envelope_summary"] = await asyncio.to_thread(compute_envelope_summary)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("envelope_summary scan failed: %s", exc)
        payload["envelope_summary"] = {"error": safe_error_message(exc)}
    # ADR-0038: outcome summary (pending / resolved / reflections counts)
    try:
        from ...data_agent.outcome_summary import compute_outcome_summary

        payload["outcome_summary"] = await asyncio.to_thread(compute_outcome_summary)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("outcome_summary scan failed: %s", exc)
        payload["outcome_summary"] = {"error": safe_error_message(exc)}
    state = session_state(trade_date)
    payload["session"] = {
        "requested_date": state["date"],
        "is_session": state["is_session"],
        "reason": state["reason"],
        "previous_session": state["previous_session"],
        "next_session": state["next_session"],
    }
    if not state["is_session"]:
        # Keep `requested_date` and `effective_trade_date` honest — don't
        # pretend we have data for a date the market never traded on.
        payload["requested_date"] = state["date"]
        payload["effective_trade_date"] = state["date"]
        payload["trade_date"] = state["date"]
        payload["data_available"] = False
    else:
        payload["data_available"] = True
    if probe_timed_out:
        payload["probe_timed_out"] = True
        payload["probe_timeout_s"] = HEALTH_PROBE_TIMEOUT_S
    if probe_error:
        payload["probe_error"] = safe_error_message(probe_error)

    try:
        # 2026-08-14 (web 卡死修复): cache readiness 遍历 5799 个 parquet
        # 曾同步阻塞 async endpoint 37s → 冻结 uvicorn 事件循环, 所有请求
        # (roundtable SSE / scan) 排队超时。丢线程池 + _daily_file_covers
        # 列投影/缓存后, 不再阻塞其他并发请求。
        _readiness = await asyncio.to_thread(
            _build_cache_readiness_snapshot,
            str(payload.get("trade_date") or trade_date or ""),
        )
        _apply_cache_readiness(payload, _readiness)
    except Exception as exc:  # pragma: no cover - defensive; probes already ran
        logger.warning("cache readiness snapshot failed: %s", exc)
        payload["cache_readiness"] = {
            "status": "unknown",
            "score": 0,
            "items": [],
            "remediation": [f"cache readiness failed: {safe_error_message(exc)}"],
        }
    # chat-first popover 契约 (main.js + popover.js): steps / failures / top_n.
    coverage = payload.get("coverage") or {}
    probes = payload.get("probes") or {}
    overall = str(payload.get("overall_status") or "unavailable")
    daily_rows = int(coverage.get("daily_probe_rows") or 0)
    daily_cache_files = int(coverage.get("daily_cache_files") or 0)
    cache_status = str(coverage.get("cache_readiness_status") or "unknown")
    cache_ready = cache_status == "ready"
    news_total = int(coverage.get("news_probe_count") or 0)
    news_good = int(coverage.get("news_ok_count") or 0)
    news_ok = (
        overall in ("ok", "degraded") and news_good >= news_total and news_total > 0
    )

    def _step(idx: int, label: str, status: str, stat: str = "") -> dict[str, Any]:
        return {"idx": idx, "label": label, "status": status, "stat": stat}

    payload["top_n"] = 10
    payload["steps"] = [
        _step(1, "解析交易日", "done", str(payload.get("trade_date") or "")),
        _step(
            2,
            "Top 板块",
            "done"
            if cache_ready
            else ("wait" if overall in ("checking", "fetching") else "fail"),
        ),
        _step(
            3,
            "ETF 池",
            "done"
            if cache_ready
            else ("wait" if overall in ("checking", "fetching") else "fail"),
            str(daily_cache_files or daily_rows)
            if (daily_cache_files or daily_rows)
            else "",
        ),
        _step(
            4,
            "逐票采集",
            "done" if news_ok else ("wait" if overall == "checking" else "fail"),
            f"{news_good}/{news_total}" if news_total else "",
        ),
        _step(
            5,
            "完成",
            "done" if overall in ("ok", "degraded", "insufficient") else "wait",
        ),
    ]
    failures: list[dict[str, Any]] = []
    for probe_key, probe in probes.items() if isinstance(probes, dict) else []:
        if not isinstance(probe, dict):
            continue
        status = str(probe.get("status") or "")
        if status in ("ok", ""):
            continue
        failures.append(
            {
                "vendor": str(probe.get("name") or probe_key),
                "message": str(
                    probe.get("detail") or probe.get("error") or f"{status} (不可用)"
                ),
                "fallback": str(probe.get("fallback") or "")
                if probe.get("fallback")
                else "",
            }
        )
    for item in (payload.get("cache_readiness") or {}).get("items", []) or []:
        if not isinstance(item, dict):
            continue
        if not item.get("required") or item.get("status") == "ok":
            continue
        failures.append(
            {
                "vendor": str(item.get("label") or item.get("id") or "cache"),
                "message": str(item.get("detail") or item.get("status") or "cache gap"),
                "fallback": "run build-cache / refresh cache",
            }
        )
    payload["failures"] = failures
    return JSONResponse(
        content=jsonable_encoder(
            payload, custom_encoder={datetime: lambda v: v.isoformat()}
        )
    )


@router.post("/cache/refresh")
async def api_cache_refresh(payload: CacheRefreshRequest | None = None):
    """Refresh the local data cache. Body fields: trade_date, cache_days, force_news.

    Non-trading-day aware: if the requested date is a weekend or A-share
    public holiday, return ``type=non_trading_day`` with previous / next
    session dates instead of silently running a refresh that will fetch
    nothing from upstream vendors. The UI uses that response to show
    "today is not a trading day" rather than a misleading "ok".
    """
    payload = payload or CacheRefreshRequest()
    if not bool(payload.live_confirmed):
        return JSONResponse(
            content={
                "type": "locked",
                "detail": "cache refresh requires live_confirmed=true",
            },
            status_code=200,
        )
    from ...data_agent.trading_calendar import session_state

    requested_date = payload.trade_date
    if requested_date is not None and str(requested_date).strip():
        requested_date = _normalize_iso_trade_date(requested_date)
        if requested_date is None:
            return _invalid_trade_date_response()
    state = session_state(requested_date)
    is_session = state["is_session"]
    # 尊重用户给定的日期 — 不静默回退到上一交易日
    trade_date = state["date"]
    # 非交易日短路: baostock 在周末/节假日会 timeout, 不浪费 5+ 分钟
    if not is_session:
        return JSONResponse(
            content={
                "type": "non_trading_day",
                "trade_date": trade_date,
                "reason": state["reason"],
                "previous_session": state["previous_session"],
                "next_session": state["next_session"],
                "data_available": False,
                "detail": (
                    f"{trade_date} 不是 A 股交易日 ({state['reason']})；"
                    f"上游供应商周末/假期不提供新数据。"
                    f"如需采集，请下方'交易日'改为上一交易日 ({state['previous_session']})或其他日期后重试。"
                ),
            },
        )
    try:
        cache_days = int(payload.cache_days if payload.cache_days is not None else 60)
    except (TypeError, ValueError):
        return JSONResponse(
            content={
                "type": "error",
                "error": "invalid_cache_days",
                "detail": "cache_days must be an integer between 1 and 365.",
            },
            status_code=400,
        )
    if cache_days < 1 or cache_days > 365:
        return JSONResponse(
            content={
                "type": "error",
                "error": "invalid_cache_days",
                "detail": "cache_days must be an integer between 1 and 365.",
            },
            status_code=400,
        )
    try:
        from ...data_agent.data_coordinator import DataCoordinator

        report = await asyncio.to_thread(
            DataCoordinator().refresh,
            trade_date=trade_date,
            force_news=bool(payload.force_news),
            days_back=cache_days,
            compute_signals=True,
        )
    except Exception as exc:
        safe_message = safe_error_message(exc)
        logger.error("cache refresh failed: %s", safe_message)
        return JSONResponse(
            content={
                "type": "error",
                "detail": f"cache refresh failed: {safe_message}",
            },
            status_code=500,
        )
    return JSONResponse(
        content={
            "type": "ok",
            "trade_date": trade_date,
            "cache_dir": report.cache_dir,
            "cache_days": cache_days,
        },
    )
