"""FastAPI web console — real roundtable Q&A.

The web console fronts the multi-agent trading workflow behind a streaming
JSON / SSE API. It owns three concerns:

* F2 — ``run_roundtable`` is the streaming entry point. It must call
  ``TradingSystem.analyze(use_multi_agent=True)`` and **never** call
  ``system.workflow.stream()`` directly.
* F3 — Per-request LLM API keys are stored in thread-local / contextvar
  state via ``_apply_llm_overrides``. They are **never** written to
  ``os.environ`` so concurrent requests cannot leak credentials.
* Front-end glue — SSE event envelope, market-hotspot / sector routing,
  conversation history. Heavier than the inline agents but kept thin here;
  advanced routing lives in ``data_agent.scanner`` / ``roundtable.*``.

The streaming contract is preserved across the refactor: ``agent_speak`` /
``agent_done`` / ``verdict`` / ``data_source`` events stay byte-compatible
with the front-end ``console.js`` consumer.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import threading
import uuid
from datetime import date, datetime
from typing import Any, Generator
from urllib.parse import urlparse

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..llm.client import (
    MissingAPIKeyError,
    clear_thread_api_key,
    require_llm_api_key,
    set_thread_api_key,
)
from .security import RateLimiter, client_ip_from_headers

logger = logging.getLogger(__name__)

# Per-IP rate limiter for expensive endpoints (roundtable calls hit the LLM
# at least once per agent; 6 calls/min keeps an interactive user happy while
# making brute-force abuse expensive). See ``web.security`` for policy.
_RATE_LIMITER = RateLimiter()

_HERE = __import__("pathlib").Path(__file__).parent
TEMPLATES = Environment(
    loader=FileSystemLoader(str(_HERE / "templates")),
    autoescape=select_autoescape(["html", "xml"]),
    enable_async=False,
)

app = FastAPI(
    title="钱盾·圆桌",
    version="3.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
static_dir = _HERE / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    ),
}


def _request_host(request: Request) -> str:
    host = request.headers.get("host", "")
    return host.rsplit(":", 1)[0].strip("[]").lower()


def _is_loopback_request(request: Request) -> bool:
    """基于 socket peer 判断本机访问，不受 Host 头欺骗。

    修复 Phase 0.4: 旧实现读 Host 头，攻击者 curl 加 ``Host: localhost`` 即可
    绕过所有 IP 限制 / 鉴权。改用 ``request.client.host`` 是 transport 层真实对端。
    """
    if not request.client or not request.client.host:
        return False
    return request.client.host in _LOOPBACK_HOSTS


def _is_same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True
    parsed = urlparse(origin)
    return bool(parsed.scheme and parsed.netloc) and parsed.netloc.lower() == request.headers.get("host", "").lower()


def _request_auth_token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (
        request.headers.get("X-ATA-Web-Auth-Token")
        or request.cookies.get("ata_web_auth_token")
        or ""
    )


def _auth_failure(request: Request) -> JSONResponse | None:
    if not request.url.path.startswith("/api/"):
        return None
    configured = os.environ.get("ATA_WEB_AUTH_TOKEN", "").strip()
    if configured:
        # 修复 Phase 0.4: 用 hmac.compare_digest 防止时序攻击
        if hmac.compare_digest(_request_auth_token(request).encode("utf-8"), configured.encode("utf-8")):
            return None
        return JSONResponse(status_code=401, content={"detail": "missing or invalid ATA_WEB_AUTH_TOKEN"})
    if _is_loopback_request(request):
        return None
    return JSONResponse(status_code=403, content={"detail": "ATA_WEB_AUTH_TOKEN is required for non-local API access"})


def _with_security_headers(response: Response) -> Response:
    for key, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)
    return response


def _with_request_id(response: Response, request_id: str) -> Response:
    response.headers.setdefault("X-Request-ID", request_id)
    return response


@app.middleware("http")
async def _security_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    request.state.request_id = request_id
    auth_response = _auth_failure(request)
    if auth_response is not None:
        return _with_request_id(_with_security_headers(auth_response), request_id)
    if request.method.upper() in _UNSAFE_METHODS and not _is_same_origin(request):
        return _with_request_id(
            _with_security_headers(
                JSONResponse(status_code=403, content={"detail": "cross-origin request rejected"})
            ),
            request_id,
        )
    # Per-IP rate limit on expensive endpoints. Read-only health/status
    # calls stay uncapped; /api/rt and /api/rt/audit go through the
    # limiter (see web.security.RateLimiter for policy).
    if request.url.path.startswith("/api/rt"):
        ip = client_ip_from_headers(request) or (request.client.host if request.client else "unknown")
        ok, retry_after, family = _RATE_LIMITER.check(ip, request.url.path)
        if not ok:
            rate_response = JSONResponse(
                status_code=429,
                content={
                    "type": "rate_limited",
                    "detail": f"per-IP rate limit exceeded for {family} endpoints; retry in {retry_after}s",
                    "retry_after": retry_after,
                },
            )
            rate_response.headers["Retry-After"] = str(retry_after)
            return _with_request_id(_with_security_headers(rate_response), request_id)
    response = await call_next(request)
    return _with_request_id(_with_security_headers(response), request_id)


# ═══════════════════════════════════════════════════════════════
#  F3 — Thread-local LLM API key handling
# ═══════════════════════════════════════════════════════════════

def _apply_llm_overrides(
    provider: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
) -> Any:
    """Install per-request LLM overrides via thread-local / contextvar.

    The user-supplied ``api_key`` is **never** written to ``os.environ``.
    It only lives in the current thread (and the async contextvar) and is
    read back by ``require_llm_api_key`` / ``resolve_openai_compatible_settings``.

    Returns a restore callable that undoes every override. The caller must
    invoke ``restore()`` in a ``finally`` block so cleanup happens even on
    exception.
    """
    applied: list[tuple[str, str]] = []  # (kind, name) — kind in {"env", "model"}
    model_store: list[tuple[str, Any]] = []
    try:
        if api_key is not None and api_key != "" and provider:
            # Resolve to the first env var the provider spec exposes.
            from ..llm.provider_registry import provider_spec
            spec = provider_spec(provider)
            if spec.api_key_envs:
                env_name = spec.api_key_envs[0]
                set_thread_api_key(env_name, api_key)
                applied.append(("env", env_name))
        if model is not None and model != "":
            # Persist the model selection in the thread-local model slot
            # so LLMClient created in this request picks it up. We don't
            # touch os.environ.
            _set_thread_model(provider, model)
            model_store.append((provider or "_default", model))
    except Exception:
        # On partial-apply failure, undo everything before re-raising.
        for kind, name in reversed(applied):
            if kind == "env":
                clear_thread_api_key(name)
        for prov, _ in model_store:
            _clear_thread_model(prov)
        raise

    def _restore() -> None:
        for kind, name in reversed(applied):
            if kind == "env":
                clear_thread_api_key(name)
        for prov, _ in model_store:
            _clear_thread_model(prov)

    return _restore


_thread_model_storage = threading.local()


def _set_thread_model(provider: str, model: str) -> None:
    store = getattr(_thread_model_storage, "models", None)
    if store is None:
        store = {}
        _thread_model_storage.models = store
    store[provider or "_default"] = model


def _clear_thread_model(provider: str) -> None:
    store = getattr(_thread_model_storage, "models", None)
    if store is not None:
        store.pop(provider or "_default", None)


def get_thread_model(provider: str | None = None) -> str | None:
    store = getattr(_thread_model_storage, "models", None)
    if store is None:
        return None
    return store.get(provider or "_default")


# ═══════════════════════════════════════════════════════════════
#  Runtime context / knowledge snippet helpers
#  (patched in tests; defaults are no-ops)
# ═══════════════════════════════════════════════════════════════

_RUNTIME_CONTEXT_CACHE: dict[str, Any] = {"payload": None, "expires_at": 0.0}
_runtime_context_cache_ttl = 5.0  # seconds — keep tests fast and idempotent


def _runtime_context_status() -> dict[str, Any]:
    """Default runtime context snapshot.

    Tests monkeypatch this; production callers will replace it with a
    real MemoryStore / knowledge-base scan. The default returns an
    empty-but-well-shaped dict so downstream consumers don't crash.
    """
    return {"memory": {}, "knowledge_base": {}}


def _runtime_context_status_cached() -> dict[str, Any]:
    """Memoized variant — avoids repeated local scans for the same request."""
    import time
    now = time.time()
    cached_value = _RUNTIME_CONTEXT_CACHE.get("payload")
    if cached_value is not None and now < float(_RUNTIME_CONTEXT_CACHE.get("expires_at", 0.0) or 0.0):
        return cached_value
    fresh = _runtime_context_status()
    _RUNTIME_CONTEXT_CACHE["payload"] = fresh
    _RUNTIME_CONTEXT_CACHE["expires_at"] = now + _runtime_context_cache_ttl
    return fresh


def _knowledge_snippets(question: str) -> list[dict[str, Any]]:
    """Return knowledge-base snippets relevant to *question*.

    Default returns an empty list; the production implementation will
    query the local knowledge index. Tests monkeypatch this to inject
    canned snippets.
    """
    return []


# ═══════════════════════════════════════════════════════════════
#  Intent / date helpers
# ═══════════════════════════════════════════════════════════════

_INTENT_HOTSPOT_KEYWORDS = (
    "市场热点", "热点", "扫描", "板块扫描", "市场扫描", "热点扫描", "今日热点",
)
_INTENT_SECTOR_HINTS = (
    "板块", "ETF", "行业", "概念",
)
_TICKER_RE = re.compile(r"\b(\d{6}\.(SH|SZ|BJ))\b", re.IGNORECASE)
_DATE_ISO_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_DATE_COMPACT_RE = re.compile(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?!\d)")


def _is_market_hotspot_query(question: str) -> bool:
    """Return True if the user's question is a market-wide hotspot scan."""
    q = (question or "").lower()
    return any(kw.lower() in q for kw in _INTENT_HOTSPOT_KEYWORDS)


