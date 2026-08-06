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
import ast
import json
import logging
import os
import queue
import re
import threading
import time
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any, Generator

import pandas as pd
from pydantic import ValidationError

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from urllib.parse import urlparse

from fastapi import FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..llm.client import (
    MissingAPIKeyError,
    clear_thread_api_key,
    clear_thread_llm_overrides,
    require_llm_api_key,
    set_thread_api_key,
    set_thread_llm_overrides,
)
from .metrics import METRICS
from .routers.memory import router as memory_router
from .security import (
    RateLimiter,
    client_ip_from_headers,
    safe_error_message,
)

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────────
#  Build-cache progress bridge (Phase 0.7: F2 hot-path latency fix)
# ──────────────────────────────────────────────────────────────────
# ``_stream_build_cache_progress`` drives :class:`DataCoordinator`'s refresh
# plan, which synchronously runs ``build()``/``ensure_scan_cache()`` that takes
# 3-6 min cold start (efinance sector probe × 60 + board index 89 + baostock
# daily + akshare limit-up). During that window the SSE stream is silent, so
# the front-end looks frozen. We tap the build_cache logger and forward each
# ``logger.info`` line as an SSE ``build_cache_progress`` event so the UI can
# show a live stage counter.
#
# Mechanism: a per-thread queue. ``_stream_build_cache_progress`` registers
# the worker thread's ident → queue mapping just before kicking off the
# background build; the global ``_BuildCacheLogCollector`` handler looks up
# ``record.thread`` and pushes (ts, msg, level) tuples into the queue. The
# helper polls the queue and yields SSE events, removing the mapping on exit
# so we don't leak.
_LOG_QUEUE_BY_THREAD: dict[int, queue.Queue] = {}
_LOG_QUEUE_LOCK = threading.Lock()


class _BuildCacheLogCollector(logging.Handler):
    """Forward ``advanced_trading_agent.data_agent.build_cache`` log records to
    the queue registered for the emitting thread (if any). Non-blocking;
    silently drops on queue overflow — log capture must never break build."""

    def emit(self, record: logging.LogRecord) -> None:  # noqa: D401
        q = _LOG_QUEUE_BY_THREAD.get(record.thread)
        if q is None:
            return
        try:
            msg = self.format(record)
            q.put_nowait((record.created, msg, record.levelname))
        except (queue.Full, Exception):  # noqa: BLE001
            # Never raise from a logging handler — would break the build.
            return


def _register_build_cache_progress_bridge() -> None:
    """Idempotent: attach ``_BuildCacheLogCollector`` to the build_cache logger
    exactly once per process. Guarded against module re-import / reload."""
    target = logging.getLogger("advanced_trading_agent.data_agent.build_cache")
    for h in target.handlers:
        if isinstance(h, _BuildCacheLogCollector):
            return
    handler = _BuildCacheLogCollector(level=logging.INFO)
    handler.setFormatter(logging.Formatter("%(message)s"))
    target.addHandler(handler)


_register_build_cache_progress_bridge()

# Per-IP rate limiter for expensive endpoints (roundtable calls hit the LLM
# at least once per agent; 6 calls/min keeps an interactive user happy while
# making brute-force abuse expensive). See ``web.security`` for policy.
_RATE_LIMITER = RateLimiter()
_MAX_QUESTION_CHARS = 4000

_HERE = __import__("pathlib").Path(__file__).parent
TEMPLATES = Environment(
    loader=FileSystemLoader(str(_HERE / "templates")),
    autoescape=select_autoescape(["html", "xml"]),
    enable_async=False,
)

app = FastAPI(
    title="钱盾·圆桌",
    version="0.3.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

# ──────────────────────────────────────────────────────────────────
#  FastAPI 安全中间件 (Phase 0.6: HOST-1 from docs/security/audit-2026-08-05.md)
# ──────────────────────────────────────────────────────────────────
# TrustedHostMiddleware: 拒绝 Host 头不在白名单内的请求, 防止 Host 头欺骗
# 用于生成外部 URL / 邮件链接 / webhook 回调 等场景。默认白名单覆盖 loopback
# 本地开发 + TestClient "testclient"/"testserver" host; 生产环境用 ATA_ALLOWED_HOSTS 注入。
_ALLOWED_HOSTS: tuple[str, ...] = tuple(
    h.strip()
    for h in os.environ.get(
        "ATA_ALLOWED_HOSTS",
        "127.0.0.1,::1,localhost,testclient,testserver",
    ).split(",")
    if h.strip()
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(_ALLOWED_HOSTS))

# W5a: 低耦合路由拆到 web/routers/ (先拆 memory; 复杂 SSE 路由待专项拆分)
app.include_router(memory_router)

# v3.1: dev/launch 阶段禁用浏览器静态文件 cache, 防止改完代码浏览器看不到更新
# (生产环境可改为短 max-age + 文件 hash)


class _NoCacheStaticMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        if (
            request.url.path.startswith(("/static/", "/console/"))
            or request.url.path == "/"
        ):
            response.headers["Cache-Control"] = (
                "no-store, no-cache, must-revalidate, max-age=0"
            )
            response.headers["Pragma"] = "no-cache"
        return response


app.add_middleware(_NoCacheStaticMiddleware)


# ──────────────────────────────────────────────────────────────────
#  Body size limit (Phase 0.6: LMT-1 from docs/security/audit-2026-08-05.md)
# ──────────────────────────────────────────────────────────────────
# DoS 防护: 在 handler 解析 body 之前拒绝 Content-Length 超过阈值的请求。
# 阈值默认 1 MiB, 通过 ATA_MAX_BODY_BYTES 调整。同步读反代层的
# `client_max_body_size` 配置 (nginx 1m / caddy 请求体限制)。
# 仅检查 Content-Length (最常见场景), chunked-encoding 的流式大 body 由
# 反代层 + ASGI server 端限制; 该中间件是"反代被绕开"时的应用层兜底。
_MAX_BODY_BYTES = int(
    os.environ.get("ATA_MAX_BODY_BYTES", str(1_048_576))  # 1 MiB
)


class _BodySizeLimitMiddleware(BaseHTTPMiddleware):
    """Reject requests whose Content-Length exceeds _MAX_BODY_BYTES."""

    async def dispatch(self, request, call_next):
        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit():
            if int(content_length) > _MAX_BODY_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={
                        "detail": (
                            f"payload too large (>{_MAX_BODY_BYTES} bytes); "
                            "raise ATA_MAX_BODY_BYTES or shrink the request"
                        )
                    },
                )
        return await call_next(request)


app.add_middleware(_BodySizeLimitMiddleware)

static_dir = _HERE / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


# ═══════════════════════════════════════════════════════════════
#  Envelope middleware + ErrorCode + APIError (v1 API)
# ═══════════════════════════════════════════════════════════════
from .errors import APIError, status_to_error_code  # noqa: E402


def _should_skip_envelope(path: str, headers: dict[str, str], status: int) -> bool:
    """Decide whether the response should bypass the {ok, data, meta} envelope.

    Skip: K8s probes, SSE streams, HTML, static files, redirects, 304, Prometheus.
    """
    if path in _ENVELOPE_SKIP_PATHS:
        return True
    if path.startswith("/static/"):
        return True
    if status in (301, 302, 303, 307, 308, 304):
        return True
    ctype = headers.get("content-type", "").lower()
    if ctype.startswith("text/html"):
        return True
    if ctype.startswith("text/css"):
        return True
    if ctype.startswith("application/javascript") or ctype.startswith(
        "text/javascript"
    ):
        return True
    if ctype.startswith("text/event-stream"):
        return True
    if ctype.startswith("text/plain") and "version=0.0.4" in ctype:
        # Prometheus exposition format
        return True
    return False


# envelope_middleware definition lives further below, after _security_middleware,
# so that the LIFO middleware order puts it as the INNER layer (wrapping
# 401/403/429 short-circuits from _security_middleware). See decorator site
# below for the actual registration with @app.middleware("http").


@app.exception_handler(APIError)
async def api_error_handler(request: Request, exc: APIError):
    """Convert APIError to a JSONResponse the envelope middleware can wrap."""
    return JSONResponse(
        status_code=exc.status,
        content={
            "detail": exc.message,
            "_error_code": exc.code,
            "_error_details": exc.details,
        },
    )


_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# Paths that bypass the {ok,data,meta} envelope (K8s probes + Prometheus + OpenAPI)
_ENVELOPE_SKIP_PATHS = {
    "/healthz",
    "/readyz",
    "/api/v1/system/metrics",
    "/openapi.json",
}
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


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def _is_loopback_request(request: Request) -> bool:
    """基于 socket peer 判断本机访问, 不受 Host 头欺骗。

    修复 Phase 0.4: 旧实现读 Host 头, 攻击者 curl 加 ``Host: localhost`` 即可
    绕过所有 IP 限制。改用 ``request.client.host`` 是 transport 层真实对端。

    v7: 该函数仅用于诊断, 不再参与鉴权 (ATA_WEB_AUTH_TOKEN 已删, 开源代码
    不考虑单租户 token; 实际部署请走反向代理做访问控制)。
    """
    if not request.client or not request.client.host:
        return False
    return request.client.host in _LOOPBACK_HOSTS


def _is_same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True
    parsed = urlparse(origin)
    return (
        bool(parsed.scheme and parsed.netloc)
        and parsed.netloc.lower() == request.headers.get("host", "").lower()
    )


def _with_security_headers(response: Response) -> Response:
    for key, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)
    return response


def _with_request_id(response: Response, request_id: str) -> Response:
    response.headers.setdefault("X-Request-ID", request_id)
    return response


@app.middleware("http")
async def _security_middleware(request: Request, call_next):
    # The newer ``request_id_middleware`` (registered just below) sets
    # ``request.state.request_id`` and emits the ``X-Request-Id`` response
    # header. If it ran ahead of us, respect its value; otherwise mint
    # our own so error responses (CSRF / rate-limit short-circuits)
    # still carry an ``X-Request-ID`` header for traceability.
    request_id = getattr(request.state, "request_id", None) or (
        request.headers.get("X-Request-ID") or uuid.uuid4().hex
    )
    request.state.request_id = request_id
    if request.method.upper() in _UNSAFE_METHODS and not _is_same_origin(request):
        return _with_request_id(
            _with_security_headers(
                JSONResponse(
                    status_code=403, content={"detail": "cross-origin request rejected"}
                )
            ),
            request_id,
        )
    # Per-IP rate limit on expensive roundtable/data endpoints. Read-only
    # health/status/conversation calls stay uncapped.
    if _RATE_LIMITER.is_limited_path(request.url.path, request.method):
        ip = client_ip_from_headers(request) or (
            request.client.host if request.client else "unknown"
        )
        ok, retry_after, family = _RATE_LIMITER.check(
            ip, request.url.path, request.method
        )
        if not ok:
            METRICS.inc_rate_limit_drop(request.url.path)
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


@app.middleware("http")
async def envelope_middleware(request: Request, call_next):
    """Wrap JSON responses in {ok, data|error, meta}.

    Registered AFTER _security_middleware and BEFORE request_id_middleware.
    Starlette middleware is LIFO, so this runs INNERMOST among the three:
    sees 401/403/429 short-circuits from _security and still wraps them.
    """
    rid = getattr(request.state, "request_id", "req_unknown")
    start = time.perf_counter()
    response = await call_next(request)
    took_ms = round((time.perf_counter() - start) * 1000, 2)

    if _should_skip_envelope(
        request.url.path, dict(response.headers), response.status_code
    ):
        return response

    body = b""
    async for chunk in response.body_iterator:
        body += chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
    if not body:
        return response

    ctype = response.headers.get("content-type", "").lower()
    if not ctype.startswith("application/json"):
        return Response(
            content=body,
            status_code=response.status_code,
            headers={
                k: v
                for k, v in response.headers.items()
                if k.lower() not in ("content-length", "content-type")
            },
        )

    try:
        data = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return Response(
            content=body,
            status_code=response.status_code,
            headers={
                k: v
                for k, v in response.headers.items()
                if k.lower() not in ("content-length", "content-type")
            },
        )

    if response.status_code >= 400:
        envelope = {
            "ok": False,
            "error": {
                "code": status_to_error_code(response.status_code),
                "message": (
                    data.get("detail", "error") if isinstance(data, dict) else "error"
                ),
                "details": data if isinstance(data, dict) else None,
            },
            "meta": {"request_id": rid, "took_ms": took_ms},
        }
    else:
        envelope = {
            "ok": True,
            "data": data,
            "meta": {"request_id": rid, "took_ms": took_ms},
        }

    new_headers = {
        k: v for k, v in response.headers.items() if k.lower() != "content-length"
    }
    new_headers["content-type"] = "application/json; charset=utf-8"
    return Response(
        content=json.dumps(envelope, ensure_ascii=False, default=str),
        status_code=response.status_code,
        headers=new_headers,
    )


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    """Outermost middleware: assign / propagate a per-request id and
    record basic HTTP metrics.

    Order is the inverse of the decorator stack — FastAPI invokes the
    LAST ``@app.middleware("http")`` first, so this runs ahead of
    ``_security_middleware`` and sees the final response status (and
    its duration) after the CSRF / rate-limit short-circuits.
    """
    rid = request.headers.get("X-Request-Id") or f"req_{uuid.uuid4().hex[:12]}"
    request.state.request_id = rid
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        # Endpoints should not raise, but a stray exception escapes
        # the security middleware unwrapped. Count it as 500 so the
        # latency observation still lands in the histogram, then let
        # FastAPI's default handler render the error page.
        elapsed = time.perf_counter() - start
        METRICS.inc_http_request(request.url.path, 500)
        METRICS.observe_http_duration(request.url.path, elapsed)
        raise
    elapsed = time.perf_counter() - start
    METRICS.inc_http_request(request.url.path, response.status_code)
    METRICS.observe_http_duration(request.url.path, elapsed)
    response.headers["X-Request-Id"] = rid
    return response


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
    applied: list[tuple[str, str]] = []
    llm_overrides_applied = False
    try:
        if provider or model:
            set_thread_llm_overrides(provider=provider, model=model)
            llm_overrides_applied = True
        if api_key is not None and api_key != "" and provider:
            # Resolve to the first env var the provider spec exposes.
            from ..llm.provider_registry import provider_spec

            spec = provider_spec(provider)
            if spec.api_key_envs:
                env_name = spec.api_key_envs[0]
                set_thread_api_key(env_name, api_key)
                applied.append(("env", env_name))
    except Exception:
        # On partial-apply failure, undo everything before re-raising.
        for kind, name in reversed(applied):
            if kind == "env":
                clear_thread_api_key(name)
        if llm_overrides_applied:
            clear_thread_llm_overrides()
        raise

    def _restore() -> None:
        for kind, name in reversed(applied):
            if kind == "env":
                clear_thread_api_key(name)
        if llm_overrides_applied:
            clear_thread_llm_overrides()

    return _restore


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
    if cached_value is not None and now < float(
        _RUNTIME_CONTEXT_CACHE.get("expires_at", 0.0) or 0.0
    ):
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
    "市场热点",
    "热点",
    "扫描",
    "板块扫描",
    "市场扫描",
    "热点扫描",
    "今日热点",
)
_INTENT_SECTOR_HINTS = (
    "板块",
    "ETF",
    "行业",
    "概念",
)
_TICKER_RE = re.compile(r"\b(\d{6}\.(SH|SZ|BJ))\b", re.IGNORECASE)
_DATE_ISO_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_DATE_COMPACT_RE = re.compile(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?!\d)")


def _normalize_iso_trade_date(value: Any) -> str | None:
    """Return a strict YYYY-MM-DD date, or None for invalid user input."""
    raw = str(value or "").strip()
    if not _DATE_ISO_RE.fullmatch(raw):
        return None
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        return None


def _invalid_trade_date_response() -> JSONResponse:
    return JSONResponse(
        content={
            "type": "error",
            "error": "invalid_trade_date",
            "detail": "trade_date must be a valid YYYY-MM-DD date.",
        },
        status_code=400,
    )


def _is_market_hotspot_query(question: str) -> bool:
    """Return True if the user's question is a market-wide hotspot scan."""
    q = (question or "").lower()
    return any(kw.lower() in q for kw in _INTENT_HOTSPOT_KEYWORDS)