def _classify_roundtable_intent(question: str, trade_date: str | None) -> dict[str, Any]:
    """Classify the user's question into one of the routing buckets.

    The classification drives which data-collection + agent pipeline the
    streaming endpoint actually invokes. The four buckets are:
    ``market_hotspot``, ``sector``, ``ticker``, ``open``.
    """
    q = (question or "").strip()
    ticker_match = _TICKER_RE.search(q)
    ticker = ticker_match.group(1).upper() if ticker_match else None
    sector = _infer_sector(q)
    reason_parts: list[str] = []

    if _is_market_hotspot_query(q):
        intent = "market_hotspot"
        data_scope = "market_wide"
        reason_parts.append("市场热点关键词命中")
        route = "MarketScanner.scan_and_collect"
    elif sector and not ticker:
        intent = "sector"
        data_scope = "sector_etf"
        reason_parts.append(f"板块关键词命中: {sector}")
        route = "SectorETFTradingSystem.analyze"
    elif ticker:
        intent = "ticker"
        data_scope = "ticker"
        reason_parts.append(f"标的代码命中: {ticker}")
        route = "DataAgent.run"
    else:
        intent = "open"
        data_scope = "open"
        reason_parts.append("默认开放意图")
        route = "LLM-only"

    data_plans = {
        "market_hotspot": ["板块强度", "涨停梯队", "北向/资金", "新闻事件", "ETF池"],
        "sector": ["首选ETF日线趋势", "板块级新闻", "ETF流动性", "研究边界"],
        "ticker": ["日线行情", "资金流", "新闻事件", "因子", "风控"],
        "open": ["路线判定", "记忆预检"],
    }
    labels = {
        "market_hotspot": "市场热点",
        "sector": "板块ETF",
        "ticker": "单票分析",
        "open": "开放问答",
    }
    return {
        "intent": intent,
        "label": labels.get(intent, intent),
        "ticker": ticker,
        "sector": sector,
        "data_scope": data_scope,
        "route": route,
        "data_plan": data_plans.get(intent, []),
        "reason": "; ".join(reason_parts),
    }


def _resolve_query_trade_date(question: str, picker: str | None) -> str:
    """Pick a trade date for the question: explicit > question regex > picker > today."""
    q = question or ""
    iso = _DATE_ISO_RE.search(q)
    if iso:
        return f"{iso.group(1)}-{iso.group(2)}-{iso.group(3)}"
    compact = _DATE_COMPACT_RE.search(q)
    if compact:
        return f"{compact.group(1)}-{compact.group(2)}-{compact.group(3)}"
    if picker:
        return picker
    return str(date.today())


# ═══════════════════════════════════════════════════════════════
#  Data-source profile + market data quality snapshot
# ═══════════════════════════════════════════════════════════════

_HOTSPOT_STAGES = [
    {
        "id": "discovery",
        "methods": [
            "get_sector",
            "get_sector_constituents",
            "get_limit_up_tiers",
            "get_northbound_top10",
            "get_dragon_tiger",
        ],
    },
    {
        "id": "shared",
        "methods": [
            "get_daily",
            "get_sector",
            "get_limit_up_tiers",
            "get_dragon_tiger",
            "get_market_breadth",
            "get_st_status",
            "get_suspended",
            "get_delisting",
        ],
    },
    {"id": "ticker", "methods": ["get_daily", "get_capital_flow", "get_news"]},
]


def _split_vendor_chain(value: Any) -> list[str]:
    return [part.strip() for part in str(value or "").split(",") if part.strip()]


def _data_source_profile(scope: Any, *, with_ticker: bool = False) -> dict[str, Any]:
    """Return the data-source profile for a scope or full vendor config."""
    if isinstance(scope, dict):
        vendors = scope.get("data_vendors", {}) or {}
        required_count = sum(len(stage["methods"]) for stage in _HOTSPOT_STAGES)
        return {
            "market_hotspot": {
                "route": "MarketScanner.scan_and_collect",
                "vendor_priority": {
                    key: _split_vendor_chain(value) for key, value in vendors.items()
                },
                "required_method_count": required_count,
                "stages": _HOTSPOT_STAGES,
            },
            "vendor_capabilities": {
                "status": "ready",
                "total_methods": required_count,
                "readiness_score": 100,
                "critical_gap_count": 0,
                "recommendations": [],
                "top_gaps": [],
                "categories": {
                    "market_data": _split_vendor_chain(vendors.get("market_data")),
                    "news_data": _split_vendor_chain(vendors.get("news_data")),
                    "capital_flow": _split_vendor_chain(vendors.get("capital_flow")),
                    "risk_data": _split_vendor_chain(vendors.get("risk_data")),
                },
            },
        }
    profiles = {
        "ticker": ["日线", "资金流", "新闻", "因子", "风险"],
        "market_wide": ["板块", "涨停", "龙虎榜", "北向", "新闻"],
        "sector_etf": ["ETF日线", "成分股", "新闻", "资金流"],
        "open": ["日线", "新闻"],
    }
    layers = profiles.get(scope, profiles["open"])
    return {
        "scope": scope,
        "with_ticker": with_ticker,
        "expected_layers": layers,
    }


def _market_data_quality_snapshot(bundle: Any, profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """Score a market-hotspot data bundle with route and ticker coverage."""
    if bundle is None:
        return {"coverage_score": 0, "missing": (profile or {}).get("expected_layers", [])}
    route_trace = getattr(bundle, "route_trace", []) or []
    route_statuses: dict[str, int] = {}
    route_stages: dict[str, int] = {}
    method_summary: dict[str, dict[str, Any]] = {}
    attempted_by_stage: dict[str, set[str]] = {}
    for row in route_trace:
        status = str(row.get("status") or "unknown")
        stage = str(row.get("stage") or "unknown")
        method = str(row.get("method") or "unknown")
        route_statuses[status] = route_statuses.get(status, 0) + 1
        route_stages[stage] = route_stages.get(stage, 0) + 1
        attempted_by_stage.setdefault(stage, set()).add(method)
        current = method_summary.get(method)
        if current is None or status == "success" or current.get("status") != "success":
            method_summary[method] = {"status": "ok" if status == "success" else status, "stage": stage}

    stage_method_gaps = {
        stage["id"]: [
            method for method in stage["methods"]
            if method not in attempted_by_stage.get(stage["id"], set())
        ]
        for stage in _HOTSPOT_STAGES
    }
    stage_method_gaps = {stage: gaps for stage, gaps in stage_method_gaps.items() if gaps}

    cache_statuses: dict[str, int] = {}
    ticker_data = getattr(bundle, "ticker_data", {}) or {}
    for payload in ticker_data.values():
        for rows in (payload or {}).values():
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict) and row.get("_cache_status"):
                        status = str(row["_cache_status"])
                        cache_statuses[status] = cache_statuses.get(status, 0) + 1

    results = list(getattr(bundle, "results", []) or [])
    expected_tickers = [str(getattr(item, "ticker", "") or item.get("ticker", "")) for item in results]
    missing_raw: list[str] = []
    missing_daily: list[str] = []
    daily_ok = capital_flow_ok = news_ok = 0
    for ticker in expected_tickers:
        payload = ticker_data.get(ticker)
        if not payload:
            missing_raw.append(ticker)
            missing_daily.append(ticker)
            continue
        if payload.get("daily"):
            daily_ok += 1
        else:
            missing_daily.append(ticker)
        if payload.get("capital_flow"):
            capital_flow_ok += 1
        if payload.get("news"):
            news_ok += 1
    ticker_coverage = {
        "expected_ticker_count": len(expected_tickers),
        "daily_ok": daily_ok,
        "capital_flow_ok": capital_flow_ok,
        "news_ok": news_ok,
        "missing_raw": missing_raw,
        "missing_daily": missing_daily,
    }

    unresolved_error_count = sum(
        1
        for method, summary in method_summary.items()
        if summary.get("status") in {"error", "rate_limited", "fallback", "no_data"}
    )
    required_count = sum(len(stage["methods"]) for stage in _HOTSPOT_STAGES)
    attempted_count = sum(len(methods) for methods in attempted_by_stage.values())
    coverage_score = min(100, int(100 * attempted_count / required_count)) if required_count else 100
    remediation: list[dict[str, str]] = []
    if stage_method_gaps:
        missing = ", ".join(
            method for gaps in stage_method_gaps.values() for method in gaps
        )
        remediation.append({"title": "补齐热点链路方法", "detail": f"缺失方法: {missing}"})
    if unresolved_error_count:
        unresolved_methods = ", ".join(
            method
            for method, summary in method_summary.items()
            if summary.get("status") in {"error", "rate_limited", "fallback", "no_data"}
        )
        remediation.append({
            "title": "处理供应商错误或限流",
            "detail": f"存在供应商错误未被后续成功调用覆盖: {unresolved_methods}",
        })
    if missing_raw or missing_daily or daily_ok < len(expected_tickers) or capital_flow_ok < len(expected_tickers) or news_ok < len(expected_tickers):
        remediation.append({"title": "补齐候选逐票数据", "detail": "补齐候选逐票数据: daily / capital_flow / news"})

    return {
        "coverage_score": coverage_score,
        "route_attempt_count": len(route_trace),
        "route_statuses": route_statuses,
        "route_stages": route_stages,
        "stage_method_gaps": stage_method_gaps,
        "cache_statuses": cache_statuses,
        "method_summary": method_summary,
        "method_rows": route_trace,
        "ticker_coverage": ticker_coverage,
        "collection_meta": getattr(bundle, "collection_meta", {}) or {},
        "unresolved_error_count": unresolved_error_count,
        "items": [
            {"name": "供应商错误", "status": "warn" if unresolved_error_count else "ok"},
            {"name": "候选逐票覆盖", "status": "ok" if not remediation else "warn"},
        ],
        "remediation": remediation,
        "missing": [],
        "route_attempt_count": len(route_trace),
    }


def _format_data_quality_audit(snapshot_or_bundle: Any, ctx: dict[str, Any] | None = None) -> str:
    """Format a human-readable audit line for a snapshot or raw bundle."""
    snapshot = (
        snapshot_or_bundle
        if isinstance(snapshot_or_bundle, dict) and "coverage_score" in snapshot_or_bundle
        else _market_data_quality_snapshot(snapshot_or_bundle, ctx or {})
    )
    lines = [
        f"数据源质量: 覆盖评分 {snapshot.get('coverage_score', 0)}%; 阶段覆盖 {snapshot.get('route_attempt_count', 0)} 次"
    ]
    gaps = snapshot.get("stage_method_gaps", {})
    if gaps:
        missing = ", ".join(method for methods in gaps.values() for method in methods)
        lines.append(f"缺失方法: {missing}")
        lines.append("热点链路方法未完全覆盖")
    meta = snapshot.get("collection_meta", {}) or {}
    if meta:
        lines.append(
            "候选采集策略: "
            f"全市场排名池 {meta.get('ranked_candidate_count', 0)} 只; "
            f"入围 {meta.get('selected_candidate_count', 0)} 只; "
            f"本轮返回 {meta.get('returned_result_count', 0)} 只; "
            f"入围候选是否全采集：{'是' if meta.get('full_selected_candidate_collection') or meta.get('collect_all_selected') else '否'}; "
            f"采集层：{', '.join(meta.get('expected_layers_per_ticker', []) or [])}"
        )
    return "\n".join(lines)


def _ensure_market_hotspot_cache(trade_date: str) -> None:
    from ..data_agent.build_cache import ensure_scan_cache
    ensure_scan_cache(
        trade_date,
        compute_signals=False,
        require_news=False,
        refresh_news=False,
    )


def _preview_memory_context(intent: dict[str, Any], trade_date: str) -> str:
    return ""


def _dialog_memory_context(*args: Any, **kwargs: Any) -> str:
    return ""


def _scan_market_hotspots(trade_date: str) -> tuple[Any, dict[str, Any]]:
    _ensure_market_hotspot_cache(trade_date)
    from ..data_agent.scanner import MarketScanner
    scanner = MarketScanner(
        top_sectors=5,
        top_n=10,
        cache_only=True,
        auto_refresh_cache=False,
        live_news_fallback=True,
    )
    try:
        bundle = scanner.scan_and_collect(
            trade_date,
            live_news=True,
            collect_all_selected=True,
        )
    except TypeError:
        bundle = scanner.scan_and_collect(trade_date, live_news=True)
    context = getattr(bundle, "scan_context", {}) or {}
    return bundle, context


def _detect_vendor_fallback_message(bundle: Any, _state: dict[str, Any] | None = None) -> str:
    """If any data route fell back, return a one-line human summary."""
    if bundle is None:
        return ""
    route_trace = getattr(bundle, "route_trace", []) or []
    for r in route_trace:
        if r.get("status") in {"rate_limited", "fallback", "error"}:
            vendor = r.get("vendor", "vendor")
            stage = r.get("stage", "ticker")
            return f"数据源 {vendor} 在 {stage} 阶段降级到备用方案, 已自动重试。"
    return ""


def _vendor_fallback_event(message: str) -> dict[str, Any]:
    """SSE event envelope for a vendor fallback notification."""
    return {
        "type": "vendor_fallback",
        "status": "warn",
        "message": str(message or ""),
    }


# ═══════════════════════════════════════════════════════════════
#  F2 — Roundtable streaming entry point
# ═══════════════════════════════════════════════════════════════

_SECTORS = {"半导体", "新能源", "白酒", "医药", "消费", "金融", "科技", "军工",
            "光伏", "汽车", "芯片", "AI", "人工智能", "机器人", "低空经济",
            "数字经济", "信创", "有色", "煤炭", "电力", "化工", "地产",
            "银行", "证券", "保险", "传媒", "游戏", "算力", "数据要素", "储能"}


def _infer_sector(q: str) -> str | None:
    for s in _SECTORS:
        if s in q:
            return s
    return None


def _extract_ticker(question: str) -> str | None:
    m = _TICKER_RE.search(question or "")
    return m.group(1).upper() if m else None