_INTENT_LABELS = {
    "market_hotspot": "市场热点",
    "sector": "板块ETF",
    "ticker": "单票分析",
    "open": "开放问答",
}
_INTENT_DATA_PLANS = {
    "market_hotspot": ["板块强度", "涨停梯队", "北向/资金", "新闻事件", "ETF池"],
    "sector": ["首选ETF日线趋势", "板块级新闻", "ETF流动性", "研究边界"],
    "ticker": ["日线行情", "资金流", "新闻事件", "因子", "风控"],
    "open": ["路线判定", "记忆预检"],
}
_INTENT_ROUTES = {
    "market_hotspot": "MarketScanner.scan_and_collect",
    "sector": "SectorETFTradingSystem.analyze",
    # DEPRECATED (ADR-0017): ticker 路径永远不会触发 (路由层拒绝),
    # 保留仅为灰色观察. PR-6 删除.
    "ticker": "TradingSystem.analyze (deprecated, see ADR-0017)",
    "open": "LLM-only",
}
_INTENT_SCOPES = {
    "market_hotspot": "market_wide",
    "sector": "sector_etf",
    "ticker": "single_ticker",
    "open": "open",
}


def _make_intent(
    intent: str,
    *,
    ticker: str | None = None,
    sector: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Build a well-formed roundtable intent dict for any routing bucket."""
    return {
        "intent": intent,
        "label": _INTENT_LABELS.get(intent, intent),
        "ticker": ticker,
        "sector": sector,
        "data_scope": _INTENT_SCOPES.get(intent, "open"),
        "route": _INTENT_ROUTES.get(intent, "LLM-only"),
        "data_plan": _INTENT_DATA_PLANS.get(intent, []),
        "reason": reason,
    }


# ── 意图/关键词 → 数据域依赖表 (spec 2026-08-06 §4) ──────────
# 用于: 1) 决定数据准备段要检查哪些域 2) 后续提问时判断是否需要补数据。
_DATA_DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "northbound": ("北向", "北水", "外资", "northbound"),
    "limit_up": ("涨停", "跌停", "连板", "梯队"),
    "dragon_tiger": ("龙虎榜", "游资", "dragon"),
    "capital_flow": ("资金流", "主力", "净流入", "大单"),
    "news": ("新闻", "消息", "公告", "事件", "政策"),
    "etf": ("etf", "ETF", "场内"),
    "sector": ("板块", "行业", "赛道", "题材"),
}


def _data_scope_domains(intent: dict[str, Any], question: str) -> set[str]:
    """返回该意图+问题需要的数据域集合 (确定性, 零 LLM 成本)."""
    q = (question or "").strip()
    intent_name = str(intent.get("intent") or "")
    domains: set[str] = set()
    if intent_name == "market_hotspot":
        domains |= {
            "board_index",
            "sector_ranking",
            "limit_up",
            "dragon_tiger",
            "northbound",
            "news",
            "short_term_signals",
        }
    elif intent_name == "sector":
        domains |= {"sector_ranking", "etf", "news"}
    elif intent.get("ticker"):
        domains |= {"daily", "etf"}
    for domain, keywords in _DATA_DOMAIN_KEYWORDS.items():
        if any(kw in q for kw in keywords):
            domains.add(domain)
    return domains


def _classify_roundtable_intent(
    question: str, trade_date: str | None
) -> dict[str, Any]:
    """Classify the user's question into one of the routing buckets.

    The classification drives which data-collection + agent pipeline the
    streaming endpoint actually invokes. The four buckets are:
    ``market_hotspot``, ``sector``, ``ticker``, ``open``.

    This fast-path is keyword / regex based and cost-free. Questions that
    miss every bucket (``open``) are reclassified semantically with the LLM
    in :func:`_reclassify_open_with_llm` before the stream hard-errors.
    """
    q = (question or "").strip()
    ticker_match = _TICKER_RE.search(q)
    ticker = ticker_match.group(1).upper() if ticker_match else None
    sector = _infer_sector(q)

    if _is_market_hotspot_query(q):
        return _make_intent(
            "market_hotspot",
            ticker=ticker,
            sector=sector,
            reason="市场热点关键词命中",
        )
    if sector and not ticker:
        return _make_intent(
            "sector",
            ticker=ticker,
            sector=sector,
            reason=f"板块关键词命中: {sector}",
        )
    if _is_etf_ticker(ticker):
        # ETF 6 位代码 → 走 sector ETF 链路 (SectorETFTradingSystem 按代码读日线/成分股)
        return _make_intent(
            "sector",
            ticker=ticker,
            sector=ticker,
            reason=f"ETF 代码命中: {ticker}",
        )
    if ticker:
        # 6 位代码是股票 (60x/688x/000-002x/300x 等) → 项目只 ETF/板块/热点。
        # 不要静默 fallback 跑个股分析: 让上层 yield 友好错误, 避免之前误跑 000001.SZ 那种坑。
        return _make_intent(
            "open",
            ticker=ticker,
            sector=sector,
            reason=(
                f"{ticker} 是股票代码；本项目只分析 ETF / 板块 / 热点，请改成 ETF 代码（51/56/58/159/16/18 开头）或板块名"
            ),
        )
    return _make_intent("open", ticker=ticker, sector=sector, reason="默认开放意图")


def _loads_llm_json(text: str) -> Any:
    """Best-effort parse of an LLM JSON-ish reply.

    LLMs are inconsistent about quote style: some echo the prompt's
    ``{'a': 'b'}`` Python-style literals, some wrap the object in prose or
    markdown, and some inject stray quotes inside string values. Try strict
    ``json.loads`` first, then a balanced-brace extraction, then
    ``ast.literal_eval`` (safe for dict/list/str/None literals only — never
    executes code). Returns ``None`` when nothing parses so callers can fall
    back.
    """
    if not text:
        return None
    candidates: list[str] = [text.strip()]
    start = text.rfind("{")
    if start >= 0:
        depth = 0
        in_string = False
        escape = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_string:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidates.append(text[start : i + 1])
                    break
    for snippet in candidates:
        try:
            return json.loads(snippet)
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
    try:
        return ast.literal_eval(text.strip())
    except (ValueError, SyntaxError, TypeError):
        return None


_LLM_INTENT_FIELD_RE = re.compile(r'"(type|target|reason)"\s*:\s*"?([^",}]+)"?', re.I)


def _loose_intent_fields(text: str) -> dict[str, Any] | None:
    """Regex-extract type/target/reason from malformed LLM JSON.

    Used when strict parsing fails (stray quotes, extra characters). Returns
    ``{"type": ..., "target": ..., "reason": ...}`` or ``None``.
    """
    if not text:
        return None
    fields: dict[str, Any] = {}
    for m in _LLM_INTENT_FIELD_RE.finditer(text):
        key = m.group(1).lower()
        value = m.group(2).strip()
        fields[key] = None if value == "null" else value
    return fields if "type" in fields else None


def _reclassify_open_with_llm(
    question: str,
    trade_date: str | None,
    intent: dict[str, Any],
    llm: Any,
) -> dict[str, Any]:
    """Use the LLM to semantically reclassify an ``open`` intent.

    The keyword/regex fast-path (``_classify_roundtable_intent``) can't
    understand natural-language questions like "今天大盘怎么样" or
    "茅台现在怎么样". When nothing matched, ask the LLM to extract
    type/target; if it resolves to a supported bucket (sector /
    market_hotspot / ETF ticker), rebuild the intent dict so the stream
    routes to a real pipeline instead of an immediate error.
    """
    if not intent or intent.get("intent") != "open" or llm is None:
        return intent
    parse_prompt = (
        "你是一个量化交易系统的意图识别器。根据用户的提问，判断目标对象。\n"
        '只返回 JSON，格式: {"type": "ticker"|"sector"|"market_hotspot"|"unknown", '
        '"target": "股票代码或板块名称或null", "reason": "简短判断理由"}\n'
        "规则:\n"
        "- 提到具体公司（如'茅台'、'宁德时代'）→ type=ticker, target=股票代码（如 600519.SH / 300750.SZ）\n"
        "- 提到板块/行业/赛道（如'新能源车'、'白酒'、'AI算力'）→ type=sector, target=板块名\n"
        "- 问大盘/市场整体/热点扫描 → type=market_hotspot, target=null\n"
        "- 无法判断或与市场无关 → type=unknown, target=null\n"
        f"问题: {question}"
    )
    parsed = _loads_llm_json(
        (
            _raw_llm_reply := str(
                llm.chat(
                    [("system", "只返回JSON，不要解释"), ("human", parse_prompt)],
                    temperature=0,
                    max_tokens=300,
                )
            )
        )
    )
    if not isinstance(parsed, dict):
        parsed = _loose_intent_fields(_raw_llm_reply)
    if not isinstance(parsed, dict):
        logger.warning(
            "LLM intent reclassify: unparsable response %r", _raw_llm_reply[:200]
        )
        return intent
    rtype = str(parsed.get("type") or "").strip().lower()
    target = str(parsed.get("target") or "").strip()
    reason = str(parsed.get("reason") or "").strip()
    suffix = f"（{reason}）" if reason else ""

    if rtype == "sector" and target:
        return _make_intent(
            "sector", sector=target, reason=f"LLM 语义识别板块: {target}{suffix}"
        )
    if rtype == "market_hotspot":
        return _make_intent("market_hotspot", reason=f"LLM 语义识别市场热点{suffix}")
    if rtype == "ticker" and target:
        m = _TICKER_RE.search(target)
        if m:
            ticker = m.group(1).upper()
            if _is_etf_ticker(ticker):
                return _make_intent(
                    "sector",
                    ticker=ticker,
                    sector=ticker,
                    reason=f"LLM 语义识别 ETF: {ticker}{suffix}",
                )
            return _make_intent(
                "open",
                ticker=ticker,
                reason=(
                    f"{ticker} 是股票代码；本项目只分析 ETF / 板块 / 热点，请改成 ETF 代码或板块名"
                ),
            )
        # LLM gave a company name it couldn't map to a ticker — keep open
        return intent
    return intent


# v5 UI: 8-cell KPI grid backed by ``data_source.items`` + the most recent
# market scan cache. Each KPI is ``{id, label, value, unit, delta, status}``
# where ``status`` is one of ``ok | warn | err | plan``. The UI never invents
# numbers: missing data renders as ``status="missing"`` and value=null.
_KPI_DEFS: list[dict[str, Any]] = [
    {"id": "leading_sector", "label": "领涨板块", "icon": "🔥"},
    {"id": "limit_up_count", "label": "涨停家数", "icon": "📈"},
    {"id": "main_fund_flow", "label": "主力净流入", "icon": "💰"},
    {"id": "sector_news", "label": "板块新闻", "icon": "📰"},
    {"id": "northbound", "label": "北向资金", "icon": "🌐"},
    {"id": "dragon_tiger", "label": "龙虎榜", "icon": "🐉"},
    {"id": "limit_up_ratio", "label": "涨停/跌停", "icon": "⚖️"},
    {"id": "data_coverage", "label": "数据覆盖", "icon": "🛰"},
]


def _evidence_kpi_from_data_items(
    data_items: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Build the v5 8-KPI evidence grid from a data_source payload.

    The function is intentionally read-only against the source payload:
    it normalizes names to KPI ids, extracts counts/percentages, and
    leaves unfilled cells as ``status="missing"``. It never invents
    numbers; that contract is enforced by the front-end as well.
    """
    items = data_items or []
    name_to_value: dict[str, Any] = {}
    for it in items:
        name = (it.get("name") or "").strip()
        if not name:
            continue
        name_to_value[name] = it
    # Pull a few extra metrics from the local scan cache if present
    try:
        from ..data_agent.local_cache import LocalCache

        cache = LocalCache()
        scan = cache.load("sector_scan") or {}
    except Exception:  # noqa: BLE001
        scan = {}

    def _match(*needles: str) -> dict[str, Any] | None:
        for needle in needles:
            for name, payload in name_to_value.items():
                if needle in name:
                    return payload
        return None

    def _coerce_status(payload: dict[str, Any] | None) -> str:
        if not payload:
            return "missing"
        st = str(payload.get("status") or "").lower()
        if st in ("ok", "ready", "live"):
            return "ok"
        if st in ("warn", "warning", "degraded", "stale"):
            return "warn"
        if st in ("err", "error", "failed", "down"):
            return "err"
        return "plan"

    out: list[dict[str, Any]] = []
    for spec in _KPI_DEFS:
        cell: dict[str, Any] = {
            "id": spec["id"],
            "label": spec["label"],
            "icon": spec["icon"],
            "value": None,
            "unit": "",
            "delta": None,
            "status": "missing",
        }
        sid = spec["id"]
        if sid == "leading_sector":
            top = scan.get("leading_sector") or _match("板块")
            if isinstance(top, dict):
                cell["value"] = top.get("name") or top.get("value")
                cell["delta"] = top.get("pct_chg")
                cell["status"] = _coerce_status(top)
            elif top:
                cell["value"] = str(top)
                cell["status"] = "ok"
        elif sid == "limit_up_count":
            payload = _match("涨停")
            if payload:
                cell["value"] = payload.get("count")
                cell["status"] = _coerce_status(payload)
            cell["delta"] = scan.get("limit_up_delta")
        elif sid == "main_fund_flow":
            payload = _match("资金", "主力")
            if payload:
                cell["value"] = payload.get("net_inflow") or payload.get("value")
                cell["unit"] = "亿"
                cell["status"] = _coerce_status(payload)
            elif scan.get("main_fund_flow") is not None:
                cell["value"] = scan.get("main_fund_flow")
                cell["unit"] = "亿"
                cell["status"] = "ok"
        elif sid == "sector_news":
            payload = _match("新闻", "事件")
            if payload:
                cell["value"] = payload.get("count")
                cell["status"] = _coerce_status(payload)
        elif sid == "northbound":
            payload = _match("北向", "northbound")
            if payload:
                cell["value"] = payload.get("net_inflow") or payload.get("value")
                cell["unit"] = "亿"
                cell["status"] = _coerce_status(payload)
            elif scan.get("northbound") is not None:
                cell["value"] = scan.get("northbound")
                cell["unit"] = "亿"
                cell["status"] = "ok"
        elif sid == "dragon_tiger":
            payload = _match("龙虎", "dragon")
            if payload:
                cell["value"] = payload.get("count")
                cell["status"] = _coerce_status(payload)
        elif sid == "limit_up_ratio":
            payload = _match("跌停", "sentiment", "情绪")
            if payload:
                cell["value"] = payload.get("ratio") or payload.get("value")
                cell["status"] = _coerce_status(payload)
        elif sid == "data_coverage":
            cov = scan.get("coverage_pct")
            if cov is not None:
                cell["value"] = float(cov)
                cell["unit"] = "%"
                cell["status"] = "ok" if cov >= 80 else "warn" if cov >= 50 else "err"
        out.append(cell)
    return out


def _resolve_query_trade_date(question: str, picker: str | None) -> str:
    """Pick a trade date for the question: explicit > question regex > picker > today.

    显式写在问题里的日期保持原样 (用户明确指定, 可能是有意要看历史某日);
    picker 和默认今日经 ``effective_data_trade_date`` 回落 —— 凌晨/盘前/
    周末请求今日时落到上一交易日 (纯日历, 不碰外部供应商, 保证 roundtable
    请求快且稳定)。health 探针另行用 ``resolve_data_trade_date`` 验证真实数据。
    """
    q = question or ""
    iso = _DATE_ISO_RE.search(q)
    if iso:
        return f"{iso.group(1)}-{iso.group(2)}-{iso.group(3)}"
    compact = _DATE_COMPACT_RE.search(q)
    if compact:
        return f"{compact.group(1)}-{compact.group(2)}-{compact.group(3)}"
    from ..data_agent.trading_calendar import effective_data_trade_date

    if picker:
        return effective_data_trade_date(picker)
    return effective_data_trade_date()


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


def _market_data_quality_snapshot(
    bundle: Any, profile: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Score a market-hotspot data bundle with route and ticker coverage."""
    if bundle is None:
        return {
            "coverage_score": 0,
            "missing": (profile or {}).get("expected_layers", []),
        }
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
            method_summary[method] = {
                "status": "ok" if status == "success" else status,
                "stage": stage,
            }

    stage_method_gaps = {
        stage["id"]: [
            method
            for method in stage["methods"]
            if method not in attempted_by_stage.get(stage["id"], set())
        ]
        for stage in _HOTSPOT_STAGES
    }
    stage_method_gaps = {
        stage: gaps for stage, gaps in stage_method_gaps.items() if gaps
    }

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
    expected_tickers = [
        str(getattr(item, "ticker", "") or item.get("ticker", "")) for item in results
    ]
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
    coverage_score = (
        min(100, int(100 * attempted_count / required_count)) if required_count else 100
    )
    remediation: list[dict[str, str]] = []
    if stage_method_gaps:
        missing = ", ".join(
            method for gaps in stage_method_gaps.values() for method in gaps
        )
        remediation.append(
            {"title": "补齐热点链路方法", "detail": f"缺失方法: {missing}"}
        )
    if unresolved_error_count:
        unresolved_methods = ", ".join(
            method
            for method, summary in method_summary.items()
            if summary.get("status") in {"error", "rate_limited", "fallback", "no_data"}
        )
        remediation.append(
            {
                "title": "处理供应商错误或限流",
                "detail": f"存在供应商错误未被后续成功调用覆盖: {unresolved_methods}",
            }
        )
    if (
        missing_raw
        or missing_daily
        or daily_ok < len(expected_tickers)
        or capital_flow_ok < len(expected_tickers)
        or news_ok < len(expected_tickers)
    ):
        remediation.append(
            {
                "title": "补齐候选逐票数据",
                "detail": "补齐候选逐票数据: daily / capital_flow / news",
            }
        )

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
            {
                "name": "供应商错误",
                "status": "warn" if unresolved_error_count else "ok",
            },
            {"name": "候选逐票覆盖", "status": "ok" if not remediation else "warn"},
        ],
        "remediation": remediation,
        "missing": [],
    }


def _format_data_quality_audit(
    snapshot_or_bundle: Any, ctx: dict[str, Any] | None = None
) -> str:
    """Format a human-readable audit line for a snapshot or raw bundle."""
    snapshot = (
        snapshot_or_bundle
        if isinstance(snapshot_or_bundle, dict)
        and "coverage_score" in snapshot_or_bundle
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


def _stream_build_cache_progress(
    trade_date: str,
) -> Generator[dict[str, Any], None, None]:
    """Yield SSE events while market-hotspot data resolves in a daemon thread.

    底层由 :class:`DataCoordinator` 裁决"哪些工件陈旧/缺失、要不要刷新"
    (规则表驱动, 见 ``data_coordinator.ARTIFACT_POLICY``), 本函数只做 SSE 适配:
    在 worker 线程同步跑刷新计划, 把进度日志转成 SSE 事件。Stops on the first
    of: build finishes, the calling generator is closed (e.g. SSE client
    disconnected), or a 90-minute wall-clock cap (failsafe for a wedged worker).

    Events emitted (all carry ``trade_date`` for client-side correlation):

    * ``build_cache_start``  — once, before the worker thread starts.
    * ``build_cache_progress`` — once per distinct stage message, plus a
      throttled re-emit every 3s so the UI can show a moving "still working"
      indicator even when a stage is long.
    * ``build_cache_heartbeat`` — every 5s of silence.
    * ``build_cache_complete`` — once, after the refresh plan finishes.

    The corresponding worker thread is joined with a 2s grace period; if it
    is still alive (extremely slow vendor) we still emit ``complete`` so the
    client can move on — the underlying cache will be ready regardless.

    If the caller generator is closed mid-stream (client disconnect), the
    worker thread is intentionally NOT cancelled: efinance/baostock have no
    cancel token, and an aborted run wastes the work. The thread is a daemon
    so it dies with the process. The next request will see a hot cache.
    """
    progress_queue: queue.Queue = queue.Queue(maxsize=512)
    started = time.time()
    yield {
        "type": "build_cache_start",
        "trade_date": trade_date,
        "ts": datetime.utcnow().isoformat() + "Z",
    }

    failure: dict[str, BaseException] = {}

    def worker() -> None:
        tid = threading.get_ident()
        with _LOG_QUEUE_LOCK:
            _LOG_QUEUE_BY_THREAD[tid] = progress_queue

        def _progress(ts: str, msg: str, level: str) -> None:
            try:
                progress_queue.put_nowait((ts, msg, level))
            except queue.Full:
                pass

        try:
            from ..data_agent.data_coordinator import (
                DataCoordinator,
                market_hotspot_needs,
            )

            coord = DataCoordinator()
            # background=False: 不启动线程, 只拿判定+刷新计划;
            # 本 worker 线程同步执行, 以便 build_cache 的细粒度日志
            # 通过 _LOG_QUEUE_BY_THREAD 转成 SSE 进度。
            res = coord.resolve(market_hotspot_needs(), trade_date, background=False)
            coord.run_plan(res.refresh_actions, trade_date, on_progress=_progress)
        except BaseException as exc:  # noqa: BLE001
            failure["exc"] = exc
            logger.warning("data coordinator resolve failed: %s", exc)
        finally:
            with _LOG_QUEUE_LOCK:
                _LOG_QUEUE_BY_THREAD.pop(tid, None)
            try:
                progress_queue.put_nowait(None)  # sentinel
            except queue.Full:
                pass

    t = threading.Thread(target=worker, daemon=True, name="build-cache-progress")
    t.start()

    last_msg = ""
    last_emit_at = 0.0
    try:
        while True:
            if time.time() - started > 5400:  # 90 min failsafe
                logger.warning("build_cache progress stream hit 90m cap")
                break
            try:
                item = progress_queue.get(timeout=1.0)
            except queue.Empty:
                # Heartbeat when nothing has come through for 5s.
                if time.time() - last_emit_at > 5.0:
                    yield {
                        "type": "build_cache_heartbeat",
                        "elapsed_s": int(time.time() - started),
                    }
                    last_emit_at = time.time()
                continue
            if item is None:  # worker finished
                break
            ts, msg, level = item
            # Emit when the stage text changes, plus a throttled re-emit so
            # the UI's progress bar keeps moving on long stages
            # (e.g. sector_ranking).
            if msg != last_msg or time.time() - last_emit_at > 3.0:
                yield {
                    "type": "build_cache_progress",
                    "elapsed_s": max(0, int(ts - started)),
                    "stage": msg,
                    "level": level,
                }
                last_msg = msg
                last_emit_at = time.time()
    finally:
        # If we exit early (GeneratorExit from client disconnect), do NOT
        # join — let the daemon thread run to completion so its work is
        # preserved for the next request. If we got here naturally we still
        # do a short grace join so the worker can finish the current vendor
        # call and pop its queue mapping before we move on.
        if not t.is_alive():
            t.join(timeout=2.0)
        else:
            # Worker still running (e.g. client disconnect). Skip join; the
            # daemon thread will eventually call _LOG_QUEUE_BY_THREAD.pop().
            pass

    if "exc" in failure:
        yield {
            "type": "build_cache_error",
            "elapsed_s": int(time.time() - started),
            "message": safe_error_message(failure["exc"]),
        }
    yield {
        "type": "build_cache_complete",
        "elapsed_s": int(time.time() - started),
        "worker_alive": t.is_alive(),
    }


def _preview_memory_context(intent: dict[str, Any], trade_date: str) -> str:
    return ""


def _dialog_memory_context(*args: Any, **kwargs: Any) -> str:
    return ""


def _scan_market_hotspots(trade_date: str) -> tuple[Any, dict[str, Any]]:
    """Run the cached market scan. :class:`DataCoordinator` must be resolved
    by the caller first (typically via ``_stream_build_cache_progress``
    which also surfaces progress to the client) — this keeps the SSE stream
    alive during the 3-6 min cold-start build instead of going silent.

    Both known call sites (the market_hotspot path in ``run_roundtable`` and
    ``api_roundtable_audit``) stream progress first, then call this function.
    If you add a new caller, run ``_stream_build_cache_progress(trade_date)``
    before invoking this.
    """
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


def _detect_vendor_fallback_message(
    bundle: Any, _state: dict[str, Any] | None = None
) -> str:
    """If any data route fell back, return a one-line human summary."""
    if bundle is None:
        return ""
    route_trace = getattr(bundle, "route_trace", []) or []
    for r in route_trace:
        if r.get("status") in {"rate_limited", "fallback", "error"}:
            vendor = r.get("vendor", "vendor")
            stage = r.get("stage", "unknown")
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

_SECTORS = {
    "半导体",
    "新能源",
    "白酒",
    "医药",
    "消费",
    "金融",
    "科技",
    "军工",
    "光伏",
    "汽车",
    "芯片",
    "AI",
    "人工智能",
    "机器人",
    "低空经济",
    "数字经济",
    "信创",
    "有色",
    "煤炭",
    "电力",
    "化工",
    "地产",
    "银行",
    "证券",
    "保险",
    "传媒",
    "游戏",
    "算力",
    "数据要素",
    "储能",
}


def _infer_sector(q: str) -> str | None:
    for s in _SECTORS:
        if s in q:
            return s
    return None


def _extract_ticker(question: str) -> str | None:
    m = _TICKER_RE.search(question or "")
    return m.group(1).upper() if m else None


# A 股 ETF 代码前缀白名单（沪市 5 / 深市 159/16/18 + 部分跨市场）
# 项目只分析 ETF/板块/热点：6 位代码落在这些前缀里 → 当作 ETF sector 处理；
# 落在 60x/688x/000-002x/300x → 股票代码 → 显式拒绝。
_ETF_PREFIXES_SH: tuple[str, ...] = (
    "510",
    "511",
    "512",
    "513",
    "514",
    "515",
    "516",
    "517",
    "518",
    "560",
    "561",
    "562",
    "563",
    "588",
)
_ETF_PREFIXES_SZ: tuple[str, ...] = (
    "159",
    "160",
    "161",
    "162",
    "163",
    "164",
    "165",
    "166",
    "167",
    "168",
    "169",
    "184",
    "185",
    "186",
    "187",
    "188",
    "189",
)


def _is_etf_ticker(ticker: str | None) -> bool:
    if not ticker or "." not in ticker:
        return False
    code, _, suffix = ticker.upper().rpartition(".")
    if not code.isdigit() or len(code) != 6:
        return False
    if suffix == "SH":
        return any(code.startswith(p) for p in _ETF_PREFIXES_SH)
    if suffix == "SZ":
        return any(code.startswith(p) for p in _ETF_PREFIXES_SZ)
    return False


def _etf_code_from_intent(
    intent: dict[str, Any], question: str | None = None
) -> str | None:
    """Resolve an ETF ticker from an intent dict (or the raw question).

    功能 2 (单 ETF 评估) 的触发条件: 问题里出现 6 位 ETF 代码。
    ``_classify_roundtable_intent`` 会把 ETF 代码放进 ``ticker``/``sector``，
    这里兜底再从问题原文提取一次（覆盖 LLM 重分类后的情况）。
    """
    for key in ("ticker", "sector"):
        val = intent.get(key)
        if val and _is_etf_ticker(val):
            return str(val)
    ticker = _extract_ticker(question or "")
    if ticker and _is_etf_ticker(ticker):
        return ticker
    return None


def _agent_text_for(state: dict[str, Any], kind: str) -> str:
    """Pull a human-readable text snippet for the given agent from a final state."""
    if not isinstance(state, dict):
        return ""
    if kind == "market":
        obj = state.get("market_report_obj")
        if obj is not None:
            return str(
                getattr(obj, "reasoning", "") or getattr(obj, "market_state", "") or ""
            )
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


def _persist_conversation_history(
    question: str,
    answer: str,
    trade_date: str,
    intent: dict[str, Any],
    conversation_id: str | None,
) -> None:
    """Persist the final user-visible Q&A once a verdict is available."""
    q = (question or "").strip()
    a = (answer or "").strip()
    if not q or not a:
        return

    intent_name = str(intent.get("intent") or "")
    if intent_name == "market_hotspot":
        target_type = "market"
        target = "market_hotspot"
    elif intent_name == "sector":
        target_type = "sector"
        target = str(intent.get("sector") or "")
    else:
        target_type = "ticker"
        target = str(intent.get("ticker") or _extract_ticker(q) or "")

    try:
        from ..agents.memory_agent import MemoryStore

        MemoryStore().store_conversation(
            question=q,
            answer=a,
            trade_date=trade_date,
            target_type=target_type,
            target=target,
            evidence={
                "intent": intent_name,
                "route": intent.get("route") or "",
                "data_scope": intent.get("data_scope") or "",
            },
            conversation_id=conversation_id,
        )
    except Exception:
        logger.warning("conversation history persist failed", exc_info=True)


def _run_market_hotspot_roundtable_with_events(
    q: str,
    td: str,
    data_context: str,
    data_items: list[dict[str, Any]],
    conversation_id: str | None,
    provider: str | None,
    model: str | None,
    api_key: str | None,
) -> Generator[dict, None, None]:
    """跑 market_hotspot 圆桌并产出 SSE 事件 (verdict 落库 + 异常转 error)."""
    try:
        persisted_verdict = False
        for ev in _run_market_hotspot_roundtable(
            q,
            trade_date=td,
            data_context=data_context,
            data_items=data_items,
            provider=provider,
            model=model,
            api_key=api_key,
        ):
            if ev.get("type") == "verdict" and not persisted_verdict:
                _persist_conversation_history(
                    q,
                    str(ev.get("text") or ""),
                    td,
                    {"intent": "market_hotspot"},
                    conversation_id,
                )
                persisted_verdict = True
            yield ev
    except Exception as exc:
        logger.error("market hotspot roundtable failed: %s", exc)
        yield {
            "type": "error",
            "message": f"market_hotspot failed: {safe_error_message(exc)}",
        }


def run_roundtable(
    question: str,
    *,
    trade_date: str | None = None,
    conversation_id: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    session_token: str | None = None,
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
    if len(q) > _MAX_QUESTION_CHARS:
        yield {
            "type": "error",
            "message": f"q must be at most {_MAX_QUESTION_CHARS} characters.",
            "error": "question_too_long",
        }
        return
    td = _resolve_query_trade_date(q, trade_date)
    intent = _classify_roundtable_intent(q, td)

    # F3: pre-flight API key check (before any data collection).
    restore = _apply_llm_overrides(provider=provider, model=model, api_key=api_key)
    try:
        etf_code = _etf_code_from_intent(intent, q)
        # 功能 2 (单 ETF 评估) 需要 LLM 综合，即使原始意图是 sector 也要 key。
        if intent.get("intent") != "sector" or etf_code is not None:
            try:
                effective_provider = provider
                if not effective_provider:
                    from ..config import config

                    effective_provider = str(config.get("llm_provider", "qwen"))
                require_llm_api_key(effective_provider)
            except MissingAPIKeyError as exc:
                yield {
                    "type": "error",
                    "message": f"no apikey: {safe_error_message(exc)}",
                }
                return

        # Intent classification + session meta.
        # LLM semantic fallback for open intent: the keyword fast-path misses
        # natural-language questions ("今天大盘怎么样", "茅台怎么样"), which
        # used to hard-error here. Reclassify with the LLM so supported
        # questions route to a real pipeline instead.
        if intent.get("intent") == "open":
            try:
                from ..core._common import get_llm

                intent = _reclassify_open_with_llm(q, td, intent, get_llm())
            except Exception as exc:
                logger.warning("LLM open-intent reclassify failed: %s", exc)
        # intent_meta carries the full ``_classify_roundtable_intent`` shape
        # so the front-end's ``renderIntentMeta`` / ``renderProgressPlan``
        # can show label, reason, data_plan and trade_date without falling
        # back to "未知路线" / "未识别". Adding a stable ``target`` field
        # (``"<sector> | <ticker>"``) keeps the intent card consistent
        # across market_hotspot / sector / ticker / open intents.
        intent_target = intent.get("sector") or intent.get("ticker") or ""
        yield {
            "type": "intent_meta",
            "intent": intent["intent"],
            "label": intent.get("label", ""),
            "reason": intent.get("reason", ""),
            "ticker": intent["ticker"],
            "sector": intent["sector"],
            "target": intent_target,
            "data_scope": intent["data_scope"],
            "data_plan": intent.get("data_plan", []),
            "route": intent["route"],
            "trade_date": td,
        }
        # session_meta: include a ``memory`` summary so the front-end's
        # ``renderSessionMeta`` can show the running conversation count
        # instead of the static "已连接" placeholder. Falls back to
        # ``_runtime_context_status`` for richer context when present.
        try:
            from ..agents.memory_agent import MemoryStore

            _conv_groups = MemoryStore().list_conversations()
            _conv_count = sum(int(g.get("count") or 0) for g in (_conv_groups or []))
        except Exception:  # pragma: no cover - defensive
            _conv_count = 0
        _ctx = _runtime_context_status_cached() or {}
        _memory_summary = {
            "conversation_entries": _conv_count,
            "knowledge_base": _ctx.get("knowledge_base", {}),
        }
        yield {
            "type": "session_meta",
            "trade_date": td,
            "trade_date_source": "question"
            if (
                q != (question or "").strip()
                or _DATE_ISO_RE.search(q)
                or _DATE_COMPACT_RE.search(q)
            )
            else "picker",
            "conversation_id": conversation_id or "",
            "memory": _memory_summary,
        }

        # Knowledge context (if any)
        snippets = _knowledge_snippets(q)
        if snippets:
            yield {"type": "knowledge_context", "snippets": snippets}

        # ── 功能路由: 两个功能 ──
        # 1. 问题含 ETF 代码 → 功能 2: 单只 ETF 评估
        # 2. 其余 (板块名/大盘/开放问答) → 功能 1: 今日板块 + ETF 推荐
        etf_code = _etf_code_from_intent(intent, q)
        if etf_code:
            _persisted = False
            for ev in _run_single_etf_evaluation(
                etf_code, q, td, provider=provider, model=model, api_key=api_key
            ):
                if ev.get("type") == "verdict" and not _persisted:
                    _persist_conversation_history(
                        q, str(ev.get("text") or ""), td, intent, conversation_id
                    )
                    _persisted = True
                yield ev
            return
        # 开放意图 → 兜底功能 1 今日推荐 (LLM 已尝试重分类, 未识别出 ETF 代码)
        if intent.get("intent") == "open":
            intent = _make_intent(
                "market_hotspot", reason="开放意图 → 今日板块 + ETF 推荐"
            )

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
            yield {
                "type": "evidence_kpi",
                "items": _evidence_kpi_from_data_items(sector_items),
            }
            try:
                system = _create_sector_etf_trading_system()
                final_state, final_report = system.analyze(
                    intent.get("sector") or "",
                    question=q,
                    trade_date=td,
                    store_memory=False,
                )
            except Exception as exc:
                logger.error("sector ETF analysis failed: %s", exc)
                yield {
                    "type": "error",
                    "message": f"sector_etf failed: {safe_error_message(exc)}",
                }
                return
            if final_report:
                yield {
                    "type": "agent_speak",
                    "agent": "Sector ETF Agent",
                    "label": "板块ETF",
                    "icon": "📦",
                    "call_id": f"sector-etf-stub-{uuid.uuid4().hex[:8]}",
                    "ts": datetime.utcnow().isoformat() + "Z",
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
            _persist_conversation_history(
                q,
                str(
                    final_report
                    or (final_state or {}).get("final_report", "")
                    or "未生成最终结论"
                ),
                td,
                intent,
                conversation_id,
            )
            yield {
                "type": "verdict",
                "text": str(
                    final_report
                    or (final_state or {}).get("final_report", "")
                    or "未生成最终结论"
                ),
                "metadata": {"mode": "sector_etf", "trade_date": td},
            }
            return

        # ── 1. Data collection ──
        yield {"type": "data_start"}

        # Market-wide hotspot questions must stay on the market scanner path,
        # even if the user text contains an incidental ticker for comparison.
        # The generic _collect_data() path treats any ticker as a single-stock
        # analysis request, which is slower and can trigger live vendor work.
        if intent.get("intent") == "market_hotspot":
            if session_token:
                # ── 续流段: 用户已确认, 校验后直接跑圆桌 ──
                if not _is_data_ready(session_token):
                    yield {
                        "type": "error",
                        "message": "数据准备未确认或会话已过期 — 请重新提问",
                    }
                    return
                session = _DATA_PREP_SESSIONS.get(session_token)
                yield {
                    "type": "confirmation_accepted",
                    "session_token": session_token,
                }
                data_context = str(
                    (session or {}).get("coverage", {}).get("data_context") or ""
                )
                data_items = list(
                    (session or {}).get("coverage", {}).get("data_items") or []
                )
                yield from _run_market_hotspot_roundtable_with_events(
                    q,
                    td,
                    data_context,
                    data_items,
                    conversation_id,
                    provider,
                    model,
                    api_key,
                )
                return

            # ── 准备段: 数据准备 + LLM 报告 + 等待确认 ──
            # Phase 0.7 (F2 hot-path latency fix): stream build_cache progress
            # events while the cold-start scan cache is being built. Without
            # this the SSE stream is silent for 3-6 min on a fresh deploy
            # and the front-end looks frozen. The background daemon thread
            # populates the actual cache; this loop only forwards events.
            try:
                for ev in _stream_build_cache_progress(td):
                    yield ev
            except Exception as exc:
                # Bridge is best-effort — fall through to the actual scan
                # (which will be a cache hit if build finished, or trigger
                # a second build if it didn't, both idempotent).
                logger.warning("build_cache progress stream failed: %s", exc)
            try:
                bundle, context = _scan_market_hotspots(td)
                snapshot = _market_data_quality_snapshot(bundle, context)
                data_context = _format_data_quality_audit(snapshot)
                data_items = list(snapshot.get("items", []) or [])
            except Exception as exc:
                logger.warning("market hotspot scan failed: %s", exc)
                safe_message = safe_error_message(exc)
                snapshot = {
                    "coverage_score": 0,
                    "route_attempt_count": 0,
                    "items": [],
                    "remediation": [safe_message],
                }
                data_context = (
                    "数据源质量: 覆盖评分 0%; 阶段覆盖 0 次\n"
                    f"市场热点扫描失败: {safe_message}"
                )
                data_items = []
            yield {
                "type": "data_source",
                "data_scope": "market_wide",
                "items": data_items,
                "snapshot": snapshot,
                "msg": data_context,
            }
            yield {
                "type": "data_quality",
                "snapshot": snapshot,
                "msg": data_context,
            }
            yield {
                "type": "evidence_kpi",
                "items": _evidence_kpi_from_data_items(data_items),
            }
            # LLM 准备就绪报告 (ADR-0019: 失败直接报错)
            try:
                from ..agents.data_prep_agent import DataPrepReactAgent

                domains = _data_scope_domains(intent, q)
                report, trace = DataPrepReactAgent().prepare(
                    q, trade_date=td, domains=domains
                )
            except Exception as exc:
                logger.error("data prep agent failed: %s", exc)
                yield {
                    "type": "error",
                    "message": f"数据准备失败: {safe_error_message(exc)}",
                }
                return
            coverage = {
                "coverage_score": report.coverage_score,
                "status": report.status,
                "gaps": report.gaps,
                "degraded": report.degraded,
                "summary": report.summary,
                "data_context": data_context,
                "data_items": data_items,
            }
            token = _create_data_prep_session(td)
            if report.status != "insufficient":
                _mark_data_ready(token, coverage)
            yield {
                "type": "data_report",
                "report": report.model_dump(),
                "tool_calls": trace,
            }
            yield {
                "type": "confirmation_requested",
                "session_token": token,
                "coverage": coverage,
            }
            return

        try:
            data_context, data_items = _collect_data(q, td)
        except Exception as exc:
            logger.warning("data collection failed: %s", exc)
            data_context, data_items = "", []
        yield {"type": "data_source", "items": data_items, "msg": data_context[:200]}
        # v5 UI: 8-KPI evidence grid (one event right after data_source)
        yield {
            "type": "evidence_kpi",
            "items": _evidence_kpi_from_data_items(data_items),
        }

        # ── 2b. Run TradingSystem.analyze (F2, DEPRECATED ADR-0017) ──
        # 注意: 实际上 _classify_roundtable_intent 已把 ticker 转成
        # intent="open" + yield 错误, 永远不会走到这里; 这是双保险.
        from ..graph.workflow import TradingSystem

        # 不要静默 fallback 到 000001.SZ：意图是单股时必须由用户提供
        # 6 位代码（带 .SH/.SZ/.BJ 后缀）。没识别到 ticker 时走 NEUTRAL
        # 数据不足语义（ADR-0011），让用户重新问或选 ticker。
        ticker = intent.get("ticker") or _extract_ticker(q)
        if not ticker:
            yield {
                "type": "error",
                "message": (
                    "未识别到具体标的代码（6 位 + .SH/.SZ/.BJ）。"
                    "若想分析单只票，请明确写 6 位代码（例：分析 600519.SH）。"
                    "若是问板块 / 市场热点，请改写问题。"
                ),
            }
            return
        try:
            system = TradingSystem()
            final_state, final_report = system.analyze(
                ticker,
                trade_date=td,
                use_multi_agent=True,
                conversation_id=conversation_id,
            )
        except Exception as exc:
            logger.error("analyze failed: %s", exc)
            yield {
                "type": "error",
                "message": f"analyze failed: {safe_error_message(exc)}",
            }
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
                "call_id": f"ticker-stub-{kind}-{uuid.uuid4().hex[:8]}",
                "ts": datetime.utcnow().isoformat() + "Z",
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
        verdict_text = (
            final_report
            or (final_state or {}).get("final_report", "")
            or "未生成最终结论"
        )
        _persist_conversation_history(
            q,
            str(verdict_text),
            td,
            intent,
            conversation_id,
        )
        # Front-end ``handle('verdict')`` reads ``ev.metadata`` to drive the
        # cost pill + footer; the ticker path used to emit bare ``text``
        # only, so the UI always fell back to the text-length heuristic.
        # Mirror the market_hotspot / sector_etf envelopes so cost tracking
        # is accurate across all four intent buckets.
        yield {
            "type": "verdict",
            "text": str(verdict_text),
            "metadata": {
                "provider": provider or "",
                "model": model or "",
                "mode": "ticker_roundtable",
                "ticker": ticker or "",
                "trade_date": td,
            },
        }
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


def _ticker_change_pct(ticker: str, trade_date: str) -> float | None:
    """当日涨跌幅 (%) from the local daily parquet cache.

    Computed as ``(close[last] - close[prev]) / close[prev]`` over the last
    two cached bars on/before ``trade_date``. Returns ``None`` when the
    ticker has no cached daily data or fewer than two bars — the caller
    treats ``None`` as "no data" (never a fabricated 0.0).
    """
    from datetime import timedelta

    from ..data_agent.local_cache import get_cached_daily

    try:
        start = (datetime.strptime(trade_date, "%Y-%m-%d") - timedelta(days=10)).date()
    except ValueError:
        return None
    try:
        rows = get_cached_daily(
            ticker,
            start_date=start.isoformat(),
            end_date=trade_date,
            allow_online_repair=False,
        )
    except Exception as exc:  # pragma: no cover - cache is best-effort
        logger.debug("ticker change %s failed: %s", ticker, exc)
        return None
    closes: list[float] = []
    for r in sorted(
        rows, key=lambda x: str(x.get("date") or x.get("trade_date") or "")
    ):
        close = r.get("close")
        if isinstance(close, (int, float)) and not pd.isna(close):
            closes.append(float(close))
    if len(closes) < 2 or closes[-2] == 0:
        return None
    return (closes[-1] - closes[-2]) / closes[-2] * 100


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
    scanner: Any = None
    try:
        from ..data_agent.scanner import MarketScanner

        scanner = MarketScanner(top_sectors=5, top_n=20, auto_refresh_cache=False)
        scan_results = scanner.scan(trade_date) or []
    except Exception as exc:  # pragma: no cover - depends on data availability
        logger.warning("scanner.scan failed: %s", exc)
        scan_results = []

    # Real sector 涨跌幅 comes from the scan's own context: the scanner keeps
    # sector_ranking's change_pct on ``ctx["hot_sectors"]`` but never carries
    # it on ``ScanResult.extra``, so reading ``extra.get("change_pct")`` used
    # to return None → every sector showed 0.0%. Look it up from the context
    # instead so the roundtable sees the true sector move.
    scan_ctx = getattr(scanner, "_last_scan_context", {}) or {}
    sector_change_map = {
        str(s.get("sector_name") or "").strip(): float(s.get("change_pct") or 0)
        for s in (scan_ctx.get("hot_sectors") or [])
        if str(s.get("sector_name") or "").strip()
    }

    # Aggregate sectors from scan results
    sector_acc: dict[str, dict[str, Any]] = {}
    for r in scan_results:
        sector = (r.sector or "").strip()
        if not sector:
            continue
        acc = sector_acc.setdefault(
            sector,
            {
                "sector": sector,
                "score": 0.0,
                "change_pct": sector_change_map.get(sector, 0.0),
                "members": [],
            },
        )
        acc["score"] = max(acc["score"], float(r.score or 0))
        if r.name and r.ticker:
            acc["members"].append(
                {
                    "code": r.ticker,
                    "name": r.name,
                    "change_pct": _ticker_change_pct(r.ticker, trade_date),
                }
            )
    top_sectors = sorted(
        sector_acc.values(),
        key=lambda x: x["score"],
        reverse=True,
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
            top_sectors=5,
            top_etfs_per_sector=2,
            auto_refresh_cache=False,
        )
        candidates = selector.select(trade_date) or []
        for cand in candidates:
            for etf in cand.etfs or []:
                code = (etf.code or "").upper()
                if not (
                    re.match(r"^5\d{5}\.SH$", code) or re.match(r"^1\d{5}\.SZ$", code)
                ):
                    continue
                etf_pool.append(
                    {
                        "code": code,
                        "name": etf.name or "",
                        "sector": cand.sector_name or "",
                        "score": float(cand.score or 0),
                    }
                )
    except Exception as exc:  # pragma: no cover
        logger.warning("SectorETFSelector failed: %s", exc)

    return top_sectors, gainers, etf_pool


def _run_market_hotspot_roundtable(
    question: str,
    *,
    trade_date: str,
    data_context: str = "",
    data_items: list[dict[str, Any]] | None = None,
    provider: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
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

    import time as _time

    # P1: 阶段计时 — UI 端 metadata.timings 直接消费
    _t0_data = _time.monotonic()
    _t0_roundtable = 0.0

    yield {
        "type": "market_hotspot_start",
        "msg": "启动真 AutoGen 4 圆桌: 市场/分析/审计/风控",
    }

    # ── A. Collect data context (top sectors / gainers / etf pool) ──
    top_sectors, gainers, etf_pool = _collect_market_hotspot_data(trade_date)
    _t_data_ms = int((_time.monotonic() - _t0_data) * 1000)
    yield {
        "type": "market_hotspot_data",
        "trade_date": trade_date,
        "top_sectors": top_sectors,
        "gainers": gainers,
        "etf_pool_size": len(etf_pool),
    }

    # ── B. Run real AutoGen 4-agent roundtable (streaming) ──
    # Drive the async stream in a sub-event-loop inside a thread so we can
    # forward "speaking" / "speak" / "done_speaking" markers to SSE in real
    # time. The previous blocking call waited for the full run to finish
    # before any UI update, which made the dashboard look stalled.
    import queue as _queue
    import threading as _threading
    from ..roundtable.base_autogen_roundtable import RoundtableStatus

    roundtable_kwargs: dict[str, str] = {}
    if provider:
        roundtable_kwargs["provider"] = provider
    if model:
        roundtable_kwargs["model"] = model
    roundtable = MarketHotspotAutogenRoundtable(**roundtable_kwargs)
    _ev_queue: _queue.Queue = _queue.Queue()
    _DONE = object()
    _result_holder: list[Any] = [None]
    _exc_holder: list[BaseException | None] = [None]
    _t0_roundtable = _time.monotonic()

    def _drive():
        restore = _apply_llm_overrides(provider=provider, model=model, api_key=api_key)
        try:

            async def _consume():
                async for kind, payload in roundtable.run_stream(
                    question=question or "市场热点扫描",
                    trade_date=trade_date,
                    top_sectors=top_sectors,
                    gainers=gainers,
                    etf_pool=etf_pool,
                ):
                    _ev_queue.put((kind, payload))
                _ev_queue.put(_DONE)

            asyncio.run(_consume())
        except BaseException as exc:  # noqa: BLE001
            _exc_holder[0] = exc
            _ev_queue.put(_DONE)
        finally:
            restore()

    _t = _threading.Thread(target=_drive, daemon=True)
    _t.start()

    while True:
        _item = _ev_queue.get()
        if _item is _DONE:
            break
        _kind, _payload = _item
        if _kind == "speaking":
            _source = str(_payload.get("agent") or "")
            _display = _MARKET_HOTSPOT_AGENT_DISPLAY.get(
                _source,
                (_source, _source, "💬", "discussion"),
            )
            _agent_name, _label, _icon, _phase = _display
            _seat_id = _source.lower().replace("_agent", "")
            yield {
                "type": "agent_speaking",
                "agent": _agent_name,
                "label": _label,
                "icon": _icon,
                "phase": _phase,
                "role": _agent_name,
                "seat_id": _seat_id,
                "status": "speaking",
            }
        elif _kind == "speak":
            _source = str(_payload.get("agent") or "")
            _display = _MARKET_HOTSPOT_AGENT_DISPLAY.get(
                _source,
                (_source, _source, "💬", "discussion"),
            )
            _agent_name, _label, _icon, _phase = _display
            _seat_id = _source.lower().replace("_agent", "")
            yield {
                "type": "agent_speak",
                "agent": _agent_name,
                "label": _label,
                "icon": _icon,
                "call_id": str(_payload.get("call_id") or ""),
                "model": str(_payload.get("model") or ""),
                "token_usage": _payload.get("token_usage") or {},
                "ts": str(_payload.get("ts") or ""),
                "text": str(_payload.get("text") or ""),
                "phase": _phase,
                "role": _agent_name,
                "seat_id": _seat_id,
                "status": "speaking",
            }
            yield {
                "type": "agent_done",
                "agent": _agent_name,
                "phase": _phase,
                "seat_id": _seat_id,
            }
        elif _kind == "done_speaking":
            # Optional: the seat goes back to idle. We don't yield a separate
            # event here because ``agent_done`` already fires right after
            # ``agent_speak`` in the same flush; the frontend will
            # visually mark the seat done on ``agent_done``.
            continue
        elif _kind == "status":
            # Run-level status is informational; the UI already reflects
            # progress through the speaking / speak events.
            continue
        elif _kind == "result":
            _result_holder[0] = _payload

    if _exc_holder[0] is not None:
        safe_message = safe_error_message(_exc_holder[0])
        logger.error("market-hotspot AutoGen roundtable crashed: %s", safe_message)
        yield {
            "type": "error",
            "message": f"market_hotspot_roundtable: {safe_message}",
        }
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
                "final_decisions_applied": False,
                "roundtable_status": "failed",
                "timings": {
                    "data_ms": _t_data_ms,
                    "roundtable_ms": int((_time.monotonic() - _t0_roundtable) * 1000),
                    "total_ms": int((_time.monotonic() - _t0_data) * 1000),
                },
            },
        }
        return

    result = _result_holder[0]
    if result is None:
        logger.error("market-hotspot stream ended without a result event")
        return
    # Quick health check on the result so we can fall through to the soft
    # fallback path below if the run status is FAILED.
    _status = getattr(result, "status", RoundtableStatus.COMPLETED)
    if _status == RoundtableStatus.FAILED:
        logger.error(
            "market-hotspot AutoGen round table FAILED: %s",
            getattr(result, "error", ""),
        )
        yield {
            "type": "error",
            "message": f"market_hotspot_roundtable: {safe_error_message(getattr(result, 'error', 'failed'))}",
        }
        fallback = etf_pool[:3]
        etf_payload = [
            {
                "code": e["code"],
                "name": e["name"],
                "reason": f"板块 {e['sector']} 评分 {e['score']:.1f} (圆桌降级, 走兜底)",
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
            "text": "## 市场热点 + ETF 推荐\n(圆桌降级, 走兜底推荐)\n\n" + DISCLAIMER,
            "metadata": {
                "provider": "fallback",
                "mode": "market_hotspot_roundtable_fallback",
                "model": "",
                "final_decisions_applied": False,
                "roundtable_status": "failed",
                "timings": {
                    "data_ms": _t_data_ms,
                    "roundtable_ms": int((_time.monotonic() - _t0_roundtable) * 1000),
                    "total_ms": int((_time.monotonic() - _t0_data) * 1000),
                },
            },
        }
        return

    # ── D. Emit agent_stance (站队卡片) before the headline ETF list ──
    # ``result.agent_outputs`` 里每个 agent 都有 support/caution/block 立场
    # (market_hotspot_autogen 已提取)。之前只发 agent_speak 文本, 前端看不到站队。
    stance_items: list[dict[str, Any]] = []
    for item in result.agent_outputs or []:
        agent = getattr(item, "agent", None) or (
            item.get("agent") if isinstance(item, dict) else None
        )
        if not agent:
            continue
        stance_items.append(
            {
                "agent": str(agent),
                "stance": str(
                    getattr(item, "stance", None)
                    or (item.get("stance") if isinstance(item, dict) else None)
                    or ""
                ),
                "summary": str(
                    getattr(item, "summary", None)
                    or (item.get("summary") if isinstance(item, dict) else None)
                    or ""
                )[:160],
            }
        )
    if stance_items:
        yield {"type": "agent_stance", "items": stance_items}

    # ── E. Emit etf_recommendation event (the headline output) ──
    etf_payload = [rec.to_dict() for rec in (result.etf_recommendations or [])]
    _result_status = getattr(result, "status", RoundtableStatus.COMPLETED)
    _result_error_code = getattr(result, "error_code", "") or ""
    _result_termination = getattr(result, "termination_reason", "") or ""
    _etf_recommendation_event = {
        "type": "etf_recommendation",
        "items": etf_payload,
        "disclaimer": result.disclaimer or DISCLAIMER,
        "fallback": False,
        "trade_date": trade_date,
        "warnings": list(result.warnings or []),
        "roundtable_status": str(_result_status),
        "risk_veto": _result_error_code == "all_candidates_risk_blocked",
        # v6.5.10 (issue 2026-08-06-1648): Risk 否决时拿低相关板块 ETF 作为反方案
        # 前端 verdict 块会显示「Risk 否决了热门, 这些是同交易日控制集中度的替代」。
        "risk_veto_alternatives": list(
            getattr(result, "risk_veto_alternatives", []) or []
        ),
    }
    yield _etf_recommendation_event

    # ── E. Final verdict ──
    _t_roundtable_ms = int((_time.monotonic() - _t0_roundtable) * 1000)
    _t_total_ms = int((_time.monotonic() - _t0_data) * 1000)
    _final_decisions_applied = bool(etf_payload) and not (
        _result_error_code == "all_candidates_risk_blocked"
    )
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
            # 2026-08-04 圆桌复盘: 这些字段之前一直缺, UI 端
            # metadata.timings / final_decisions_applied 永远显示 "-"/false.
            "timings": {
                "data_ms": _t_data_ms,
                "roundtable_ms": _t_roundtable_ms,
                "total_ms": _t_total_ms,
            },
            "final_decisions_applied": _final_decisions_applied,
            "roundtable_status": str(_result_status),
            "termination_reason": _result_termination,
            # ADR-0018 PR-2b: 结构化终止 3 字段透出, 前端可显示"为什么终止"
            "termination_kind": getattr(result, "termination_kind", "") or "",
            "termination_detail": getattr(result, "termination_detail", "") or "",
            "termination_source": getattr(result, "termination_source", "") or "",
            "risk_veto": _result_error_code == "all_candidates_risk_blocked",
            # v6.5.10: 与 etf_recommendation event 同字段, 便于前端统一读 metadata.risk_veto_alternatives
            "risk_veto_alternatives": list(
                getattr(result, "risk_veto_alternatives", []) or []
            ),
        },
    }


# ═══════════════════════════════════════════════════════════════
#  功能 2 — 单只 ETF 评估 (数据 + 确定性风控/技术面 + 历史回测 → LLM 综合)
# ═══════════════════════════════════════════════════════════════


def _normalize_etf_daily_frame(
    daily_rows: list[dict[str, Any]],
) -> pd.DataFrame:
    """Normalize vendor ETF daily rows (column names vary) into a backtest frame."""
    if not daily_rows:
        return pd.DataFrame()
    df = pd.DataFrame(daily_rows)
    date_col = next(
        (c for c in ("trade_date", "datetime", "date") if c in df.columns), None
    )
    if date_col is None:
        return pd.DataFrame()

    def _num(col: str) -> pd.Series:
        if col in df.columns:
            return pd.to_numeric(df[col], errors="coerce")
        return pd.Series([None] * len(df), index=df.index)

    out = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(df[date_col], errors="coerce"),
            "open": _num("open"),
            "high": _num("high"),
            "low": _num("low"),
            "close": _num("close"),
            "volume": _num("volume"),
            "amount": _num("amount"),
            "pct_chg": _num("pct_chg") if "pct_chg" in df.columns else _num("pctChg"),
        }
    )
    return (
        out.dropna(subset=["trade_date", "close"])
        .sort_values("trade_date")
        .reset_index(drop=True)
    )


def _etf_period_return(df: pd.DataFrame, days: int) -> float | None:
    if len(df) < days + 1:
        return None
    base = float(df["close"].iloc[-(days + 1)])
    if not base:
        return None
    return float(df["close"].iloc[-1]) / base - 1.0


def _etf_max_drawdown(df: pd.DataFrame) -> float:
    if df.empty:
        return 0.0
    closes = df["close"].astype(float)
    peak = closes.cummax()
    dd = (closes - peak) / peak
    return float(dd.min()) if not dd.empty else 0.0


def _backtest_etf_evidence(df: pd.DataFrame, etf_code: str) -> dict[str, Any]:
    """多入场点历史回测: 过去至多 30 个交易日各买入, 取 primary 持有期收益算胜率."""
    from ..backtest.engine import BacktestEngine

    if df.empty or not {"trade_date", "open", "close"}.issubset(df.columns):
        return {"status": "unavailable", "note": "缺少回测所需日线字段"}
    engine = BacktestEngine()
    primary = int(engine.primary_days)
    entries: list[float] = []
    max_dd = 0.0
    start_i = max(len(df) - 40, 0)
    for i in range(len(df) - 1, start_i - 1, -1):
        if i + 1 + primary >= len(df):
            continue  # 未来行不够持有 primary 天
        entry_ts = df.iloc[i]["trade_date"]
        entry_date = entry_ts.date() if hasattr(entry_ts, "date") else entry_ts
        res = engine.run_single(df, entry_date, etf_code, is_etf=True)
        r = (res.returns or {}).get(primary)
        if r is None:
            continue
        entries.append(float(r))
        max_dd = min(max_dd, float(res.max_drawdown or 0))
    if not entries:
        return {"status": "unavailable", "note": "历史样本无可成交收益"}
    wins = sum(1 for r in entries if r > 0)
    return {
        "status": "ok",
        "sample_size": len(entries),
        "win_rate": round(wins / len(entries), 3),
        "avg_return_5d": round(sum(entries) / len(entries), 4),
        "max_drawdown": round(max_dd, 4),
        "holding_days": primary,
    }


def _run_single_etf_evaluation(
    etf_code: str,
    question: str,
    trade_date: str,
    *,
    provider: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
) -> Generator[dict, None, None]:
    """功能 2: 单只 ETF 评估 — 数据采集 + 确定性风控/技术面 + 历史回测 → LLM 综合.

    SSE 事件: ``data_start`` / ``data_source`` → ``agent_speak`` (评估) →
    ``verdict``。数据不足时不虚构, 明确给"无法评估"。
    """
    import time as _time
    from datetime import date as _date, datetime as _dt, timedelta as _td

    from ..config import config
    from ..data_agent.vendor_router import route_to_vendor

    _t0 = _time.monotonic()
    try:
        end = (
            _dt.strptime(trade_date, "%Y-%m-%d").date() if trade_date else _date.today()
        )
    except (TypeError, ValueError):
        end = _date.today()
    start = end - _td(days=120)

    yield {"type": "data_start", "data_scope": "etf_eval", "ticker": etf_code}

    daily_rows: list[dict[str, Any]] = []
    spot_row: dict[str, Any] = {}
    info_row: dict[str, Any] = {}
    try:
        raw = route_to_vendor(
            "get_etf_daily",
            code=etf_code,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
        )
        if isinstance(raw, list):
            daily_rows = raw
    except Exception as exc:
        logger.warning(
            "etf_eval daily failed for %s: %s",
            etf_code,
            exc,
        )
    try:
        spots = route_to_vendor(
            "get_etf_spot", trade_date=trade_date or end.isoformat()
        )
        if isinstance(spots, list):
            spot_row = next(
                (s for s in spots if str(s.get("code", "")).upper() == etf_code),
                {},
            )
    except Exception as exc:
        logger.warning(
            "etf_eval spot failed for %s: %s",
            etf_code,
            exc,
        )
    try:
        info = route_to_vendor("get_etf_info", code=etf_code)
        if isinstance(info, dict):
            info_row = info
    except Exception as exc:
        logger.warning(
            "etf_eval info failed for %s: %s",
            etf_code,
            exc,
        )

    df = _normalize_etf_daily_frame(daily_rows)

    items = [
        {
            "name": f"ETF日线 {len(df)}天",
            "icon": "📈",
            "count": int(len(df)),
            "status": "ok" if len(df) else "err",
        },
        {
            "name": "流动性",
            "icon": "💧",
            "count": 1,
            "status": "ok" if spot_row else "warn",
        },
        {"name": "历史回测", "icon": "🧪", "count": 0, "status": "plan"},
    ]
    yield {
        "type": "data_source",
        "data_scope": "etf_eval",
        "items": items,
        "msg": f"单 ETF 评估链路: 采集 {etf_code} 日线/现货/基金信息, 跑确定性风控 + 历史回测。",
    }
    yield {"type": "evidence_kpi", "items": _evidence_kpi_from_data_items(items)}

    if df.empty:
        text = (
            f"# 单 ETF 评估\n\n**{etf_code}**：当日无可用日线数据，无法评估。\n\n"
            "请确认代码正确，或稍后重试（数据源可能暂时不可用）。"
        )
        yield {
            "type": "agent_speak",
            "agent": "ETF 评估 Agent",
            "label": "ETF评估",
            "icon": "📦",
            "call_id": f"etf-eval-{uuid.uuid4().hex[:8]}",
            "ts": datetime.utcnow().isoformat() + "Z",
            "text": text,
            "phase": "discussion",
            "role": "etf_eval",
            "seat_id": "etf_eval",
            "status": "speaking",
        }
        yield {
            "type": "agent_done",
            "agent": "ETF 评估 Agent",
            "phase": "discussion",
            "seat_id": "etf_eval",
        }
        yield {
            "type": "verdict",
            "text": text,
            "metadata": {
                "mode": "etf_eval",
                "trade_date": trade_date,
                "etf_code": etf_code,
                "timings": {
                    "total_ms": int((_time.monotonic() - _t0) * 1000),
                },
            },
        }
        return

    # ── 确定性风控 + 技术面 ──
    latest = df.iloc[-1]
    close = float(latest["close"]) if not pd.isna(latest["close"]) else None
    amount_series = df["amount"].dropna()
    amount_5d = float(amount_series.tail(5).mean()) if len(amount_series) else None
    amount_last = float(latest["amount"]) if not pd.isna(latest["amount"]) else None
    ret_20 = _etf_period_return(df, 20)
    ret_60 = _etf_period_return(df, 60)
    max_dd_60 = _etf_max_drawdown(df.tail(60))

    th = config.get("etf_execution_thresholds", {})
    min_turnover = int(th.get("min_avg_daily_turnover_cny", 50_000_000))
    liquidity_ok = amount_5d is not None and amount_5d >= min_turnover

    premium = spot_row.get("premium_discount")
    if premium is None and isinstance(spot_row.get("raw"), dict):
        premium = spot_row["raw"].get("基金折价率")
    try:
        premium_f = float(premium) if premium is not None else None
    except (TypeError, ValueError):
        premium_f = None
    premium_ok = premium_f is None or -2.0 <= premium_f <= 2.0

    try:
        from ..data_agent.sector_etf import SectorETFSelector

        trend = float(SectorETFSelector._etf_trend_quality(etf_code) or 0.0)
    except Exception:
        trend = 0.5

    bt = _backtest_etf_evidence(df, etf_code)

    score = 50.0
    if liquidity_ok:
        score += 10
    if premium_ok:
        score += 10
    if ret_20 is not None and ret_20 > 0:
        score += 10
    if ret_60 is not None and ret_60 > 0:
        score += 10
    if trend >= 0.6:
        score += 10
    if bt.get("status") == "ok":
        if bt["win_rate"] >= 0.6:
            score += 10
        elif bt["win_rate"] <= 0.4:
            score -= 10
    score = max(0, min(100, int(score)))
    if score >= 70:
        verdict_word = "合适"
    elif score >= 50:
        verdict_word = "关注"
    else:
        verdict_word = "不合适"

    evidence = {
        "etf_code": etf_code,
        "name": str(info_row.get("name") or spot_row.get("name") or ""),
        "close": close,
        "amount_5d_cny": round(amount_5d, 0) if amount_5d is not None else None,
        "amount_last_cny": round(amount_last, 0) if amount_last is not None else None,
        "min_turnover_cny": min_turnover,
        "liquidity_ok": liquidity_ok,
        "premium_pct": premium_f,
        "premium_ok": premium_ok,
        "ret_20d": round(ret_20, 4) if ret_20 is not None else None,
        "ret_60d": round(ret_60, 4) if ret_60 is not None else None,
        "max_drawdown_60d": round(max_dd_60, 4),
        "trend_score": round(trend, 2),
        "backtest": bt,
        "score": score,
        "verdict": verdict_word,
    }

    # ── LLM 综合 ──
    from ..core._common import get_llm

    prompt = (
        f"你是 A 股 ETF 研究员。评估 {etf_code} 当前是否值得关注/买入。\n"
        "以下证据全部来自确定性计算, 只基于这些数据回答, 不臆测:\n"
        + json.dumps(evidence, ensure_ascii=False, indent=2)
        + "\n\n请用中文给出 ≤250 字结论, Markdown, 结构:\n"
        "## 结论: 合适 / 关注 / 不合适\n"
        "**评分**: {score}/100\n"
        "**要点**: 3-5 条短句(流动性/折溢价/趋势/回测胜率/风险)\n"
        "**风险提示**: 1-2 条\n"
    )
    try:
        llm = get_llm()
        answer = str(
            llm.chat(
                [
                    ("system", "你是严谨的 A 股 ETF 研究员, 基于硬数据回答, 不虚构。"),
                    ("human", prompt),
                ],
                temperature=0.2,
                max_tokens=1200,
            )
        ).strip()
    except Exception as exc:
        logger.warning("etf_eval LLM synthesis failed: %s", exc)
        premium_note = (
            f"折溢价 {premium_f:+.2f}% 合规"
            if premium_f is not None
            else "折溢价无数据"
        )
        bt_win = bt.get("win_rate", "-")
        answer = (
            f"## 结论: {verdict_word}\n"
            f"**评分**: {score}/100\n"
            f"**要点**: 5日均成交额 {'达标' if liquidity_ok else '不足'}；"
            f"{premium_note}；"
            f"60日涨跌 {ret_60:.1%}；回测胜率 {bt_win}。\n"
            f"**风险**: LLM 综合失败, 以上为确定性指标直接结论。"
        )

    yield {
        "type": "agent_speak",
        "agent": "ETF 评估 Agent",
        "label": "ETF评估",
        "icon": "📦",
        "call_id": f"etf-eval-{uuid.uuid4().hex[:8]}",
        "ts": datetime.utcnow().isoformat() + "Z",
        "text": answer,
        "phase": "discussion",
        "role": "etf_eval",
        "seat_id": "etf_eval",
        "status": "speaking",
    }
    yield {
        "type": "agent_done",
        "agent": "ETF 评估 Agent",
        "phase": "discussion",
        "seat_id": "etf_eval",
    }
    yield {
        "type": "verdict",
        "text": answer,
        "metadata": {
            "mode": "etf_eval",
            "trade_date": trade_date,
            "etf_code": etf_code,
            "provider": provider or "",
            "model": model or "",
            "score": score,
            "verdict": verdict_word,
            "evidence": evidence,
            "timings": {"total_ms": int((_time.monotonic() - _t0) * 1000)},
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
    if len(q) > _MAX_QUESTION_CHARS:
        return {
            "mode": "preview",
            "type": "error",
            "error": "question_too_long",
            "message": f"q must be at most {_MAX_QUESTION_CHARS} characters.",
            "max_chars": _MAX_QUESTION_CHARS,
        }
    td = _resolve_query_trade_date(q, trade_date)
    intent = _classify_roundtable_intent(q, td)
    profile = _data_source_profile(
        intent["data_scope"], with_ticker=bool(intent.get("ticker"))
    )
    ctx = _runtime_context_status_cached()
    snippets = (
        _knowledge_snippets(q) if not intent["intent"] == "market_hotspot" else []
    )
    from ..config import config

    if intent["intent"] == "market_hotspot":
        try:
            from ..data_agent import cache_readiness

            readiness = cache_readiness.build_local_cache_readiness(td)
        except Exception as exc:
            safe_message = safe_error_message(exc)
            readiness = {
                "status": "unknown",
                "score": 0,
                "items": [],
                "remediation": [safe_message],
            }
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
    data_sources = _data_source_profile(
        {"data_vendors": config.get("data_vendors", {})}
    )
    trade_date_source = (
        "question"
        if (_DATE_ISO_RE.search(q) or _DATE_COMPACT_RE.search(q))
        else "picker"
    )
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


def _data_freshness_note(needs: list[dict[str, Any]], td: str) -> str:
    """只读评估数据新鲜度, 返回一行摘要; 不触发刷新 (避免与 DataAgent/
    Scanner 自身的采集并发写 parquet 竞态)。ticker/sector 路径的实际刷新
    仍由现有 DataAgent / scanner(auto_refresh) 负责。"""
    try:
        from ..data_agent.data_coordinator import DataCoordinator

        res = DataCoordinator().resolve(needs, td, background=False)
        stale = [s.artifact for s in res.statuses if s.state in ("stale", "missing")]
        if not stale:
            return ""
        return f"数据状态: {'、'.join(stale[:6])} 缺失或陈旧"
    except Exception as exc:  # pragma: no cover - 增强, 失败不影响采集
        logger.debug("freshness note failed: %s", exc)
        return ""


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
            from ..data_agent.data_coordinator import ticker_needs

            note = _data_freshness_note(ticker_needs(ticker), td)
            if note:
                context_parts.append(note)
            items.append(
                {"name": f"标的数据 {ticker}", "icon": "📊", "status": "ok", "count": 0}
            )
            try:
                run = DataAgent().run(
                    DataAgentRequest(
                        ticker=ticker,
                        trade_date=td,
                        include_market=True,
                        include_capital_flow=True,
                        include_news=True,
                        include_factors=True,
                        include_risk=True,
                        use_react_planner=False,
                    )
                )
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
                context_parts.append(
                    f"风险状态: {'⻛险' if risk.get('risk_data_available') else '无数据'}"
                )

                n_price = len(t2.get("price_data", []) or [])
                n_factors = len(t2.get("factors", []) or [])
                n_events = len(t2.get("events", []) or [])
                items.append(
                    {
                        "name": "日线行情",
                        "icon": "📈",
                        "count": n_price,
                        "status": "ok" if n_price else "warn",
                    }
                )
                items.append(
                    {
                        "name": "量化因子",
                        "icon": "🔬",
                        "count": n_factors,
                        "status": "ok" if n_factors else "warn",
                    }
                )
                items.append(
                    {
                        "name": "事件数据",
                        "icon": "📰",
                        "count": n_events,
                        "status": "ok" if n_events else "warn",
                    }
                )

            except Exception as e:
                logger.warning("ticker data failed: %s", e)
                context_parts.append(f"标的 {ticker} 数据采集失败: {e}")
                items.append(
                    {
                        "name": f"{ticker} 数据",
                        "icon": "❌",
                        "count": 0,
                        "status": "err",
                    }
                )

        else:
            # Market-level data
            items.append({"name": "市场扫描", "icon": "📡", "status": "ok", "count": 0})
            try:
                from ..data_agent.data_coordinator import sector_needs
                from ..data_agent.scanner import MarketScanner

                note = _data_freshness_note(sector_needs(), td)
                if note:
                    context_parts.append(note)

                scanner = MarketScanner(
                    top_sectors=5, top_n=10, auto_refresh_cache=True
                )
                results = scanner.scan(td)
                if results:
                    top = results[:5]
                    for r in top:
                        context_parts.append(
                            f"热门: {r.name}({r.ticker}) {r.sector} 得分{r.score:.0f}"
                        )
                    items.append(
                        {
                            "name": "热点标的",
                            "icon": "🔥",
                            "count": len(top),
                            "status": "ok",
                        }
                    )
                    items.append(
                        {
                            "name": "板块扫描",
                            "icon": "🎯",
                            "count": len(set(r.sector for r in results[:10])),
                            "status": "ok",
                        }
                    )
                else:
                    context_parts.append("未发现明显热点")
                    items.append(
                        {"name": "热点标的", "icon": "🔥", "count": 0, "status": "warn"}
                    )
            except Exception as e:
                logger.warning("scan failed: %s", e)
                context_parts.append(f"市场扫描失败: {e}")
                items.append(
                    {"name": "市场扫描", "icon": "❌", "count": 0, "status": "err"}
                )

            # Sector data if sector mentioned
            sector = _infer_sector(question)
            if sector:
                items.append(
                    {
                        "name": f"板块: {sector}",
                        "icon": "📦",
                        "status": "ok",
                        "count": 0,
                    }
                )
                try:
                    from ..data_agent.sector_etf import SectorETFSelector

                    sel = SectorETFSelector(auto_refresh_cache=False)
                    exp = sel.explain_sector(sector, td)
                    if exp.get("score"):
                        context_parts.append(
                            f"板块{sector}: 评分{exp['score']:.1f} 结论{exp.get('verdict', '?')}"
                        )
                        reasons = exp.get("reasons", [])[:3]
                        if reasons:
                            for r in reasons:
                                context_parts.append(f"  - {r}")
                except Exception as e:
                    logger.warning("sector data failed: %s", e)

    except Exception as e:
        logger.error("data collection failed: %s", e)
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
#  HTTP endpoints
# ═══════════════════════════════════════════════════════════════

_LIVE_RUN_LOCK = threading.Lock()

# ── 数据准备确认 gate (spec 2026-08-06 §4/§5) ────────────────
# 内存态会话: session_token → {trade_date, data_ready, coverage}
# 首版不持久化 (YAGNI): 刷新/重启后需重新提问。
_DATA_PREP_SESSIONS: dict[str, dict[str, Any]] = {}
_DATA_PREP_LOCK = threading.Lock()
_DATA_PREP_TOKEN_TTL_SECONDS = 3600


def _create_data_prep_session(trade_date: str) -> str:
    token = uuid.uuid4().hex
    with _DATA_PREP_LOCK:
        _DATA_PREP_SESSIONS[token] = {
            "trade_date": trade_date,
            "data_ready": False,
            "coverage": {},
            "created_at": time.time(),
        }
    return token


def _is_data_ready(token: str) -> bool:
    with _DATA_PREP_LOCK:
        session = _DATA_PREP_SESSIONS.get(token)
        if not session:
            return False
        if time.time() - session.get("created_at", 0) > _DATA_PREP_TOKEN_TTL_SECONDS:
            return False
        return bool(session.get("data_ready"))


def _mark_data_ready(token: str, coverage: dict[str, Any]) -> None:
    with _DATA_PREP_LOCK:
        if token in _DATA_PREP_SESSIONS:
            _DATA_PREP_SESSIONS[token]["data_ready"] = True
            _DATA_PREP_SESSIONS[token]["coverage"] = coverage


def confirm_data_prep(token: str) -> bool:
    """用户点确认: 校验会话存在 + 数据已就绪 (幂等)."""
    with _DATA_PREP_LOCK:
        session = _DATA_PREP_SESSIONS.get(token)
        if not session:
            return False
        if time.time() - session.get("created_at", 0) > _DATA_PREP_TOKEN_TTL_SECONDS:
            return False
        if not session.get("data_ready"):
            return False
        return True


@app.get("/api/v1/system/status")
async def api_status():
    from ..config import config

    return {
        "status": "ok",
        "llm_provider": config.get("llm_provider", "-"),
        "llm_model": config.get("llm_model", "-"),
    }


# v6.6 (chat-first): LLM 配置端点 — 主 JS (drawer LLM Key tab) 调用
# 返回 masked api key + 当前 active provider + 可用 provider 列表
# (注意: 返回纯数据字典, 由全局响应包装器统一加 {ok, data, meta} 框架)
@app.get("/api/v1/system/llm-config")
async def api_llm_config():
    from ..config import config
    import os

    raw_key = config.get("llm_api_key", "") or os.environ.get("ATA_LLM_API_KEY", "") or ""
    # Mask all but last 4 chars
    masked = ("*" * max(0, len(raw_key) - 4)) + raw_key[-4:] if raw_key else ""
    active = config.get("llm_provider", "minimax")

    return {
        "active_provider": active,
        "api_key_masked": masked,
        "base_url": config.get("llm_base_url", ""),
        "model": config.get("llm_model", ""),
        "providers": [
            {"id": "minimax",   "name": "MiniMax",   "default_model": "MiniMax-Text-01"},
            {"id": "openai",    "name": "OpenAI",    "default_model": "gpt-4o"},
            {"id": "anthropic", "name": "Anthropic", "default_model": "claude-3-5-sonnet"},
            {"id": "deepseek",  "name": "DeepSeek",  "default_model": "deepseek-r1"},
        ],
    }


# /api/health removed 2026-07-31 (Layer 1-E): duplicate of /healthz.
# Replaced by /healthz (K8s liveness) and /readyz (K8s readiness).


@app.get("/api/v1/roundtable/conversations")
async def api_conversations():
    """Return the conversation history index for the side panel."""
    from ..agents.memory_agent import MemoryStore

    store = MemoryStore()
    return JSONResponse(content={"items": store.list_conversations()})


@app.get("/api/v1/roundtable/conversations/{conversation_id}")
async def api_get_conversation(conversation_id: str):
    from ..agents.memory_agent import MemoryStore

    store = MemoryStore()
    entries = store.get_conversation(conversation_id)
    # Use 'items' key for the entry list to match the web client contract;
    # 204 + empty body for unknown ids keeps DELETE-friendly semantics.
    if not entries:
        return JSONResponse(content={"items": []}, status_code=200)
    return JSONResponse(content={"items": entries})


@app.delete("/api/v1/roundtable/conversations/{conversation_id}")
async def api_delete_conversation(conversation_id: str):
    from ..agents.memory_agent import MemoryStore

    store = MemoryStore()
    removed = store.delete_conversation(conversation_id)
    if not removed:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="conversation not found")
    return Response(status_code=204)


@app.post("/api/v1/roundtable/confirm")
async def api_roundtable_confirm(payload: dict[str, Any]):
    """确认数据就绪 → 解锁续流 (幂等). 失败返回 404/409 语义."""
    token = str(payload.get("session_token") or "").strip()
    if not token:
        return JSONResponse(
            content={"type": "error", "message": "missing session_token"},
            status_code=400,
        )
    if not confirm_data_prep(token):
        return JSONResponse(
            content={
                "type": "locked",
                "message": "数据准备未就绪或会话已过期 — 请重新提问",
            },
            status_code=200,
        )
    return JSONResponse(
        content={"type": "confirmed", "ok": True, "session_token": token},
        status_code=200,
    )


@app.post("/api/v1/roundtable/audit")
async def api_roundtable_audit(payload: dict[str, Any]):
    requested_trade_date = payload.get("trade_date")
    if requested_trade_date is None or str(requested_trade_date).strip() == "":
        trade_date = date.today().isoformat()
    else:
        trade_date = _normalize_iso_trade_date(requested_trade_date)
        if trade_date is None:
            return _invalid_trade_date_response()
    if not bool(payload.get("live_confirmed")):
        return JSONResponse(
            content={
                "type": "locked",
                "message": "数据源审计已锁定 — 请先允许真实采集",
            },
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
            # Phase 0.7: stream build_cache progress to keep the audit UI
            # alive while the cold-start scan cache is being built.
            try:
                for ev in _stream_build_cache_progress(trade_date):
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            except Exception as exc:
                logger.warning("audit build_cache progress stream failed: %s", exc)
            bundle, context = _scan_market_hotspots(trade_date)
            snapshot = _market_data_quality_snapshot(bundle, context)
            audit = _format_data_quality_audit(snapshot)
            yield f"data: {json.dumps({'type': 'data_source', 'status': 'ok', 'msg': audit, 'snapshot': snapshot, 'items': snapshot.get('items', [])}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'audit_complete', 'status': 'ok', 'msg': '数据源审计完成'}, ensure_ascii=False)}\n\n"
        except Exception as exc:
            logger.error("data audit failed: %s", exc)
            yield f"data: {json.dumps({'type': 'error', 'message': safe_error_message(exc)}, ensure_ascii=False)}\n\n"
        finally:
            _LIVE_RUN_LOCK.release()

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/v1/roundtable/run")
async def api_roundtable_post(payload: dict[str, Any], request: Request):
    """POST variant — accepts the full envelope (q, trade_date, conversation_id,
    provider/model/api_key overrides) in the body."""
    q = str(payload.get("q", "")).strip()
    if not q:
        return JSONResponse(
            content={"type": "error", "message": "missing q"}, status_code=400
        )
    if len(q) > _MAX_QUESTION_CHARS:
        return JSONResponse(
            content={
                "type": "error",
                "error": "question_too_long",
                "message": f"q must be at most {_MAX_QUESTION_CHARS} characters.",
                "detail": f"q must be at most {_MAX_QUESTION_CHARS} characters.",
            },
            status_code=400,
        )
    trade_date = payload.get("trade_date")
    conversation_id = payload.get("conversation_id")
    session_token = str(payload.get("session_token") or "").strip() or None
    if trade_date is not None and str(trade_date).strip() != "":
        if _normalize_iso_trade_date(trade_date) is None:
            return _invalid_trade_date_response()
    if payload.get("api_key"):
        return JSONResponse(
            content={
                "type": "error",
                "message": "send api key via X-LLM-API-Key header",
            },
            status_code=400,
        )
    provider = request.headers.get("X-LLM-Provider") or payload.get("provider")
    model = request.headers.get("X-LLM-Model") or payload.get("model")
    api_key = request.headers.get("X-LLM-API-Key")
    live_confirmed = bool(payload.get("live_confirmed"))

    if not live_confirmed:
        return JSONResponse(
            content={
                "type": "locked",
                "message": "正式分析已锁定 — 请勾选 Live 模式确认",
            },
            status_code=200,
        )

    async def gen():
        queue: asyncio.Queue[dict | None] = asyncio.Queue()
        cancel_event = threading.Event()

        def work():
            try:
                for ev in run_roundtable(
                    q,
                    trade_date=trade_date,
                    conversation_id=conversation_id,
                    provider=provider,
                    model=model,
                    api_key=api_key,
                    session_token=session_token,
                ):
                    if cancel_event.is_set():
                        # 客户端已断开 — 不再消耗生成器, 停止后续 LLM 调用
                        break
                    queue.put_nowait(ev)
            except Exception as e:
                logger.error("roundtable failed: %s", e)
                queue.put_nowait({"type": "error", "message": safe_error_message(e)})
            finally:
                queue.put_nowait(None)

        t = threading.Thread(target=work, daemon=True)
        t.start()
        while True:
            # 每 ~1s 轮询一次客户端断连; 断开则置取消标记, 让 work() 停掉
            # 生成器 (不再产生新的 LLM 调用), 避免关页面后持续烧 token
            if await request.is_disconnected():
                cancel_event.set()
                break
            try:
                ev = await asyncio.wait_for(queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            if ev is None:
                break
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/v1/roundtable/preview")
async def api_roundtable_preview(
    q: str = Query(..., description="问题"), trade_date: str | None = Query(None)
):
    """Cost-safe preview: classify intent + show data scope, no LLM call."""
    if len(q.strip()) > _MAX_QUESTION_CHARS:
        return JSONResponse(
            content={
                "type": "error",
                "error": "question_too_long",
                "message": f"q must be at most {_MAX_QUESTION_CHARS} characters.",
                "detail": f"q must be at most {_MAX_QUESTION_CHARS} characters.",
            },
            status_code=400,
        )
    if trade_date is not None and str(trade_date).strip() != "":
        if _normalize_iso_trade_date(trade_date) is None:
            return _invalid_trade_date_response()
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


@app.get("/api/v1/portfolio/account")
async def api_get_account():
    """Return the current paper account snapshot + summary."""
    return JSONResponse(content=_summarize_account(_account_store()))


@app.get("/api/v1/portfolio/positions")
async def api_get_positions():
    """List current positions, sorted by market value descending."""
    acc = _account_store().account
    positions = sorted(
        (
            p.to_dict()
            | {"market_value": p.market_value, "unrealized_pnl": p.unrealized_pnl}
            for p in acc.positions.values()
        ),
        key=lambda p: p.get("market_value", 0),
        reverse=True,
    )
    return JSONResponse(content={"items": positions, "count": len(positions)})


@app.get("/api/v1/portfolio/orders")
async def api_get_orders(limit: int = Query(50, ge=1, le=500)):
    """Return the most recent N orders, newest first."""
    orders = list(reversed(_account_store().account.orders[-limit:]))
    return JSONResponse(
        content={"items": [o.to_dict() for o in orders], "count": len(orders)}
    )


@app.post("/api/v1/portfolio/orders")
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
            content={
                "type": "execution_locked",
                "reason": "approved-decision flow not yet implemented; "
                "set ATA_ALLOW_RAW_ORDERS=true to enable raw orders",
            },
            status_code=423,
        )
    code = str(payload.get("code", "")).strip()
    side = str(payload.get("side", "")).strip().lower()
    if not code or side not in {"buy", "sell"}:
        return JSONResponse(
            content={
                "type": "error",
                "detail": "code and side (buy|sell) are required",
            },
            status_code=400,
        )
    # Phase 0.3 — decision_id 必填，关联到 ApprovedDecision（Phase 3.4 完整接入）
    decision_id = payload.get("decision_id")
    if not decision_id or not isinstance(decision_id, str):
        return JSONResponse(
            content={
                "type": "missing_decision_id",
                "reason": "decision_id is required to associate this order with a system decision",
            },
            status_code=400,
        )
    if not (payload.get("shares") or payload.get("notional")):
        return JSONResponse(
            content={
                "type": "error",
                "detail": "either shares or notional is required",
            },
            status_code=400,
        )
    trade_date = str(payload.get("trade_date") or "").strip()
    if not trade_date:
        return JSONResponse(
            content={
                "type": "missing_snapshot",
                "reason": "trade_date is required so the server can build the "
                "snapshot from LocalMarketCache",
            },
            status_code=400,
        )
    trade_date = _normalize_iso_trade_date(trade_date)
    if trade_date is None:
        return _invalid_trade_date_response()
    from ..account.paper_broker import build_intent

    try:
        intent = build_intent(
            code=code,
            side=side,
            shares=payload.get("shares"),
            notional=payload.get("notional"),
            trade_date=trade_date,
            price_field=payload.get("price_field", "open"),
            security_type=payload.get("security_type"),
        )
    except (ValidationError, ValueError, TypeError) as exc:
        logger.warning("raw order intent validation failed: %s", exc)
        return JSONResponse(
            content={
                "type": "error",
                "error": "invalid_order_intent",
                "detail": "invalid order intent",
            },
            status_code=400,
        )
    # Phase 0.3 — snapshot 由 server 从 LocalMarketCache 构建, 不再接受 client 注入.
    # client 提供的 volume/amount/is_limit_up 一律忽略, 防止伪造绕过 matcher 检查.
    from ..data_agent.local_cache import get_cached_daily

    rows = get_cached_daily(
        code,
        start_date=trade_date,
        end_date=trade_date,
        allow_online_repair=False,
    )
    if not rows:
        return JSONResponse(
            content={
                "type": "missing_snapshot",
                "reason": f"no cached daily data for {code} on {trade_date}; "
                "run data collection first",
            },
            status_code=400,
        )
    snapshot = rows[-1]
    order = _account_store().submit_order(intent, snapshot, decision_id=decision_id)
    return JSONResponse(
        content={
            "order": order.to_dict(),
            "account": _summarize_account(_account_store()),
        }
    )


@app.get("/api/v1/portfolio/pnl")
async def api_get_pnl():
    """Per-position and aggregate PnL."""
    acc = _account_store().account
    by_position = []
    for p in acc.positions.values():
        by_position.append(
            {
                "code": p.code,
                "name": p.name,
                "shares": p.shares,
                "avg_cost": p.avg_cost,
                "last_price": p.last_price,
                "market_value": p.market_value,
                "realized_pnl": p.realized_pnl,
                "unrealized_pnl": p.unrealized_pnl,
            }
        )
    by_position.sort(key=lambda p: p["market_value"], reverse=True)
    return JSONResponse(
        content={
            "summary": _summarize_account(_account_store()),
            "positions": by_position,
        }
    )


@app.get("/api/v1/risk/current")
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
        items.append(
            {
                "code": p.code,
                "name": p.name,
                "shares": p.shares,
                "last_price": p.last_price,
                "market_value": p.market_value,
                "unrealized_pnl": p.unrealized_pnl,
            }
        )
    # Cash ratio as a single number
    total = acc.total_market_value()
    cash_ratio = acc.cash / total if total > 0 else 1.0
    return JSONResponse(
        content={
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
        }
    )


@app.get("/api/v1/risk/snapshot")
async def api_risk_snapshot():
    """Compact risk-meter snapshot for the v5 UI's sidebar dashboard.

    Returns the five top-level risk indicators the front-end renders as
    a compact meter + sub-rows. Each row carries a ``status`` of
    ``ok | warn | err | none`` and a numeric ``value`` + human-friendly
    ``label``. ``score`` is a 0-100 composite used for the meter
    (lower = safer; intentionally derived, not stored).

    The hard-risk limits in ``HardRiskController`` are the only source
    of truth for the upper bounds; this endpoint never invents limits.
    """
    from ..risk.hard_risk import HardRiskController

    acc = _account_store().account
    ctrl = HardRiskController()
    total = acc.total_market_value()

    # Single-position cap usage: 0% = unused, 100% = at the cap.
    max_position_pct = 0.0
    if total > 0:
        for p in acc.positions.values():
            mv = p.market_value or 0
            ratio = mv / total
            if ratio > max_position_pct:
                max_position_pct = ratio
    cap_usage = max_position_pct / ctrl.max_single_pct if ctrl.max_single_pct else 0.0

    # Industry concentration: rough proxy from sector metadata if any
    # position carries it; otherwise fall back to position count share.
    # Hard-risk upper bound is ``max_sector_pct`` (default 30%).
    industry_share = 0.0
    if acc.positions:
        # Without sector metadata, treat as single-sector concentration
        # equal to the largest position ratio. This matches the comment
        # in ``api_get_risk_current``: sector tracking is a follow-up.
        industry_share = max_position_pct
    industry_status = "ok" if industry_share <= ctrl.max_sector_pct else "err"

    # Valuation percentile: pulled from the most recent scan cache if
    # available, otherwise reported as "no data" so the UI can show a
    # neutral bar without inventing a number.
    valuation_pct: float | None = None
    valuation_status = "none"
    try:
        from ..data_agent.local_cache import LocalCache

        cache = LocalCache()
        scan = cache.load("sector_scan") or {}
        valuation_pct = float(scan.get("valuation_percentile") or 0) or None
        if valuation_pct is not None:
            if valuation_pct >= 85:
                valuation_status = "err"
            elif valuation_pct >= 70:
                valuation_status = "warn"
            else:
                valuation_status = "ok"
    except Exception:  # noqa: BLE001
        # Cache not present or sector_scan missing — that's fine, the
        # UI will render "no data" instead of failing the whole snapshot.
        valuation_pct = None
        valuation_status = "none"

    # Stop-loss line: 5% is the hard default in the agent contract.
    stop_loss_pct = 0.05
    stop_loss_status = "ok"

    # Daily drawdown: derive from realized + unrealized PnL if available.
    # Without a PnL ledger this stays at 0.0; the front-end still renders
    # the row.
    daily_dd_pct = 0.0
    try:
        from .idempotency import _today_pnl_total  # type: ignore

        pnl_total = float(_today_pnl_total() or 0.0)
        if total > 0 and pnl_total < 0:
            daily_dd_pct = abs(pnl_total) / total
    except Exception:  # noqa: BLE001
        daily_dd_pct = 0.0
    daily_dd_status = (
        "err" if daily_dd_pct > 0.05 else "warn" if daily_dd_pct > 0.02 else "ok"
    )

    # Composite score 0-100. We weight the four "live" indicators
    # equally and leave "no data" indicators neutral at 50. Lower is
    # safer; the v5 UI colors it green → amber → red across the bar.
    indicator_scores = [
        1.0 - min(cap_usage, 1.0),  # lower usage is better
        1.0 - min(industry_share / max(ctrl.max_sector_pct, 0.01), 1.0),
        1.0 - (valuation_pct / 100.0) if valuation_pct is not None else 0.5,
        1.0 - daily_dd_pct / 0.05,  # 5% = 0 score
    ]
    composite_0_1 = sum(indicator_scores) / len(indicator_scores)
    score = int(round((1.0 - max(0.0, min(1.0, composite_0_1))) * 100))

    return JSONResponse(
        content={
            "score": score,
            "level": "ok" if score < 40 else "warn" if score < 70 else "err",
            "indicators": [
                {
                    "id": "single_position",
                    "label": "单票仓位上限",
                    "value": round(cap_usage * 100, 1),
                    "unit": "%",
                    "limit": round(ctrl.max_single_pct * 100, 1),
                    "status": (
                        "ok"
                        if cap_usage < 0.8
                        else "warn"
                        if cap_usage < 1.0
                        else "err"
                    ),
                },
                {
                    "id": "industry_concentration",
                    "label": "行业集中度",
                    "value": round(industry_share * 100, 1),
                    "unit": "%",
                    "limit": round(ctrl.max_sector_pct * 100, 1),
                    "status": industry_status,
                },
                {
                    "id": "valuation",
                    "label": "估值分位",
                    "value": round(valuation_pct, 1)
                    if valuation_pct is not None
                    else None,
                    "unit": "%",
                    "limit": 85.0,
                    "status": valuation_status,
                },
                {
                    "id": "stop_loss",
                    "label": "止损线",
                    "value": round(stop_loss_pct * 100, 1),
                    "unit": "%",
                    "limit": 5.0,
                    "status": stop_loss_status,
                },
                {
                    "id": "daily_drawdown",
                    "label": "单日最大回撤",
                    "value": round(daily_dd_pct * 100, 2),
                    "unit": "%",
                    "limit": 5.0,
                    "status": daily_dd_status,
                },
            ],
            "thresholds": {
                "warn": 40,
                "err": 70,
            },
        }
    )


# ═══════════════════════════════════════════════════════════════
#  Data source health + cache refresh + memory (P1 API)
# ═══════════════════════════════════════════════════════════════


@app.get("/api/v1/data/health")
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
    from ..data_agent.data_health import _run_data_source_health_async
    from ..data_agent.trading_calendar import session_state, resolve_market_trade_date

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
    return JSONResponse(
        content=jsonable_encoder(
            payload, custom_encoder={datetime: lambda v: v.isoformat()}
        )
    )


@app.post("/api/v1/data/cache/refresh")
async def api_cache_refresh(payload: dict[str, Any] | None = None):
    """Refresh the local data cache. Body fields: trade_date, cache_days, force_news.

    Non-trading-day aware: if the requested date is a weekend or A-share
    public holiday, return ``type=non_trading_day`` with previous / next
    session dates instead of silently running a refresh that will fetch
    nothing from upstream vendors. The UI uses that response to show
    "today is not a trading day" rather than a misleading "ok".
    """
    payload = payload or {}
    if not bool(payload.get("live_confirmed")):
        return JSONResponse(
            content={
                "type": "locked",
                "detail": "cache refresh requires live_confirmed=true",
            },
            status_code=200,
        )
    from ..data_agent.trading_calendar import session_state

    requested_date = payload.get("trade_date")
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
        cache_days = int(payload.get("cache_days", 60))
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
        from ..data_agent.data_coordinator import DataCoordinator

        report = DataCoordinator().refresh(
            trade_date=trade_date,
            force_news=bool(payload.get("force_news", False)),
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


# ═══════════════════════════════════════════════════════════════
#  Real-time scan progress (SSE) — Layer 2-F
# ═══════════════════════════════════════════════════════════════


@app.get("/api/v1/scan/stream")
async def api_scan_stream(
    trade_date: str | None = Query(None),
    top_n: int | None = Query(None, ge=1, le=200),
    live_news: bool = Query(False),
):
    """Server-Sent Events stream of a live scan run.

    Events (newline-delimited ``data: {json}\\n\\n``):
      * ``start`` — emitted once at the top
      * ``phase_start``/``phase_end`` — coarse scan / shared phases
      * ``ticker_start``/``ticker_end`` — per-candidate row
      * ``error`` — phase-level failure
      * ``end`` — final summary (always emitted, even on error)

    The endpoint honors the same envelope-skip rules as other SSE streams
    (the ``text/event-stream`` content type short-circuits the wrapper).
    Local-cache-only by default; pass ``live_news=true`` to fall back to
    online news when the cache is empty.
    """
    from ..data_agent.scanner import MarketScanner
    from ..data_agent.trading_calendar import session_state

    session = session_state(trade_date)

    async def _event_gen():
        import time as _time

        scan_started = _time.perf_counter()
        # Non-trading-day: 仍发 start + 明确 error, 让 UI 识别“当日无数据”
        if not session["is_session"]:
            err_msg = (
                session["date"]
                + " 不是 A 股交易日 ("
                + session["reason"]
                + ")；上游供应商当日无新数据。"
                "上一交易日 "
                + session["previous_session"]
                + "，下一交易日 "
                + session["next_session"]
                + "。"
            )
            yield f"data: {json.dumps({'event': 'start', 'trade_date': session['date'], 'phase': 'precheck', 'non_trading_day': True, 'data_available': False, 'started_at': scan_started}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'event': 'error', 'phase': 'precheck', 'code': 'non_trading_day', 'message': err_msg, 'session': session}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'event': 'end', 'phase': 'precheck', 'trade_date': session['date'], 'results': 0, 'collected': 0, 'route_attempts': 0, 'top_sectors_count': 0, 'etf_pool_size': 0, 'non_trading_day': True, 'data_available': False}, ensure_ascii=False)}\n\n"
            yield 'data: {"event": "stream_close", "ok": true}\n\n'
            return
        scanner = MarketScanner(
            top_sectors=5,
            top_n=top_n or 10,
            cache_only=True,
            auto_refresh_cache=False,
            live_news_fallback=bool(live_news),
        )
        try:
            # 非阻塞预热: 只后台刷新安全动作 (news_batch 等), 排除会写
            # daily parquet 的 scan_cache/daily_ticker, 避免与只读扫描竞态;
            # 不改变本流的事件结构。
            try:
                from ..data_agent.data_coordinator import (
                    DataCoordinator,
                    market_hotspot_needs,
                )

                DataCoordinator().resolve(
                    market_hotspot_needs(),
                    trade_date,
                    refresh_exclude={"scan_cache", "daily_ticker"},
                )
            except Exception as exc:  # pragma: no cover - 预热为增强
                logger.debug("scan_stream news warm-up skipped: %s", exc)
            for ev in scanner.scan_streaming(
                trade_date=trade_date,
                top_n=top_n,
                live_news=bool(live_news),
            ):
                payload = {
                    "ts": _time.time(),
                    "elapsed_ms": round(
                        (_time.perf_counter() - scan_started) * 1000, 2
                    ),
                    **ev,
                }
                yield f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
            # Sentinel event so the client knows the connection is healthy
            # even when the generator above returns silently.
            yield 'data: {"event": "stream_close", "ok": true}\n\n'
        except Exception as exc:  # noqa: BLE001
            logger.error("scan_stream failed: %s", exc)
            err = {
                "event": "error",
                "phase": "stream",
                "message": f"scan stream failed: {safe_error_message(exc)}",
            }
            yield f"data: {json.dumps(err, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# ═══════════════════════════════════════════════════════════════
#  对照模拟器 (counterfactual simulator) — 「当时跟着钱盾会怎样」
#  替代旧的 paper account 概念: 用 memory JSONL 历史 signal + 实际持仓
#  跑回放, 算"跟着钱盾 vs 不跟"的 P&L 差异
# ═══════════════════════════════════════════════════════════════


@app.post("/api/v1/simulator/counterfactual")
async def api_simulator_counterfactual(request: Request):
    """运行对照模拟.

    Body:
        {
            "holdings": [{"code": "000001.SZ", "shares": 1000, "cost_basis": 10.5}, ...],
            "start_date": "2026-07-01",
            "end_date": "2026-07-31",
            "unit_shares": 100   (optional, default 100)
        }
    """
    from ..simulator.counterfactual import run_counterfactual

    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "error": "invalid_json",
                "message": "Body must be valid JSON.",
                # Envelope_middleware surfaces ``detail`` as the user-facing
                # message in the {ok:false, error:{message, ...}} wrapper.
                # Without it the error renders as the literal "error" string.
                "detail": "Body must be valid JSON.",
            },
        )
    if not isinstance(body, dict):
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "error": "invalid_body",
                "message": "Body must be a JSON object.",
                "detail": "Body must be a JSON object.",
            },
        )

    holdings = body.get("holdings") or []
    start_date = str(body.get("start_date") or "").strip()
    end_date = str(body.get("end_date") or "").strip()
    try:
        unit_shares = int(body.get("unit_shares") or 100)
    except (TypeError, ValueError):
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "error": "invalid_unit_shares",
                "message": "unit_shares must be a positive integer.",
                "detail": "unit_shares must be a positive integer.",
            },
        )
    if unit_shares <= 0:
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "error": "invalid_unit_shares",
                "message": "unit_shares must be a positive integer.",
                "detail": "unit_shares must be a positive integer.",
            },
        )

    if not holdings or not start_date or not end_date:
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "error": "missing_params",
                "message": "holdings / start_date / end_date 必填",
                "detail": "holdings / start_date / end_date 必填",
            },
        )
    if start_date > end_date:
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "error": "invalid_date_range",
                "message": "start_date 必须 <= end_date",
                "detail": "start_date 必须 <= end_date",
            },
        )

    try:
        result = run_counterfactual(
            holdings, start_date, end_date, unit_shares=unit_shares
        )
    except Exception as exc:
        safe_message = safe_error_message(exc)
        logger.error("counterfactual failed: %s", safe_message)
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "error": "simulator_failed",
                "message": safe_message,
                "detail": safe_message,
            },
        )

    return JSONResponse(content=result)


# ═══════════════════════════════════════════════════════════════
#  Legacy /api/* → /api/v1/* 301 redirects (kept 6 months)
# ═══════════════════════════════════════════════════════════════
_LEGACY_REDIRECTS: dict[tuple[str, str], str] = {
    ("/api/status", "GET"): "/api/v1/system/status",
    ("/api/conversations", "GET"): "/api/v1/roundtable/conversations",
    (
        "/api/conversations/{conversation_id}",
        "GET",
    ): "/api/v1/roundtable/conversations/{conversation_id}",
    (
        "/api/conversations/{conversation_id}",
        "DELETE",
    ): "/api/v1/roundtable/conversations/{conversation_id}",
    ("/api/rt/preview", "GET"): "/api/v1/roundtable/preview",
    ("/api/rt/audit", "POST"): "/api/v1/roundtable/audit",
    ("/api/rt", "POST"): "/api/v1/roundtable/run",
    ("/api/account", "GET"): "/api/v1/portfolio/account",
    ("/api/positions", "GET"): "/api/v1/portfolio/positions",
    ("/api/orders", "GET"): "/api/v1/portfolio/orders",
    ("/api/orders", "POST"): "/api/v1/portfolio/orders",
    ("/api/pnl", "GET"): "/api/v1/portfolio/pnl",
    ("/api/risk/current", "GET"): "/api/v1/risk/current",
    ("/api/data/health", "GET"): "/api/v1/data/health",
    ("/api/cache/refresh", "POST"): "/api/v1/data/cache/refresh",
    ("/api/memory/decisions", "GET"): "/api/v1/memory/decisions",
    ("/api/memory/conversations", "GET"): "/api/v1/memory/conversations",
}


def _build_legacy_redirect(path: str, target: str):
    async def handler(request: Request):
        # Preserve path params and query string
        new_path = target
        for key, value in request.path_params.items():
            new_path = new_path.replace(f"{{{key}}}", str(value))
        qs = str(request.url.query) if request.url.query else ""
        location = f"{new_path}{('?' + qs) if qs else ''}"
        return RedirectResponse(url=location, status_code=301)

    return handler


for (old_path, method), new_path in _LEGACY_REDIRECTS.items():
    app.add_api_route(
        old_path,
        _build_legacy_redirect(old_path, new_path),
        methods=[method],
        include_in_schema=False,
    )


# ═══════════════════════════════════════════════════════════════
#  Health / readiness / metrics (K8s probes + Prometheus scrape)
# ═══════════════════════════════════════════════════════════════

# Bounded probe budgets. Each check must return within this many seconds
# or the orchestrator will time out. The check helpers are expected to
# fail fast on local IO errors; 1s is a comfortable ceiling.
_READY_CHECK_TIMEOUT_S = 1.0


def _safe_check(probe: str, fn):
    """Run a readiness probe with a hard timeout and exception guard.

    Returns ``(ok, detail)`` where ``detail`` is a short human-readable
    reason on failure. Never raises — the endpoint must answer 503, not
    crash, so K8s can rotate the pod cleanly.
    """
    try:
        ok, detail = fn()
        return {"ok": bool(ok), "detail": detail}
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning(
            "readiness check %s raised: %s",
            probe,
            exc,
        )
        # Include a redacted, truncated error so the operator can tell
        # *why* the probe died from the 503 body without having to
        # scrape pod logs.
        msg = safe_error_message(exc)
        return {
            "ok": False,
            "detail": f"{probe} check raised {exc.__class__.__name__}: {msg}",
        }


def _check_memory() -> tuple[bool, str | None]:
    """Verify the memory store directory is writable.

    Memory is configured as ``~/.advanced_trading_agent/memory.jsonl``
    via :data:`config.memory_path`; we test the parent directory since
    JSONL is append-only and the file may not exist yet.
    """
    from ..config import config

    memory_path = Path(
        str(os.environ.get("ATA_MEMORY_PATH") or config.get("memory_path") or "")
    ).expanduser()
    if not memory_path.parent or str(memory_path.parent) == ".":
        return False, "memory_path is unset or invalid"
    memory_path.parent.mkdir(parents=True, exist_ok=True)
    probe = memory_path.parent / f".__ata_readiness_{os.getpid()}"
    try:
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
    except OSError as exc:
        return False, f"memory dir not writable: {exc}"
    finally:
        try:
            probe.unlink()
        except OSError:
            pass
    return True, None


def _check_cache() -> tuple[bool, str | None]:
    """Verify the data cache directory is writable."""
    from ..config import config

    cache_dir = Path(
        str(os.environ.get("ATA_DATA_CACHE_DIR") or config.get("data_cache_dir") or "")
    ).expanduser()
    if not str(cache_dir):
        return False, "data_cache_dir is unset"
    cache_dir.mkdir(parents=True, exist_ok=True)
    probe = cache_dir / f".__ata_readiness_{os.getpid()}.tmp"
    try:
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
    except OSError as exc:
        return False, f"cache dir not writable: {exc}"
    finally:
        try:
            probe.unlink()
        except OSError:
            pass
    return True, None


def _check_llm() -> tuple[bool, str | None]:
    """Verify the LLM provider is configured.

    We intentionally do NOT call the upstream LLM here — readiness
    probes are hit every few seconds, and a paid API call on every
    probe would be both expensive and a DOS vector. If the operator
    needs end-to-end LLM health, wire that into a separate ``/api/llm/ping``
    endpoint instead.
    """
    from ..config import config

    provider = str(config.get("llm_provider") or "").strip()
    if not provider:
        return False, "llm_provider is unset (set ATA_LLM_PROVIDER)"
    model = str(config.get("llm_model") or "").strip()
    if not model:
        return False, "llm_model is unset (set ATA_LLM_MODEL)"
    return True, None


@app.get("/healthz", include_in_schema=False)
async def healthz():
    """K8s liveness probe — the process is up.

    Returns 200 unconditionally (per K8s contract: liveness failure
    kills the pod, so we only fail it on uncaught crashes). No rate
    limit, no external IO. The path is non-``/api/`` so the security
    middleware bypasses CSRF/rate-limit naturally.
    """
    return {"ok": True}


@app.get("/readyz", include_in_schema=False)
async def readyz():
    """K8s readiness probe — the process can serve real traffic.

    Runs three bounded local probes (memory dir, cache dir, LLM
    config). Returns 200 only when all three pass; otherwise 503 with
    a per-check breakdown so the operator can see which dependency
    is degraded. Like :func:`healthz` this path is non-``/api/`` and
    bypasses the security middleware.
    """
    checks = {
        "memory": _safe_check("memory", _check_memory),
        "cache": _safe_check("cache", _check_cache),
        "llm": _safe_check("llm", _check_llm),
    }
    ok = all(c["ok"] for c in checks.values())
    return JSONResponse(
        {"ok": ok, "checks": checks},
        status_code=200 if ok else 503,
    )


@app.get("/api/v1/system/metrics", include_in_schema=False)
async def metrics():
    """Prometheus scrape target — in-process counters + histogram.

    Emits text exposition format (``text/plain; version=0.0.4``)
    directly. This local-first console no longer has a Web token gate.
    """
    return Response(
        METRICS.render_prometheus(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@app.get("/", response_class=HTMLResponse)
async def page():
    return HTMLResponse(TEMPLATES.get_template("base.html").render())


# 2 feature URLs → same HTML (前端按 path 切 tab)。account/risk/data 视图已下线,
# 但路由保留以兼容旧链接 (前端按 path 找不到 tab 时落到默认视图)。
for _tab_path in (
    "/console/roundtable",
    "/console/etf",
    "/console/account",
    "/console/risk",
    "/console/data",
    "/console/review",
):

    @app.get(_tab_path, response_class=HTMLResponse, include_in_schema=False)
    async def _tab_page() -> HTMLResponse:  # noqa: ARG001
        return HTMLResponse(TEMPLATES.get_template("base.html").render())


# ═══════════════════════════════════════════════════════════════
#  Entry point
# ═══════════════════════════════════════════════════════════════


def serve(host="127.0.0.1", port=8766, open_browser=False):
    import uvicorn
    import webbrowser

    from ..core._common import setup_logging

    setup_logging()  # 生产文件日志: results_dir/runtime.log (幂等)
    url = f"http://{host}:{port}"
    print(f"钱盾·圆桌 running at {url}")
    # 非 loopback 绑定且未显式配置 Host 白名单 → 拒绝远程 Host 伪造的唯一防线
    # 只剩 TrustedHost 的默认 loopback 白名单, 直接暴露公网即可被直连绕过。
    is_loopback = host in {"127.0.0.1", "localhost", "::1"}
    if not is_loopback and _ALLOWED_HOSTS == (
        "127.0.0.1",
        "::1",
        "localhost",
        "testclient",
        "testserver",
    ):
        print(
            "WARNING: 绑定到非 loopback 地址且未设置 ATA_ALLOWED_HOSTS。"
            "本应用无内置鉴权; 生产必须由反向代理做 TLS + 访问控制, "
            "并设置 ATA_ALLOWED_HOSTS / ATA_TRUSTED_PROXIES 限制可访问来源。"
        )
    if open_browser:
        webbrowser.open(url)
    # log_config=None: 让 setup_logging 的 root handler 生效, 避免 uvicorn
    # 默认 dictConfig 覆盖应用层日志配置
    uvicorn.run(app, host=host, port=port, log_level="warning", log_config=None)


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