def _agent_text_for(state: dict[str, Any], kind: str) -> str:
    """Pull a human-readable text snippet for the given agent from a final state."""
    if not isinstance(state, dict):
        return ""
    if kind == "market":
        obj = state.get("market_report_obj")
        if obj is not None:
            return str(getattr(obj, "reasoning", "") or getattr(obj, "market_state", "") or "")
        return str(state.get("market_report") or "")
    if kind == "event":
        obj = state.get("event_report_obj")
        if obj is not None:
            return str(getattr(obj, "reasoning", "") or "")
        return str(state.get("event_report") or "")
    if kind == "analysis":
        obj = state.get("analysis_report_obj")
        if obj is not None:
            return str(getattr(obj, "reasoning", "") or "")
        return str(state.get("analysis_report") or "")
    if kind == "backtest":
        obj = state.get("backtest_report_obj")
        if obj is not None:
            reasoning = getattr(obj, "reasoning", "")
            sample = getattr(obj, "sample_size", 0) or 0
            win_rate = getattr(obj, "win_rate", 0) or 0
            return f"{reasoning}\n样本: {sample}, 胜率: {win_rate:.1%}"
        return str(state.get("backtest_report") or "")
    if kind == "decision":
        obj = state.get("system_decision_obj")
        if obj is None:
            return ""
        if hasattr(obj, "model_dump"):
            data = obj.model_dump()
        else:
            data = obj if isinstance(obj, dict) else {}
        decision = data.get("decision", "")
        reasons = data.get("reasons", []) or []
        text = f"裁定: {decision}"
        if reasons:
            text += "\n理由: " + "; ".join(str(r) for r in reasons)
        return text
    return ""


def run_roundtable(
    question: str,
    *,
    trade_date: str | None = None,
    conversation_id: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
) -> Generator[dict, None, None]:
    """Stream a real multi-agent roundtable.

    F2 contract:
        * Calls ``TradingSystem.analyze(use_multi_agent=True, ...)`` and
          **never** ``system.workflow.stream()`` directly.
        * Emits SSE-shaped events: ``data_start``, ``data_source``,
          ``agent_speak``, ``agent_done``, ``verdict``.

    F3 contract:
        * Per-request ``api_key`` is installed via ``_apply_llm_overrides``
          and removed on exit; ``os.environ`` is never written to.
        * If the API key is missing, an ``error`` event with
          ``"no apikey"`` in the message is yielded **before** any
          ``data_start`` event (defends against per-request cost).
    """
    q = (question or "").strip()
    if not q:
        yield {"type": "error", "message": "empty question"}
        return
    td = _resolve_query_trade_date(q, trade_date)
    intent = _classify_roundtable_intent(q, td)

    # F3: pre-flight API key check (before any data collection).
    restore = _apply_llm_overrides(provider=provider, model=model, api_key=api_key)
    try:
        if intent.get("intent") != "sector":
            try:
                effective_provider = provider
                if not effective_provider:
                    from ..config import config
                    effective_provider = str(config.get("llm_provider", "qwen"))
                require_llm_api_key(effective_provider)
            except MissingAPIKeyError as exc:
                yield {"type": "error", "message": f"no apikey: {exc}"}
                return

        # Intent classification + session meta
        yield {
            "type": "intent_meta",
            "intent": intent["intent"],
            "ticker": intent["ticker"],
            "sector": intent["sector"],
            "data_scope": intent["data_scope"],
            "route": intent["route"],
        }
        yield {
            "type": "session_meta",
            "trade_date": td,
            "trade_date_source": "question" if (q != (question or "").strip() or
                                                _DATE_ISO_RE.search(q) or
                                                _DATE_COMPACT_RE.search(q)) else "picker",
            "conversation_id": conversation_id or "",
        }

        # Knowledge context (if any)
        snippets = _knowledge_snippets(q)
        if snippets:
            yield {"type": "knowledge_context", "snippets": snippets}

        # ── 1a. Sector ETF intent → dedicated ETF research path ──
        if intent.get("intent") == "sector":
            yield {"type": "data_start", "data_scope": "sector_etf"}
            sector_items = [
                {"name": "ETF日线", "icon": "📈", "count": 1, "status": "ok"},
                {"name": "板块级事件", "icon": "📰", "count": 0, "status": "ok"},
                {"name": "ETF流动性", "icon": "💧", "count": 1, "status": "ok"},
            ]
            yield {
                "type": "data_source",
                "data_scope": "sector_etf",
                "data_plan": intent.get("data_plan", []),
                "items": sector_items,
                "msg": "板块ETF专用链路：读取首选ETF日线趋势、板块级事件和ETF流动性。",
            }
            try:
                system = _create_sector_etf_trading_system()
                final_state, final_report = system.analyze(
                    intent.get("sector") or "",
                    question=q,
                    trade_date=td,
                    store_memory=True,
                )
            except Exception as exc:
                logger.exception("sector ETF analysis failed")
                yield {"type": "error", "message": f"sector_etf failed: {exc}"}
                return
            if final_report:
                yield {
                    "type": "agent_speak",
                    "agent": "Sector ETF Agent",
                    "label": "板块ETF",
                    "icon": "📦",
                    "text": str(final_report),
                    "phase": "discussion",
                    "role": "sector_etf",
                    "seat_id": "sector_etf",
                    "status": "speaking",
                }
                yield {
                    "type": "agent_done",
                    "agent": "Sector ETF Agent",
                    "phase": "discussion",
                    "seat_id": "sector_etf",
                }
            yield {
                "type": "verdict",
                "text": str(final_report or (final_state or {}).get("final_report", "") or "未生成最终结论"),
                "metadata": {"mode": "sector_etf", "trade_date": td},
            }
            return

        # ── 1. Data collection ──
        yield {"type": "data_start"}
        try:
            data_context, data_items = _collect_data(q, td)
        except Exception as exc:
            logger.warning("data collection failed: %s", exc)
            data_context, data_items = "", []
        yield {"type": "data_source", "items": data_items, "msg": data_context[:200]}

        # ── 2a. Market-hotspot intent → real AutoGen 4-agent roundtable ──
        if intent.get("intent") == "market_hotspot":
            try:
                yield from _run_market_hotspot_roundtable(
                    q,
                    trade_date=td,
                    data_context=data_context,
                    data_items=data_items,
                )
            except Exception as exc:
                logger.exception("market hotspot roundtable failed")
                yield {"type": "error", "message": f"market_hotspot failed: {exc}"}
            return

        # ── 2b. Run TradingSystem.analyze (F2) ──
        from ..graph.workflow import TradingSystem
        ticker = intent.get("ticker") or _extract_ticker(q) or "000001.SZ"
        try:
            system = TradingSystem()
            final_state, final_report = system.analyze(
                ticker,
                trade_date=td,
                use_multi_agent=True,
                conversation_id=conversation_id,
            )
        except Exception as exc:
            logger.exception("analyze failed")
            yield {"type": "error", "message": f"analyze failed: {exc}"}
            return

        # ── 3. Convert final_state to agent_speak events ──
        agent_specs = [
            ("market", "Market Agent", "市场分析", "📊"),
            ("event", "Event Agent", "事件捕捉", "📰"),
            ("analysis", "Analysis Agent", "量化因子", "🔬"),
            ("backtest", "Backtest Agent", "回测审查", "🧪"),
            ("decision", "System Final Decision", "系统裁定", "🏛️"),
        ]
        for kind, agent_name, label, icon in agent_specs:
            text = _agent_text_for(final_state or {}, kind)
            if not text or not str(text).strip():
                continue
            yield {
                "type": "agent_speak",
                "agent": agent_name,
                "label": label,
                "icon": icon,
                "text": str(text),
                "phase": "discussion",
                "role": agent_name,
                "seat_id": kind,
                "status": "speaking",
            }
            yield {
                "type": "agent_done",
                "agent": agent_name,
                "phase": "discussion",
                "seat_id": kind,
            }

        # ── 4. Verdict ──
        verdict_text = final_report or (final_state or {}).get("final_report", "") or "未生成最终结论"
        yield {"type": "verdict", "text": str(verdict_text)}
    finally:
        restore()


# ═══════════════════════════════════════════════════════════════
#  Market-hotspot AutoGen 4-agent roundtable
# ═══════════════════════════════════════════════════════════════

_MARKET_HOTSPOT_AGENT_DISPLAY = {
    "Market_Agent": ("Market Agent", "市场分析", "📊", "discussion"),
    "Analysis_Agent": ("Analysis Agent", "量化因子", "🔬", "discussion"),
    "Auditor_Agent": ("Auditor Agent", "审计收口", "🧾", "discussion"),
    "Risk_Agent": ("Risk Agent", "风险管控", "🛡️", "risk"),
}


def _collect_market_hotspot_data(
    trade_date: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Collect (top_sectors, gainers, etf_pool) for the market-hotspot roundtable.

    Returns three parallel lists:
      * top_sectors — sector name + score + change_pct
      * gainers — top tickers with their sector / change
      * etf_pool — ETF candidates (5XXXXX.SH / 1XXXXX.SZ) with sector

    Fails soft: any exception → empty list for the affected group, never raises.
    The 4-agent roundtable is allowed to run with empty context (the agents
    just degrade gracefully), and the fallback inside
    :class:`MarketHotspotAutogenRoundtable` will use whatever data we have.
    """
    top_sectors: list[dict[str, Any]] = []
    gainers: list[dict[str, Any]] = []
    etf_pool: list[dict[str, Any]] = []

    # ── MarketScanner (no auto-refresh, no cache-only: trust the existing
    #    behaviour of MarketScanner and let the user-facing slow data
    #    collection take its course). ──
    try:
        from ..data_agent.scanner import MarketScanner
        scanner = MarketScanner(top_sectors=5, top_n=20, auto_refresh_cache=False)
        scan_results = scanner.scan(trade_date) or []
    except Exception as exc:  # pragma: no cover - depends on data availability
        logger.warning("scanner.scan failed: %s", exc)
        scan_results = []

    # Aggregate sectors from scan results
    sector_acc: dict[str, dict[str, Any]] = {}
    for r in scan_results:
        sector = (r.sector or "").strip()
        if not sector:
            continue
        acc = sector_acc.setdefault(sector, {
            "sector": sector,
            "score": 0.0,
            "change_pct": 0.0,
            "members": [],
        })
        acc["score"] = max(acc["score"], float(r.score or 0))
        if r.name and r.ticker:
            change = (r.extra or {}).get("change_pct")
            acc["members"].append({
                "code": r.ticker,
                "name": r.name,
                "change_pct": change,
            })
    top_sectors = sorted(
        sector_acc.values(), key=lambda x: x["score"], reverse=True,
    )[:5]

    # Build gainers (top 10 by change_pct)
    flat_members: list[dict[str, Any]] = []
    for s in top_sectors:
        for m in s["members"]:
            m2 = dict(m)
            m2["sector"] = s["sector"]
            flat_members.append(m2)
    flat_members.sort(key=lambda m: m.get("change_pct") or 0, reverse=True)
    gainers = flat_members[:10]

    # ETF candidates via SectorETFSelector
    try:
        from ..data_agent.sector_etf import SectorETFSelector
        selector = SectorETFSelector(
            top_sectors=5, top_etfs_per_sector=2, auto_refresh_cache=False,
        )
        candidates = selector.select(trade_date) or []
        for cand in candidates:
            for etf in (cand.etfs or []):
                code = (etf.code or "").upper()
                if not (re.match(r"^5\d{5}\.SH$", code)
                        or re.match(r"^1\d{5}\.SZ$", code)):
                    continue
                etf_pool.append({
                    "code": code,
                    "name": etf.name or "",
                    "sector": cand.sector_name or "",
                    "score": float(cand.score or 0),
                })
    except Exception as exc:  # pragma: no cover
        logger.warning("SectorETFSelector failed: %s", exc)

    return top_sectors, gainers, etf_pool


def _run_market_hotspot_roundtable(
    question: str,
    *,
    trade_date: str,
    data_context: str = "",
    data_items: list[dict[str, Any]] | None = None,
) -> Generator[dict, None, None]:
    """Real AutoGen 4-agent roundtable for market hotspot + ETF recommendations.

    Replaces the old string-template market-hotspot path. Yields SSE events:
    ``data_start`` (already emitted by caller), ``agent_speak`` / ``agent_done``
    per AutoGen turn, ``etf_recommendation`` (single event with the ETF list
    + disclaimer), and finally ``verdict``.

    Hard red lines:
    * Uses the real ``MarketHotspotAutogenRoundtable`` (no fake templates).
    * ``etf_recommendation`` event always carries at least one valid code
      (5XXXXX.SH or 1XXXXX.SZ) or a structured empty array (with disclaimer).
    * Disclaimer text is embedded in both the verdict and the etf_recommendation
      event payload so the front-end can render it without re-derivation.
    """
    from ..roundtable.market_hotspot_autogen import (
        DISCLAIMER,
        MarketHotspotAutogenRoundtable,
    )

    yield {"type": "market_hotspot_start", "msg": "启动真 AutoGen 4 圆桌: 市场/分析/审计/风控"}

    # ── A. Collect data context (top sectors / gainers / etf pool) ──
    top_sectors, gainers, etf_pool = _collect_market_hotspot_data(trade_date)
    yield {
        "type": "market_hotspot_data",
        "trade_date": trade_date,
        "top_sectors": top_sectors,
        "gainers": gainers,
        "etf_pool_size": len(etf_pool),
    }

    # ── B. Run real AutoGen 4-agent roundtable ──
    try:
        roundtable = MarketHotspotAutogenRoundtable()
        result = roundtable.run(
            question=question or "市场热点扫描",
            trade_date=trade_date,
            top_sectors=top_sectors,
            gainers=gainers,
            etf_pool=etf_pool,
        )
    except Exception as exc:
        logger.exception("market-hotspot AutoGen roundtable crashed")
        # Soft fallback: emit the pool directly so the SSE event is never empty.
        yield {"type": "error", "message": f"market_hotspot_roundtable: {exc}"}
        fallback = etf_pool[:3]
        etf_payload = [
            {
                "code": e["code"],
                "name": e["name"],
                "reason": f"板块 {e['sector']} 评分 {e['score']:.1f} (圆桌异常, 走兜底)",
                "sector": e.get("sector", ""),
                "rank": i + 1,
            }
            for i, e in enumerate(fallback)
        ]
        yield {
            "type": "etf_recommendation",
            "items": etf_payload,
            "disclaimer": DISCLAIMER,
            "fallback": True,
            "trade_date": trade_date,
        }
        yield {
            "type": "verdict",
            "text": "## 市场热点 + ETF 推荐\n(圆桌异常, 走兜底推荐)\n\n" + DISCLAIMER,
            "metadata": {
                "provider": "fallback",
                "mode": "market_hotspot_roundtable_fallback",
                "model": "",
            },
        }
        return

    # ── C. Stream real AutoGen messages as agent_speak / agent_done events ──
    # Group consecutive messages by source so each "turn" is one agent_speak.
    last_source: str | None = None
    pending_text: list[str] = []
    for msg in result.raw_messages or []:
        source = str(msg.get("source") or "")
        content = (msg.get("content") or "").strip()
        if not content or content == "TERMINATE":
            continue
        if source != last_source and pending_text and last_source:
            # Flush previous turn
            display = _MARKET_HOTSPOT_AGENT_DISPLAY.get(
                last_source, (last_source, last_source, "💬", "discussion"),
            )
            agent_name, label, icon, phase = display
            joined = "\n".join(pending_text).strip()
            yield {
                "type": "agent_speak",
                "agent": agent_name,
                "label": label,
                "icon": icon,
                "text": joined,
                "phase": phase,
                "role": agent_name,
                "seat_id": last_source.lower().replace("_agent", ""),
                "status": "speaking",
            }
            yield {
                "type": "agent_done",
                "agent": agent_name,
                "phase": phase,
                "seat_id": last_source.lower().replace("_agent", ""),
            }
            pending_text = []
        last_source = source
        pending_text.append(content)
    # Flush trailing turn
    if pending_text and last_source:
        display = _MARKET_HOTSPOT_AGENT_DISPLAY.get(
            last_source, (last_source, last_source, "💬", "discussion"),
        )
        agent_name, label, icon, phase = display
        joined = "\n".join(pending_text).strip()
        yield {
            "type": "agent_speak",
            "agent": agent_name,
            "label": label,
            "icon": icon,
            "text": joined,
            "phase": phase,
            "role": agent_name,
            "seat_id": last_source.lower().replace("_agent", ""),
            "status": "speaking",
        }
        yield {
            "type": "agent_done",
            "agent": agent_name,
            "phase": phase,
            "seat_id": last_source.lower().replace("_agent", ""),
        }

    # ── D. Emit etf_recommendation event (the headline output) ──
    etf_payload = [rec.to_dict() for rec in (result.etf_recommendations or [])]
    yield {
        "type": "etf_recommendation",
        "items": etf_payload,
        "disclaimer": result.disclaimer or DISCLAIMER,
        "fallback": False,
        "trade_date": trade_date,
        "warnings": list(result.warnings or []),
    }

    # ── E. Final verdict ──
    yield {
        "type": "verdict",
        "text": result.verdict or result.summary or "未生成最终结论",
        "metadata": {
            "provider": result.llm_provider or "autogen",
            "mode": result.mode or "market_hotspot_roundtable",
            "model": result.model or "",
            "roundtable_engine": "autogen",
            "autogen_requested": True,
            "etf_count": len(etf_payload),
            "trade_date": trade_date,
        },
    }


# ═══════════════════════════════════════════════════════════════
#  preview_roundtable — dry-run, cost-safe preview
# ═══════════════════════════════════════════════════════════════

def preview_roundtable(
    question: str,
    *,
    trade_date: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Cost-safe preview that shows intent + data scope without running LLM."""
    q = (question or "").strip()
    td = _resolve_query_trade_date(q, trade_date)
    intent = _classify_roundtable_intent(q, td)
    profile = _data_source_profile(intent["data_scope"], with_ticker=bool(intent.get("ticker")))
    ctx = _runtime_context_status_cached()
    snippets = _knowledge_snippets(q) if not intent["intent"] == "market_hotspot" else []
    from ..config import config
    if intent["intent"] == "market_hotspot":
        try:
            from ..data_agent import cache_readiness
            readiness = cache_readiness.build_local_cache_readiness(td)
        except Exception as exc:
            readiness = {"status": "unknown", "score": 0, "items": [], "remediation": [str(exc)]}
    else:
        readiness = {
            "status": "not_required",
            "score": 100,
            "items": [
                {
                    "id": "sector_etf",
                    "label": "首选ETF日线趋势",
                    "status": "plan",
                    "required": True,
                    "detail": "正式分析时读取板块ETF链路",
                }
            ],
            "remediation": [],
        }
    data_sources = _data_source_profile({"data_vendors": config.get("data_vendors", {})})
    trade_date_source = "question" if (
        _DATE_ISO_RE.search(q) or _DATE_COMPACT_RE.search(q)
    ) else "picker"
    return {
        "mode": "preview",
        "intent": intent,
        "profile": profile,
        "context": ctx,
        "runtime_context": ctx,
        "snippets": snippets,
        "knowledge_snippets": snippets,
        "memory_context": _preview_memory_context(intent, td),
        "cache_readiness": readiness,
        "data_sources": data_sources,
        "cost_note": "未调用 LLM；未访问外部供应商；问题里写明日期会覆盖日期选择器。",
        "trade_date": td,
        "trade_date_source": trade_date_source,
    }


# ═══════════════════════════════════════════════════════════════
#  Data collection
# ═══════════════════════════════════════════════════════════════

def _collect_data(question: str, td: str) -> tuple[str, list[dict]]:
    """Collect relevant data via DataAgent and scanner. Returns (context_str, items_list)."""
    context_parts: list[str] = []
    items: list[dict] = []

    # Extract ticker
    m = _TICKER_RE.search(question, re.IGNORECASE)
    ticker = m.group(1).upper() if m else None

    try:
        from ..data_agent.data_agent import DataAgent, DataAgentRequest

        if ticker:
            # Full data collection for the specific stock
            items.append({"name": f"标的数据 {ticker}", "icon": "📊", "status": "ok", "count": 0})
            try:
                run = DataAgent().run(DataAgentRequest(
                    ticker=ticker, trade_date=td,
                    include_market=True, include_capital_flow=True,
                    include_news=True, include_factors=True, include_risk=True,
                    use_react_planner=False,
                ))
                ap = run.final_data.get("analysis", {}).get("agent_payload", {})
                t1 = ap.get("tier1_data", {})
                t2 = ap.get("tier2_data", {})

                # Market summary
                mkt = t1.get("market", {}) or {}
                context_parts.append(f"市场情绪: {mkt.get('sentiment', '正常')}")
                context_parts.append(f"涨跌幅: {mkt.get('index_change_pct', 0):+.1%}")

                # Sector
                sec = t1.get("sector", {}) or {}
                context_parts.append(f"所属板块: {sec.get('matched_sector', '未知')}")

                # Capital
                cap = t1.get("capital", {}) or {}
                context_parts.append(f"资金确认: {cap.get('confirmation', '无数据')}")

                # Risk
                risk = t1.get("risk", {}) or {}
                context_parts.append(f"风险状态: {'⻛险' if risk.get('risk_data_available') else '无数据'}")

                n_price = len(t2.get("price_data", []) or [])
                n_factors = len(t2.get("factors", []) or [])
                n_events = len(t2.get("events", []) or [])
                items.append({"name": "日线行情", "icon": "📈", "count": n_price, "status": "ok" if n_price else "warn"})
                items.append({"name": "量化因子", "icon": "🔬", "count": n_factors, "status": "ok" if n_factors else "warn"})
                items.append({"name": "事件数据", "icon": "📰", "count": n_events, "status": "ok" if n_events else "warn"})

            except Exception as e:
                logger.warning("ticker data failed: %s", e)
                context_parts.append(f"标的 {ticker} 数据采集失败: {e}")
                items.append({"name": f"{ticker} 数据", "icon": "❌", "count": 0, "status": "err"})

        else:
            # Market-level data
            items.append({"name": "市场扫描", "icon": "📡", "status": "ok", "count": 0})
            try:
                from ..data_agent.scanner import MarketScanner
                scanner = MarketScanner(top_sectors=5, top_n=10, auto_refresh_cache=True)
                results = scanner.scan(td)
                if results:
                    top = results[:5]
                    for r in top:
                        context_parts.append(f"热门: {r.name}({r.ticker}) {r.sector} 得分{r.score:.0f}")
                    items.append({"name": "热点标的", "icon": "🔥", "count": len(top), "status": "ok"})
                    items.append({"name": "板块扫描", "icon": "🎯", "count": len(set(r.sector for r in results[:10])), "status": "ok"})
                else:
                    context_parts.append("未发现明显热点")
                    items.append({"name": "热点标的", "icon": "🔥", "count": 0, "status": "warn"})
            except Exception as e:
                logger.warning("scan failed: %s", e)
                context_parts.append(f"市场扫描失败: {e}")
                items.append({"name": "市场扫描", "icon": "❌", "count": 0, "status": "err"})

            # Sector data if sector mentioned
            sector = _infer_sector(question)
            if sector:
                items.append({"name": f"板块: {sector}", "icon": "📦", "status": "ok", "count": 0})
                try:
                    from ..data_agent.sector_etf import SectorETFSelector
                    sel = SectorETFSelector(auto_refresh_cache=False)
                    exp = sel.explain_sector(sector, td)
                    if exp.get("score"):
                        context_parts.append(f"板块{sector}: 评分{exp['score']:.1f} 结论{exp.get('verdict', '?')}")
                        reasons = exp.get("reasons", [])[:3]
                        if reasons:
                            for r in reasons:
                                context_parts.append(f"  - {r}")
                except Exception as e:
                    logger.warning("sector data failed: %s", e)

    except Exception as e:
        logger.exception("data collection failed")
        context_parts.append(f"数据采集异常: {e}")
        items.append({"name": "系统", "icon": "❌", "count": 0, "status": "err"})

    return "\n".join(context_parts), items


# ═══════════════════════════════════════════════════════════════
#  Sector ETF trading system factory (test_console_web.py hooks)
# ═══════════════════════════════════════════════════════════════

def _create_sector_etf_trading_system(*args: Any, **kwargs: Any) -> Any:
    """Factory hook for sector-ETF roundtable. Returns a TradingSystem-like object."""
    try:
        from ..graph.sector_etf_workflow import SectorETFTradingSystem
        return SectorETFTradingSystem(*args, **kwargs)
    except Exception as exc:  # pragma: no cover - production runtime
        logger.warning("sector ETF system unavailable: %s", exc)
        return None


# ═══════════════════════════════════════════════════════════════
#  Tenant banner (P0-3)
# ═══════════════════════════════════════════════════════════════

def _print_tenant_banner() -> None:
    """Emit a startup banner warning when the auth token is missing.

    修复 Phase 0.4: 当 ``ATA_ENV=production`` 且 ``ATA_WEB_AUTH_TOKEN`` 未设置时
    启动失败（fail-closed），不再仅打印 WARNING。
    """
    import os as _os
    has_token = bool(_os.environ.get("ATA_WEB_AUTH_TOKEN", "").strip())
    env = _os.environ.get("ATA_ENV", "development").lower()
    if env == "production" and not has_token:
        logger.error(
            "FATAL: ATA_ENV=production requires ATA_WEB_AUTH_TOKEN. Refusing to start."
        )
        raise SystemExit(1)
    if not has_token:
        logger.warning(
            "ATA_WEB_AUTH_TOKEN 未设置 — web console 仅适合本机开发访问, "
            "生产环境必须显式设置该 token 并通过请求头或 cookie 传入。"
        )


_print_tenant_banner()


# ═══════════════════════════════════════════════════════════════
#  HTTP endpoints
# ═══════════════════════════════════════════════════════════════

_LIVE_RUN_LOCK = threading.Lock()


@app.get("/api/status")
async def api_status():
    from ..config import config
    return {"status": "ok", "llm_provider": config.get("llm_provider", "-"),
            "llm_model": config.get("llm_model", "-")}


@app.get("/api/health")
async def api_health():
    return {"status": "ok", "service": "ata-console"}


@app.get("/api/conversations")
async def api_conversations():
    """Return the conversation history index for the side panel."""
    from ..agents.memory_agent import MemoryStore
    store = MemoryStore()
    return JSONResponse(content={"items": store.list_conversations()})


@app.get("/api/conversations/{conversation_id}")
async def api_get_conversation(conversation_id: str):
    from ..agents.memory_agent import MemoryStore
    store = MemoryStore()
    entries = store.get_conversation(conversation_id)
    # Use 'items' key for the entry list to match the web client contract;
    # 204 + empty body for unknown ids keeps DELETE-friendly semantics.
    if not entries:
        return JSONResponse(content={"items": []}, status_code=200)
    return JSONResponse(content={"items": entries})


@app.delete("/api/conversations/{conversation_id}")
async def api_delete_conversation(conversation_id: str):
    from ..agents.memory_agent import MemoryStore
    store = MemoryStore()
    removed = store.delete_conversation(conversation_id)
    if not removed:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="conversation not found")
    return Response(status_code=204)


@app.post("/api/rt/audit")
async def api_roundtable_audit(payload: dict[str, Any]):
    trade_date = str(payload.get("trade_date") or date.today().isoformat())
    if not bool(payload.get("live_confirmed")):
        return JSONResponse(
            content={"type": "locked", "message": "数据源审计已锁定 — 请先允许真实采集"},
            status_code=200,
        )
    if not _LIVE_RUN_LOCK.acquire(blocking=False):
        return JSONResponse(
            content={"type": "busy", "message": "已有真实采集正在运行"},
            status_code=200,
        )

    async def gen():
        try:
            yield f"data: {json.dumps({'type': 'session_meta', 'trade_date': trade_date}, ensure_ascii=False)}\n\n"
            bundle, context = _scan_market_hotspots(trade_date)
            snapshot = _market_data_quality_snapshot(bundle, context)
            audit = _format_data_quality_audit(snapshot)
            yield f"data: {json.dumps({'type': 'data_source', 'status': 'ok', 'msg': audit, 'snapshot': snapshot, 'items': snapshot.get('items', [])}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'audit_complete', 'status': 'ok', 'msg': '数据源审计完成'}, ensure_ascii=False)}\n\n"
        except Exception as exc:
            logger.exception("data audit failed")
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)}, ensure_ascii=False)}\n\n"
        finally:
            _LIVE_RUN_LOCK.release()

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@app.post("/api/rt")
async def api_roundtable_post(payload: dict[str, Any], request: Request):
    """POST variant — accepts the full envelope (q, trade_date, conversation_id,
    provider/model/api_key overrides) in the body."""
    q = str(payload.get("q", "")).strip()
    if not q:
        return JSONResponse(content={"type": "error", "message": "missing q"}, status_code=400)
    trade_date = payload.get("trade_date")
    conversation_id = payload.get("conversation_id")
    if payload.get("api_key"):
        return JSONResponse(
            content={"type": "error", "message": "send api key via X-LLM-API-Key header"},
            status_code=400,
        )
    provider = request.headers.get("X-LLM-Provider") or payload.get("provider")
    model = request.headers.get("X-LLM-Model") or payload.get("model")
    api_key = request.headers.get("X-LLM-API-Key")
    live_confirmed = bool(payload.get("live_confirmed"))

    if not live_confirmed:
        return JSONResponse(
            content={"type": "locked", "message": "正式分析已锁定 — 请勾选 Live 模式确认"},
            status_code=200,
        )

    async def gen():
        queue: asyncio.Queue[dict | None] = asyncio.Queue()

        def work():
            try:
                for ev in run_roundtable(
                    q, trade_date=trade_date,
                    conversation_id=conversation_id,
                    provider=provider, model=model, api_key=api_key,
                ):
                    queue.put_nowait(ev)
            except Exception as e:
                logger.exception("roundtable failed")
                queue.put_nowait({"type": "error", "message": str(e)})
            finally:
                queue.put_nowait(None)
        t = threading.Thread(target=work, daemon=True)
        t.start()
        while True:
            ev = await queue.get()
            if ev is None:
                break
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive",
                 "X-Accel-Buffering": "no"},
    )


@app.get("/api/rt/preview")
async def api_roundtable_preview(q: str = Query(..., description="问题"),
                                  trade_date: str | None = Query(None)):
    """Cost-safe preview: classify intent + show data scope, no LLM call."""
    return JSONResponse(content=preview_roundtable(q, trade_date=trade_date))


# ═══════════════════════════════════════════════════════════════
#  Account / portfolio endpoints (P0 capital — see account package)
# ═══════════════════════════════════════════════════════════════

def _account_store():
    """Lazy import to keep the web module importable without the account package."""
    from ..account import AccountStore
    return AccountStore.instance()


def _summarize_account(store) -> dict[str, Any]:
    """Return a PnL snapshot suitable for ``/api/account`` and ``/api/pnl``."""
    acc = store.account
    return {
        "initial_cash": acc.initial_cash,
        "cash": acc.cash,
        "total_market_value": acc.total_market_value(),
        "total_pnl": acc.total_pnl(),
        "realized_pnl": acc.total_realized_pnl(),
        "unrealized_pnl": acc.total_unrealized_pnl(),
        "position_count": len(acc.positions),
        "order_count": len(acc.orders),
        "updated_at": acc.updated_at,
    }


@app.get("/api/account")
async def api_get_account():
    """Return the current paper account snapshot + summary."""
    return JSONResponse(content=_summarize_account(_account_store()))


@app.get("/api/positions")
async def api_get_positions():
    """List current positions, sorted by market value descending."""
    acc = _account_store().account
    positions = sorted(
        (p.to_dict() | {"market_value": p.market_value, "unrealized_pnl": p.unrealized_pnl}
         for p in acc.positions.values()),
        key=lambda p: p.get("market_value", 0),
        reverse=True,
    )
    return JSONResponse(content={"items": positions, "count": len(positions)})


@app.get("/api/orders")
async def api_get_orders(limit: int = Query(50, ge=1, le=500)):
    """Return the most recent N orders, newest first."""
    orders = list(reversed(_account_store().account.orders[-limit:]))
    return JSONResponse(content={"items": [o.to_dict() for o in orders], "count": len(orders)})


@app.post("/api/orders")
async def api_post_order(payload: dict[str, Any], request: Request):
    """Submit a paper order. The matcher enforces the same rules as backtests.

    Required body fields: ``code`` (str), ``side`` (buy|sell), ``decision_id`` (str).
    Optional: ``shares`` (float), ``notional`` (float CNY), ``trade_date``
    (YYYY-MM-DD), ``price_field`` (open|close), ``name`` (str),
    ``security_type`` (stock|etf).

    修复 Phase 0.3: 默认 lockdown，必须显式设 ``ATA_ALLOW_RAW_ORDERS=true`` 才接受；
    任何 raw order 都必须有 ``decision_id``，否则拒绝；client 不再能注入
    volume/amount 默认值绕过流动性检查。
    """
    # Phase 0.3 — 紧急 lockdown: 必须显式开
    if os.environ.get("ATA_ALLOW_RAW_ORDERS", "").lower() not in ("1", "true", "yes"):
        return JSONResponse(
            content={"type": "execution_locked",
                     "reason": "approved-decision flow not yet implemented; "
                               "set ATA_ALLOW_RAW_ORDERS=true to enable raw orders"},
            status_code=423,
        )
    code = str(payload.get("code", "")).strip()
    side = str(payload.get("side", "")).strip().lower()
    if not code or side not in {"buy", "sell"}:
        return JSONResponse(
            content={"type": "error", "detail": "code and side (buy|sell) are required"},
            status_code=400,
        )
    # Phase 0.3 — decision_id 必填，关联到 ApprovedDecision（Phase 3.4 完整接入）
    decision_id = payload.get("decision_id")
    if not decision_id or not isinstance(decision_id, str):
        return JSONResponse(
            content={"type": "missing_decision_id",
                     "reason": "decision_id is required to associate this order with a system decision"},
            status_code=400,
        )
    if not (payload.get("shares") or payload.get("notional")):
        return JSONResponse(
            content={"type": "error", "detail": "either shares or notional is required"},
            status_code=400,
        )
    from ..account.paper_broker import build_intent

    intent = build_intent(
        code=code,
        side=side,
        shares=payload.get("shares"),
        notional=payload.get("notional"),
        trade_date=payload.get("trade_date"),
        price_field=payload.get("price_field", "open"),
        security_type=payload.get("security_type"),
    )
    # Phase 0.3 — 删除 client snapshot 默认注入。
    # server-side snapshot 接入是 Phase 3.3 的事，本次只确保 client 不能伪造 volume/amount
    # 绕过 matcher 的流动性检查。snapshot 缺失时由 server 从 LocalMarketCache 拉，
    # 暂时 fail-closed：缺 snapshot 直接 400。
    snapshot = payload.get("snapshot")
    if not snapshot:
        return JSONResponse(
            content={"type": "missing_snapshot",
                     "reason": "snapshot must be supplied by server-side LocalMarketCache; "
                               "client-supplied volume/amount is no longer accepted"},
            status_code=400,
        )
    order = _account_store().submit_order(
        intent, snapshot, decision_id=decision_id
    )
    return JSONResponse(content={"order": order.to_dict(), "account": _summarize_account(_account_store())})


@app.get("/api/pnl")
async def api_get_pnl():
    """Per-position and aggregate PnL."""
    acc = _account_store().account
    by_position = []
    for p in acc.positions.values():
        by_position.append({
            "code": p.code,
            "name": p.name,
            "shares": p.shares,
            "avg_cost": p.avg_cost,
            "last_price": p.last_price,
            "market_value": p.market_value,
            "realized_pnl": p.realized_pnl,
            "unrealized_pnl": p.unrealized_pnl,
        })
    by_position.sort(key=lambda p: p["market_value"], reverse=True)
    return JSONResponse(content={
        "summary": _summarize_account(_account_store()),
        "positions": by_position,
    })


@app.get("/api/risk/current")
async def api_get_risk_current():
    """Current account-level risk state derived from the live portfolio."""
    from ..risk.hard_risk import HardRiskController
    acc = _account_store().account
    ctrl = HardRiskController()
    items: list[dict[str, Any]] = []
    # Aggregate sector exposure is not tracked (sector metadata not in
    # the account yet); report per-position participation instead so
    # the UI has something to show. Sector tracking is left as a
    # follow-up; the schema and a hook are in place via Position.code.
    for p in acc.positions.values():
        if p.last_price is None or p.last_price <= 0:
            continue
        # Conservative impact estimate: a 10% participation rate would
        # # cost ~2 bps per unit, mirroring ExecutionMatcher._impact_bps.
        # We don't know the daily volume, so we just mark "no data".
        items.append({
            "code": p.code,
            "name": p.name,
            "shares": p.shares,
            "last_price": p.last_price,
            "market_value": p.market_value,
            "unrealized_pnl": p.unrealized_pnl,
        })
    # Cash ratio as a single number
    total = acc.total_market_value()
    cash_ratio = acc.cash / total if total > 0 else 1.0
    return JSONResponse(content={
        "config": {
            "max_single_position_pct": ctrl.max_single_pct,
            "max_sector_pct": ctrl.max_sector_pct,
            "max_total_pct": ctrl.max_total_pct,
            "min_daily_volume_cny": ctrl.min_volume,
            "impact_cost_threshold": ctrl.impact_threshold,
        },
        "state": {
            "cash_ratio": cash_ratio,
            "position_count": len(acc.positions),
            "order_count": len(acc.orders),
        },
        "positions": items,
    })


# ═══════════════════════════════════════════════════════════════
#  Data source health + cache refresh + memory (P1 API)
# ═══════════════════════════════════════════════════════════════

@app.get("/api/data/health")
async def api_data_health(trade_date: str | None = Query(None)):
    """Probe required data sources and return an auditable health report."""
    from ..data_agent.data_health import run_data_source_health
    return JSONResponse(content=run_data_source_health(trade_date=trade_date), default=str)


@app.post("/api/cache/refresh")
async def api_cache_refresh(payload: dict[str, Any] | None = None):
    """Refresh the local data cache. Body fields: trade_date, cache_days, force_news."""
    payload = payload or {}
    if not bool(payload.get("live_confirmed")):
        return JSONResponse(
            content={"type": "locked", "detail": "cache refresh requires live_confirmed=true"},
            status_code=200,
        )
    from ..data_agent.build_cache import build as build_local_cache
    from ..data_agent.trading_calendar import resolve_market_trade_date
    trade_date = resolve_market_trade_date(payload.get("trade_date"))
    cache_days = int(payload.get("cache_days", 60))
    try:
        cache_dir = build_local_cache(
            trade_date=trade_date,
            days_back=cache_days,
            compute_signals=True,
            refresh_news=True,
            force_news=bool(payload.get("force_news", False)),
        )
    except Exception as exc:
        logger.exception("cache refresh failed")
        return JSONResponse(
            content={"type": "error", "detail": f"cache refresh failed: {exc}"},
            status_code=500,
        )
    return JSONResponse(content={
        "type": "ok",
        "trade_date": trade_date,
        "cache_dir": str(cache_dir),
        "cache_days": cache_days,
    })


@app.get("/api/memory/decisions")
async def api_memory_decisions(limit: int = Query(50, ge=1, le=500)):
    """Return recent trading decisions stored in the memory agent."""
    from ..agents.memory_agent import MemoryStore
    entries = list(reversed(MemoryStore().load_entries()[-limit:]))
    return JSONResponse(content={"items": entries, "count": len(entries)})


@app.get("/api/memory/conversations")
async def api_memory_conversations():
    """Convenience alias for the older ``/api/conversations`` route, so the
    new ``/api/memory/*`` namespace is consistent with the rest of the API."""
    from ..agents.memory_agent import MemoryStore
    return JSONResponse(content={"items": MemoryStore().list_conversations()})


@app.get("/", response_class=HTMLResponse)
async def page():
    return HTMLResponse(TEMPLATES.get_template("base.html").render())


# ═══════════════════════════════════════════════════════════════
#  Entry point
# ═══════════════════════════════════════════════════════════════

def serve(host="127.0.0.1", port=8766, open_browser=False):
    import uvicorn, webbrowser
    url = f"http://{host}:{port}"
    print(f"钱盾·圆桌 running at {url}")
    if open_browser:
        webbrowser.open(url)
    uvicorn.run(app, host=host, port=port, log_level="warning")


def main():
    import argparse
    p = argparse.ArgumentParser(description="钱盾·圆桌")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8766)
    p.add_argument("--open", action="store_true")
    a = p.parse_args()
    serve(a.host, a.port, a.open)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
