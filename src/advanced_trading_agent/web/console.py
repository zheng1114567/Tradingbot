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
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Any, Generator

import pandas as pd
from pydantic import BaseModel

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from urllib.parse import urlparse

from fastapi import FastAPI, Query, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..core._common import (
    request_id_var as _request_id_var,
)  # structured logging contextvar
from ..llm.client import (
    MissingAPIKeyError,
    clear_thread_api_key,
    clear_thread_llm_overrides,
    require_llm_api_key,
    set_thread_api_key,
    set_thread_llm_overrides,
)
# 审计 P1-1 (2026-08-10): 先路由再数据准备 — 复用引擎的拒答保护 (量化关键词)
from ..roundtable.roundtable_engine import _is_out_of_scope_protected  # noqa: E402
from .metrics import METRICS
from .routers.data import router as data_router
from .routers.memory import router as memory_router
from .routers.scan import router as scan_router
from .routers.system import router as system_router
from .routers.reflection import router as reflection_router
from .security import (
    RateLimiter,
    client_ip_from_headers,
    safe_error_message,
)

# Shared helpers for roundtable endpoints (migrated to dependencies.py)
from .dependencies import (
    _normalize_iso_trade_date,
    _invalid_trade_date_response,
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


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Startup hook: warm the local cache and schedule the after-hours refresh
    (ADR-0028). Work runs on a daemon thread — never blocks startup.

    Disabled in test environments via ``ATA_BACKGROUND_REFRESH=0`` (see
    ``tests/conftest.py``); on by default for real deployments.
    """
    if os.environ.get("ATA_BACKGROUND_REFRESH", "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }:
        from .background_refresh import start_background_refresh

        start_background_refresh()
    yield


app = FastAPI(
    title="钱盾·圆桌",
    version="0.3.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan,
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
# 2026-08-07: 拆分 data/memory/scan/system 到独立 router
app.include_router(memory_router)
app.include_router(data_router)
app.include_router(scan_router)
app.include_router(system_router)
app.include_router(reflection_router)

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
#  GZip 中间件 (P1 优化: 把 app.css 从 261KB 压到 ~30KB)
#
#  Starlette 的 GZipMiddleware 只在响应 Content-Length ≥ minimum_size 时压缩,
#  SSE / StreamingResponse 因 Content-Length 未知不会被压缩 —
#  这正好符合我们的期望: 静态资源压, 流式不压 (压 SSE 会引入缓冲延迟)。
#
#  通过环境变量 ATA_ENABLE_GZIP=1 显式启用; 默认关闭, 避免压缩中间件
#  跑在 API envelope 之前导致 JSON 响应不再包 {ok,data,meta}。
#  ATA_GZIP_MIN_SIZE 调整阈值 (默认 1024 字节)。
# ──────────────────────────────────────────────────────────────────
_GZIP_MIN_SIZE = int(os.environ.get("ATA_GZIP_MIN_SIZE", "1024"))
if os.environ.get("ATA_ENABLE_GZIP", "0").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}:
    app.add_middleware(GZipMiddleware, minimum_size=_GZIP_MIN_SIZE)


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
    # Propagate to structured logging context so every logger.info() in
    # the request path carries the same request_id.
    _request_id_token = _request_id_var.set(rid)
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
    finally:
        _request_id_var.reset(_request_id_token)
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
    data_provider: str | None = None,
    data_model: str | None = None,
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
            set_thread_llm_overrides(
                provider=provider,
                model=model,
                data_provider=data_provider,
                data_model=data_model,
            )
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
    "板块轮动",  # 2026-08-13: 显式补上, 否则"分析一下 2026-08-05 的板块轮动"
    #               落入 open → LLM 重分类失败 → 误拒答 (q9 e2e 复现)
    "轮动",
    "板块强弱",
    "板块行情",
    "哪些板块",
    "哪些行业",
    "板块机会",
    "值得关注",
    "值得放进",
    "观察池",
    "今日板块",
    "今天板块",
    "板块涨幅",
)
_TICKER_RE = re.compile(r"\b(\d{6}\.(SH|SZ|BJ))\b", re.IGNORECASE)
_BARE_CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")
_DATE_ISO_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_DATE_COMPACT_RE = re.compile(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?!\d)")

# _normalize_iso_trade_date and _invalid_trade_date_response are now
# imported from .dependencies (shared with portfolio/data routers)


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
    ticker = _extract_ticker(q)
    sector = _infer_sector(q)

    if _is_market_hotspot_query(q) and not _is_etf_ticker(ticker):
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


def _is_generic_sector_target(target: str) -> bool:
    """判断 LLM 提取的板块 target 是否泛化词 (如"板块ETF"/"观察池"), 而非真实板块。

    2026-08-09: LLM 重分类常把"帮我找板块ETF"误判为 sector=板块ETF, 导致
    roundtable 无候选可分析。真实板块 (命中 _SECTORS 或含具体行业词) 放行;
    泛化短语转市场热点扫描。
    """
    t = (target or "").strip().lower()
    if not t:
        return True
    if t in {s.lower() for s in _SECTORS}:
        return False
    # 纯泛化词: 无具体行业语义
    if t in {
        "板块etf",
        "etf板块",
        "板块",
        "观察池",
        "热点",
        "热点板块",
        "今天",
        "值得关注",
        "推荐",
        "候选",
        "观察",
        "所有板块",
        "全部板块",
        "板块观察",
    }:
        return True
    # "XXETF"/"XX板块" 但 XX 不是具体行业 (如 板块ETF / 热门ETF)
    import re as _re

    if _re.match(r"^(板块|热门|所有|全部|一些|几个|什么|哪些)?(etf|板块|概念)$", t):
        return True
    return False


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
        "- 提到具体板块/行业/赛道（如'新能源车'、'白酒'、'AI算力'、'证券'）→ type=sector, target=板块名\n"
        "- 问大盘/市场整体/热点扫描 → type=market_hotspot, target=null\n"
        "- **找 ETF / 观察池 / 哪些板块值得关注 / 今天有什么机会 等泛化问法 (未点名具体板块) "
        "→ type=market_hotspot, target=null — 不要把'板块ETF'或'ETF'当成板块名\n"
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
        # 2026-08-09: LLM 常把泛化问法误判为板块 (如"帮我找板块ETF" → target="板块ETF"),
        # 导致 roundtable 显示"板块「板块ETF」暂无可用 ETF 候选"。泛化词转市场热点。
        if _is_generic_sector_target(target):
            return _make_intent(
                "market_hotspot",
                reason=f"泛化问法转市场热点: {target}{suffix}",
            )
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

    try:
        allow_live_news = date.fromisoformat(trade_date) >= date.today()
    except ValueError:
        allow_live_news = False

    scanner = MarketScanner(
        top_sectors=5,
        top_n=10,
        cache_only=True,
        auto_refresh_cache=False,
        live_news_fallback=allow_live_news,
    )
    bundle = scanner.scan_and_collect(trade_date, live_news=allow_live_news)
    # ScanBundle 无 ``scan_context`` 字段 (曾误读恒空 dict); shared_raw
    # 即扫描共享上下文 (market / sector_context / risk / breadth)。
    context = dict(getattr(bundle, "shared_raw", {}) or {})
    # 附带扫描器上下文 (hot_sectors 等), 供同一请求内 _collect_market_hotspot_data
    # 与 SectorETFSelector.select 复用, 消除重复全量扫描 (批次 1)。
    scan_ctx = getattr(scanner, "_last_scan_context", {}) or {}
    context["scan_context"] = dict(scan_ctx) if isinstance(scan_ctx, dict) else {}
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


def _extract_tickers(question: str) -> list[str]:
    """Return ALL ETF/stock codes mentioned in the question (question order).

    审计 P0-1 (2026-08-10): 单只 `_extract_ticker` 只取第一个代码 — q5 事故里
    用户问 512480.SH + 513310.SH, 第二个代码丢失后仍出现在问题原文里, LLM 混用。
    """
    seen: list[str] = []
    for m in _TICKER_RE.finditer(question or ""):
        code = m.group(1).upper()
        if code not in seen:
            seen.append(code)
    for m in _BARE_CODE_RE.finditer(question or ""):
        try:
            code = _normalize_bare_etf_ticker(m.group(1))
        except Exception:  # noqa: BLE001 - 裸代码归一失败则跳过
            continue
        if code and code not in seen:
            seen.append(code)
    return seen


def _extract_ticker(question: str) -> str | None:
    m = _TICKER_RE.search(question or "")
    if m:
        return m.group(1).upper()
    bare = _BARE_CODE_RE.search(question or "")
    if bare:
        return _normalize_bare_etf_ticker(bare.group(1))
    return None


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


def _normalize_bare_etf_ticker(code: str | None) -> str | None:
    """Normalize bare 6-digit ETF code to exchange-qualified ticker when possible."""
    code = str(code or "").strip()
    if not code.isdigit() or len(code) != 6:
        return None
    if any(code.startswith(p) for p in _ETF_PREFIXES_SH):
        return f"{code}.SH"
    if any(code.startswith(p) for p in _ETF_PREFIXES_SZ):
        return f"{code}.SZ"
    return None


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
    *,
    data_provider: str | None = None,
    data_model: str | None = None,
    scan_bundle: Any = None,
    scan_context: dict[str, Any] | None = None,
) -> Generator[dict, None, None]:
    """跑 market_hotspot 圆桌并产出 SSE 事件 (verdict 落库 + 异常转 error).

    批次 1: *scan_bundle* / *scan_context* 透传给 ``_run_market_hotspot_roundtable``,
    复用请求内已完成的扫描结果, 避免重复全量扫描。
    """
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
            data_provider=data_provider,
            data_model=data_model,
            scan_bundle=scan_bundle,
            scan_context=scan_context,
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
    data_provider: str | None = None,
    data_model: str | None = None,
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
    try:
        td = _resolve_query_trade_date(q, trade_date)
    except Exception as exc:  # 2026-08-13: 未来日期 → FutureDateError → 友好报错
        err = str(exc)
        if "in the future" in err:
            yield {
                "type": "error",
                "message": f"trade_date 是未来日期，无法分析：{err}",
                "error": "future_trade_date",
            }
        else:
            yield {
                "type": "error",
                "message": f"交易日解析失败: {err}",
                "error": "trade_date_resolve_error",
            }
        return
    yield {
        "type": "thinking_progress",
        "stage": "intent",
        "message": "正在分析问题意图…",
    }
    intent = _classify_roundtable_intent(q, td)

    # F3: pre-flight API key check (before any data collection).
    restore = _apply_llm_overrides(
        provider=provider,
        model=model,
        api_key=api_key,
        data_provider=data_provider,
        data_model=data_model,
    )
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
            yield {
                "type": "thinking_progress",
                "stage": "llm_reclassify",
                "message": "LLM 语义分析中…",
            }
            try:
                from ..core._common import get_llm

                intent = _reclassify_open_with_llm(q, td, intent, get_llm())
            except Exception as exc:
                logger.warning("LLM open-intent reclassify failed: %s", exc)
        # 审计 P1-1 (2026-08-10): 先路由再数据准备 — LLM 重分类后仍 unknown
        # (intent=open) 且问题无量化关键词 → 直接 System 拒答, 不跑缓存/数据准备。
        # 与引擎内 supervisor 的 out_of_scope 短路规则保持一致 (拒答只用于真正无关话题)。
        if intent.get("intent") == "open" and not _is_out_of_scope_protected(q):
            from ..roundtable.roundtable_engine import OUT_OF_SCOPE_REPLY

            yield {"type": "speaking", "agent": "System_Agent"}
            yield {
                "type": "agent_speak",
                "agent": "System_Agent",
                "label": "System",
                "icon": "🛡️",
                "call_id": f"system-{uuid.uuid4().hex[:8]}",
                "ts": datetime.utcnow().isoformat() + "Z",
                "text": OUT_OF_SCOPE_REPLY,
                "phase": "discussion",
                "role": "system",
                "seat_id": "system",
                "status": "speaking",
            }
            yield {
                "type": "verdict",
                "text": OUT_OF_SCOPE_REPLY,
                "metadata": {
                    "mode": "out_of_scope",
                    "roundtable_engine": "langgraph",
                    "autogen_requested": False,
                },
            }
            return
        yield {
            "type": "thinking_progress",
            "stage": "data_route",
            "message": f"路由完成：{intent.get('label', intent.get('intent', '未知'))} · 准备数据…",
        }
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
                etf_code,
                q,
                td,
                provider=provider,
                model=model,
                api_key=api_key,
                data_provider=data_provider,
                data_model=data_model,
                # 审计 P0-1 (2026-08-10): 实体绑定 — 问题里全部代码传给评估器
                mentioned_codes=_extract_tickers(q),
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

        # ── 1a. Sector ETF intent → 圆桌分析 (2026-08-08 接入) ──
        # 板块问询: 选板块主 ETF → 注入圆桌 5 角色 (替代原确定性 SectorETFTradingSystem)
        if intent.get("intent") == "sector":
            sector_name = str(intent.get("sector") or "")
            etf_override = _sector_etf_override(sector_name, td)
            if not etf_override:
                # 2026-08-09: 不再硬拦截 "板块「XX」暂无可用 ETF 候选" —
                # 回退市场热点圆桌, 让 Agent 做语义分析后回答 (指定板块仍作
                # sector_query 传入数据收集; 匹配不到 ETF 时 Agent 会如实说
                # "该板块无对应 ETF 候选", 而不是死板 error 卡死)。
                logger.info(
                    "sector %r has no primary ETF; fallback to hotspot roundtable",
                    sector_name,
                )
                intent = _make_intent(
                    "market_hotspot",
                    sector=sector_name,
                    reason=f"板块无主 ETF, 回退热点分析: {sector_name}",
                )
            else:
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
                    _persisted_sector = False
                    _ws_top, _ws_pool = _etf_override_to_worker_inputs(etf_override)
                    for ev in _run_market_hotspot_roundtable(
                        q,
                        trade_date=td,
                        etf_override=etf_override,
                        top_sectors=_ws_top,
                        gainers=[],
                        etf_pool=_ws_pool,
                        provider=provider,
                        model=model,
                        api_key=api_key,
                        data_provider=data_provider,
                        data_model=data_model,
                    ):
                        if ev.get("type") == "verdict":
                            md = ev.setdefault("metadata", {})
                            md["mode"] = "sector_etf"
                            md["trade_date"] = td
                            md["sector"] = sector_name
                            md["roundtable"] = True
                            if not _persisted_sector:
                                _persist_conversation_history(
                                    q,
                                    str(ev.get("text") or ""),
                                    td,
                                    intent,
                                    conversation_id,
                                )
                                _persisted_sector = True
                        yield ev
                except Exception as exc:
                    logger.error("sector ETF roundtable failed: %s", exc)
                    yield {
                        "type": "error",
                        "message": f"sector_etf 圆桌分析失败: {safe_error_message(exc)}",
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
            # 审计 P1-2 (2026-08-10): 冷缓存 → 后台构建 + 快速返回, 不阻塞 SSE
            # (build cache / CLS 404 / vendor cooling / baostock 登录全在后台)。
            if _is_scan_cache_cold(td):
                _ensure_bg_cache_build(td)
                yield {
                    "type": "data_not_ready",
                    "trade_date": td,
                    "message": (
                        "该交易日数据缓存未就绪，正在后台构建（约 1-3 分钟），"
                        "构建完成后将自动继续…"
                    ),
                }
                return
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
            bundle: Any = None
            context: dict[str, Any] = {}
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
                    q, trade_date=td, domains=domains, semantic=intent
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
            yield {
                "type": "data_report",
                "report": report.model_dump(),
                "tool_calls": trace,
            }
            # chat-first (ADR-0019 调整): 前端无确认按钮, 数据就绪直接续流
            # 圆桌; 数据不足则明确报错, 不再停在 confirmation_requested.
            if report.status == "insufficient":
                yield {
                    "type": "error",
                    "message": "数据准备不充分，无法启动圆桌分析 — 请稍后重试或换一个交易日。",
                }
                return
            _mark_data_ready(token, coverage)
            yield {
                "type": "confirmation_accepted",
                "session_token": token,
            }
            # 批次 1 (消除重复扫描): 把请求内已扫的 bundle / scan_context 传给
            # 圆桌段, 避免 _collect_market_hotspot_data 与 SectorETFSelector
            # 内部再全量扫描 2 次。
            yield from _run_market_hotspot_roundtable_with_events(
                q,
                td,
                data_context,
                data_items,
                conversation_id,
                provider,
                model,
                api_key,
                scan_bundle=bundle,
                scan_context=context.get("scan_context") or {},
            )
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

        # ── 2b. 单股非 ETF 意图 (ticker) ──
        # 2026-08-08: TradingSystem (workflow.py) 已删 (无生产调用方);
        # 单股分析由 _run_single_etf_evaluation (sector_etf) 覆盖。
        # 走到这里说明 _classify_roundtable_intent 放行了一个非 ETF 单股意图,
        # 直接给出明确指引 (不静默 fallback)。
        ticker = intent.get("ticker") or _extract_ticker(q)
        yield {
            "type": "error",
            "message": (
                "当前版本仅支持板块 ETF 分析与市场热点分析。"
                + (
                    f"单股 {ticker} 请改用对应板块或 6 位 ETF 代码提问。"
                    if ticker
                    else ""
                )
                + "若想分析单只票，请明确写 6 位 ETF 代码（例：分析 588000.SH）。"
            ),
        }
        return
    finally:
        restore()


# ═══════════════════════════════════════════════════════════════
#  Market-hotspot AutoGen 4-agent roundtable
# ═══════════════════════════════════════════════════════════════


def _sector_etf_override(sector_name: str, trade_date: str) -> dict[str, Any] | None:
    """板块问询 → 构造单 ETF 圆桌注入上下文.

    2026-08-08: 板块 ETF 分析接入圆桌。用 SectorETFSelector 选板块主 ETF,
    把确定性板块证据 (verdict/reasons/risks/primary_etf) 打包成
    ``etf_override`` 供 ``_run_market_hotspot_roundtable`` 使用。
    """
    try:
        from ..data_agent.sector_etf import SectorETFSelector

        explanation = SectorETFSelector().explain_sector(sector_name, trade_date)
        primary = explanation.get("primary_etf") or {}
        code = str(primary.get("code") or "")
        if not code:
            return None
        candidate = explanation.get("candidate") or {}
        return {
            "code": code,
            "name": str(primary.get("name") or ""),
            "sector": sector_name,
            "score": float(candidate.get("score") or 0),
            "evidence": {
                "sector": sector_name,
                "verdict": str(explanation.get("verdict") or ""),
                "reasons": list(explanation.get("reasons") or []),
                "risks": list(explanation.get("risks") or []),
                "primary_etf": primary,
            },
        }
    except Exception as exc:  # pragma: no cover - data dependent
        logger.warning("sector_etf_override failed: %s", exc)
        return None


# ── SSE 断线续传缓冲 (ADR-0025, Dify 模式) ───────────────────────────
# conversation_id → [(seq, event)]。事件带 ``id:`` 字段, 客户端断线重连时
# EventSource 自动发 ``Last-Event-ID`` 头, 服务端从缓冲幂等补发未收到的
# 事件 (已跑过的 LLM 不重跑)。内存版, 单租户够用; 上限 200 条/会话防泄漏。
_SSE_EVENT_BUFFER: dict[str, list[tuple[int, dict[str, Any]]]] = {}
_SSE_EVENT_SEQ: dict[str, int] = {}
_SSE_BUFFER_LIMIT = 200


_MARKET_HOTSPOT_AGENT_DISPLAY = {
    "Market_Agent": ("Market Agent", "市场分析", "📊", "discussion"),
    "Event_Agent": ("Event Agent", "事件驱动", "📰", "discussion"),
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


def _flatten_etf_candidates(
    candidates: list[Any],
) -> list[dict[str, Any]]:
    """把 SectorETFSelector 的候选展开为 etf_pool 列表 (2026-08-09).

    只保留 5XXXXX.SH / 1XXXXX.SZ 格式的 ETF 代码。
    """
    pool: list[dict[str, Any]] = []
    for cand in candidates or []:
        for etf in getattr(cand, "etfs", None) or []:
            code = (etf.code or "").upper()
            if not (re.match(r"^5\d{5}\.SH$", code) or re.match(r"^1\d{5}\.SZ$", code)):
                continue
            pool.append(
                {
                    "code": code,
                    "name": etf.name or "",
                    "sector": cand.sector_name or "",
                    "score": float(cand.score or 0),
                }
            )
    return pool


def _collect_market_hotspot_data(
    trade_date: str,
    *,
    scan_results: list[Any] | None = None,
    scan_context: dict[str, Any] | None = None,
    risk_lists: dict[str, list[str]] | None = None,
    sector_query: str | None = None,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    dict[str, list[str]],
]:
    """Collect (top_sectors, gainers, etf_pool, risk_lists) for the roundtable.

    Returns four parallel structures:
      * top_sectors — sector name + score + change_pct
      * gainers — top tickers with their sector / change
      * etf_pool — ETF candidates (5XXXXX.SH / 1XXXXX.SZ) with sector
      * risk_lists — {st_status, suspended, delisting} from the cache-only
        scan path (data_agent layer, no network). Used by the web layer to
        run hard-risk ``check_all`` on the roundtable's ETF picks.

    Reuse params (batch 1, 消除重复扫描): 调用方 (market_hotspot 请求内
    ``_scan_market_hotspots``) 已扫过一次全市场, 把可复用部分传进来, 本函数
    不再创建 scanner 重新全量扫描, 也把 ``scan_results``/``scan_context`` 传给
    ``SectorETFSelector.select`` 跳过其内部 fallback scan。三者默认 None,
    保持旧行为 (自建 scanner 扫描 + collect_shared_data) 向后兼容。

    Fails soft: any exception → empty list for the affected group, never raises.
    The 5-agent roundtable is allowed to run with empty context (the agents
    just degrade gracefully), and the fallback inside
    :class:`MarketHotspotRoundtable` will use whatever data we have.
    """
    top_sectors: list[dict[str, Any]] = []
    gainers: list[dict[str, Any]] = []
    etf_pool: list[dict[str, Any]] = []

    # ── MarketScanner (no auto-refresh, no cache-only: trust the existing
    #    behaviour of MarketScanner and let the user-facing slow data
    #    collection take its course). ──
    # 批次 1: 传入 scan_results 时跳过重建 scanner / 重复 4 通道全量扫描。
    scanner: Any = None
    if scan_results is None:
        try:
            from ..data_agent.scanner import MarketScanner

            scanner = MarketScanner(top_sectors=5, top_n=20, auto_refresh_cache=False)
            scan_results = scanner.scan(trade_date) or []
        except Exception as exc:  # pragma: no cover - depends on data availability
            logger.warning("scanner.scan failed: %s", exc)
            scan_results = []
        if scan_context is None:
            scan_context = getattr(scanner, "_last_scan_context", {}) or {}

    # Real sector 涨跌幅 comes from the scan's own context: the scanner keeps
    # sector_ranking's change_pct on ``ctx["hot_sectors"]`` but never carries
    # it on ``ScanResult.extra``, so reading ``extra.get("change_pct")`` used
    # to return None → every sector showed 0.0%. Look it up from the context
    # instead so the roundtable sees the true sector move.
    sector_change_map = {
        str(s.get("sector_name") or "").strip(): float(s.get("change_pct") or 0)
        for s in (scan_context or {}).get("hot_sectors") or []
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
    # 2026-08-09: 用户显式指定的板块 (如"证券") 即使不热也补进 top_sectors,
    # 让 Market 等 agent 的 tier1 注入能看到该板块上下文 (否则只有 etf_pool
    # 有证券 ETF, 情绪/资金/轮动维度仍报"无证券板块数据")。
    if sector_query and not any(s.get("sector") == sector_query for s in top_sectors):
        top_sectors.append(
            {
                "sector": sector_query,
                "score": 0.0,
                "change_pct": 0.0,
                "members": [],
                # 2026-08-09: 标记为"用户指定", 供注入层区分热点/指定板块。
                "source": "user_query",
            }
        )

    # Build gainers (top 10 by change_pct)
    flat_members: list[dict[str, Any]] = []
    for s in top_sectors:
        for m in s["members"]:
            m2 = dict(m)
            m2["sector"] = s["sector"]
            flat_members.append(m2)
    flat_members.sort(key=lambda m: m.get("change_pct") or 0, reverse=True)
    gainers = flat_members[:10]

    # ETF candidates via SectorETFSelector — 传入 scan_results/scan_context,
    # select() 内部不再 fallback 全量扫描 (批次 1)。
    try:
        from ..data_agent.sector_etf import SectorETFSelector

        selector = SectorETFSelector(
            top_sectors=5,
            top_etfs_per_sector=2,
            auto_refresh_cache=False,
        )
        candidates = (
            selector.select(
                trade_date,
                scan_results=scan_results,
                scan_context=scan_context,
                # 2026-08-09: 用户显式指定板块 (如"证券板块") 时, 即使该板块
                # 不在热点 Top N 也拉进来 + 匹配对应 ETF — 避免"问证券板块"
                # 却只有医药 ETF 候选池的尴尬。
                sector_query=sector_query,
            )
            or []
        )
        etf_pool = _flatten_etf_candidates(candidates)
        # 2026-08-09 兜底: sector_query 是 LLM/关键词误判的泛化词 (如"板块ETF"
        # "观察池") 时 selector 只返回空 ETF 候选 (candidates 非空但无 ETF)
        # → 回退热点扫描, 不让用户看到"暂无可用 ETF 候选"。
        if not etf_pool and sector_query:
            logger.info(
                "sector_query %r matched no ETF; fallback to hot-scan",
                sector_query,
            )
            candidates = (
                selector.select(
                    trade_date,
                    scan_results=scan_results,
                    scan_context=scan_context,
                )
                or []
            )
            etf_pool = _flatten_etf_candidates(candidates)
    except Exception as exc:  # pragma: no cover
        logger.warning("SectorETFSelector failed: %s", exc)

    # Hard-risk lists (ST/停牌/退市) from the cache-only scan path — the web
    # layer later runs ``HardRiskController.check_all`` on the ETF picks so
    # code-level hard risk (AGENTS.md §3.1) covers the market-hotspot path.
    # 批次 1: 复用请求内已采集的 risk_lists 时不再重复 collect_shared_data。
    if risk_lists is None:
        risk_lists = {}
        if scanner is not None:
            try:
                shared = scanner.collect_shared_data(trade_date)
                risk_lists = shared.get("risk", {}) if isinstance(shared, dict) else {}
            except Exception as exc:  # pragma: no cover - data unavailable
                logger.warning("risk list collection failed: %s", exc)
                risk_lists = {}

    return top_sectors, gainers, etf_pool, risk_lists


def _etf_override_to_worker_inputs(
    etf_override: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把 etf_override (单 ETF/板块查询) 转成 worker 数据注入 (top_sectors/etf_pool)."""
    code = str(etf_override.get("code") or "")
    name = str(etf_override.get("name") or "")
    sector = str(etf_override.get("sector") or "")
    score = float(etf_override.get("score") or 0)
    etf_pool = [{"code": code, "name": name, "sector": sector, "score": score}]
    top_sectors = (
        [{"sector": sector, "score": score, "change_pct": 0.0, "members": []}]
        if sector
        else []
    )
    return top_sectors, etf_pool


def _run_market_hotspot_roundtable(
    question: str,
    *,
    trade_date: str,
    data_context: str = "",
    data_items: list[dict[str, Any]] | None = None,
    provider: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    data_provider: str | None = None,
    data_model: str | None = None,
    etf_override: dict[str, Any] | None = None,
    scan_bundle: Any = None,
    scan_context: dict[str, Any] | None = None,
    top_sectors: list[dict[str, Any]] | None = None,
    gainers: list[dict[str, Any]] | None = None,
    etf_pool: list[dict[str, Any]] | None = None,
) -> Generator[dict, None, None]:
    """Real AutoGen 4-agent roundtable for market hotspot + ETF recommendations.

    Replaces the old string-template market-hotspot path. Yields SSE events:
    ``data_start`` (already emitted by caller), ``agent_speak`` / ``agent_done``
    per AutoGen turn, ``etf_recommendation`` (single event with the ETF list
    + disclaimer), and finally ``verdict``.

    2026-08-08: 单 ETF / 板块分析接入圆桌 — 传 ``etf_override`` 时跳过
    ``_collect_market_hotspot_data`` (市场扫描), 用注入的单 ETF 上下文
    (code/name/sector/score/evidence) 跑同一 5 角色圆桌。

    Hard red lines:
    * Uses the real ``MarketHotspotRoundtable`` (no fake templates).
    * ``etf_recommendation`` event always carries at least one valid code
      (5XXXXX.SH or 1XXXXX.SZ) or a structured empty array (with disclaimer).
    * Disclaimer text is embedded in both the verdict and the etf_recommendation
      event payload so the front-end can render it without re-derivation.
    """
    from ..roundtable.market_hotspot import (
        DISCLAIMER,
        MarketHotspotRoundtable,
    )

    import time as _time

    # P1: 阶段计时 — UI 端 metadata.timings 直接消费
    _t0_data = _time.monotonic()
    _t0_roundtable = 0.0

    yield {
        "type": "market_hotspot_start",
        "msg": "启动真 AutoGen 4 圆桌: 市场/分析/审计/风控",
    }

    # ── A. Collect data context (top sectors / gainers / etf pool / risk lists) ──
    if etf_override:
        # 单 ETF / 板块分析: 注入上下文, 不重新做市场扫描
        _sector = str(etf_override.get("sector") or "")
        _score = float(etf_override.get("score") or 0)
        top_sectors = [
            {"sector": _sector, "score": _score, "change_pct": 0.0, "members": []}
        ]
        gainers: list[dict[str, Any]] = []
        etf_pool = [
            {
                "code": str(etf_override.get("code") or ""),
                "name": str(etf_override.get("name") or ""),
                "sector": _sector,
                "score": _score,
            }
        ]
        risk_lists: dict[str, list[str]] = {}
    else:
        # 批次 1 (消除重复扫描): market_hotspot 请求内 _scan_market_hotspots
        # 已扫过一次, 把 scan_results / risk_lists / scan_context 传下去,
        # 避免 _collect_market_hotspot_data 与 SectorETFSelector 内部重复
        # 4 通道全量扫描。无 bundle (如 session_token 续流段) 时保持旧行为。
        reuse_results: list[Any] | None = None
        reuse_risk: dict[str, list[str]] | None = None
        if scan_bundle is not None:
            _results = list(getattr(scan_bundle, "results", []) or [])
            reuse_results = _results if _results else None
            _shared = getattr(scan_bundle, "shared_raw", {}) or {}
            _risk = _shared.get("risk")
            reuse_risk = _risk if isinstance(_risk, dict) else None
        top_sectors, gainers, etf_pool, risk_lists = _collect_market_hotspot_data(
            trade_date,
            scan_results=reuse_results,
            scan_context=scan_context,
            risk_lists=reuse_risk,
            sector_query=_infer_sector(question),
        )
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
    from ..roundtable.roundtable_engine import RoundtableStatus

    roundtable_kwargs: dict[str, str] = {}
    if provider:
        roundtable_kwargs["provider"] = provider
    if model:
        roundtable_kwargs["model"] = model
    roundtable = MarketHotspotRoundtable(**roundtable_kwargs)
    # 单 ETF 模式: 把确定性 evidence (流动性/折溢价/趋势/回测/评分) 拼进 question,
    # 圆桌 5 角色基于硬数据辩论, 不臆测。
    if etf_override and etf_override.get("evidence"):
        question = (
            f"{question}\n\n【确定性数据 (来自代码层计算, 圆桌须基于此分析)】\n"
            + json.dumps(etf_override["evidence"], ensure_ascii=False, indent=2)
        )
    _ev_queue: _queue.Queue = _queue.Queue()
    _DONE = object()
    _result_holder: list[Any] = [None]
    _exc_holder: list[BaseException | None] = [None]
    _t0_roundtable = _time.monotonic()

    def _drive():
        restore = _apply_llm_overrides(
            provider=provider,
            model=model,
            api_key=api_key,
            data_provider=data_provider,
            data_model=data_model,
        )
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
        elif _kind == "token":
            # 2026-08-08 (ADR-0023/0025): LangGraph 引擎 token 增量 → 打字机流
            _source = str(_payload.get("agent") or "")
            _display = _MARKET_HOTSPOT_AGENT_DISPLAY.get(
                _source, (_source, _source, "💬", "discussion")
            )
            _agent_name, _label, _icon, _phase = _display
            _seat_id = _source.lower().replace("_agent", "")
            yield {
                "type": "agent_token",
                "agent": _agent_name,
                "label": _label,
                "icon": _icon,
                "phase": _phase,
                "role": _agent_name,
                "seat_id": _seat_id,
                "status": "speaking",
                "text": str(_payload.get("text") or ""),
            }
        elif _kind == "thought":
            # 2026-08-08 (ADR-0023/0025): 推理过程增量 → 前端深度思考折叠区
            _source = str(_payload.get("agent") or "")
            _display = _MARKET_HOTSPOT_AGENT_DISPLAY.get(
                _source, (_source, _source, "💬", "discussion")
            )
            _agent_name, _label, _icon, _phase = _display
            _seat_id = _source.lower().replace("_agent", "")
            yield {
                "type": "agent_thought",
                "agent": _agent_name,
                "label": _label,
                "phase": _phase,
                "role": _agent_name,
                "seat_id": _seat_id,
                "text": str(_payload.get("text") or ""),
                "delta": bool(_payload.get("delta", True)),
            }
        elif _kind == "supervisor_decision":
            # 2026-08-08 (ADR-0025): 主 Agent 派发决策 → 前端可显示派发集合
            yield {
                "type": "supervisor_decision",
                "intent": str(_payload.get("intent") or "full_analysis"),
                "workers": list(_payload.get("workers") or []),
                "mode": str(_payload.get("mode") or "full_analysis"),
            }
        elif _kind == "tool_call":
            # 2026-08-08 (ADR-0027): worker think-then-act 工具请求事件 → SSE
            # (与 _adapt_frontend_events 的 tool_call → tool_activity 映射配套)
            _source = str(_payload.get("agent") or "")
            _display = _MARKET_HOTSPOT_AGENT_DISPLAY.get(
                _source, (_source, _source, "💬", "discussion")
            )
            _agent_name, _label, _icon, _phase = _display
            yield {
                "type": "tool_call",
                "agent": _agent_name,
                "label": _label,
                "icon": _icon,
                "phase": _phase,
                "calls": list(_payload.get("calls") or []),
            }
        elif _kind == "speak":
            _source = str(_payload.get("agent") or "")
            _display = _MARKET_HOTSPOT_AGENT_DISPLAY.get(
                _source,
                (_source, _source, "💬", "discussion"),
            )
            _agent_name, _label, _icon, _phase = _display
            _seat_id = _source.lower().replace("_agent", "")
            # 2026-08-09 (v9.2 UI 对齐): Moderator/Auditor 提问完成时, 把 4 段 markdown
            # 切分为 4 条独立的 moderator_question 事件, 让前端在 round_divider round=2
            # 前插入 4 问独立面板 (timeline.js renderModeratorQuestions)。
            # 仅当文本确实是 "Moderator 针对性提问" (skills/moderator.py question_template)
            # 才解析; finalize 阶段文本包含 "最终裁定" 不会触发 (gate: "针对性提问" 必须出现)。
            if _source == "Auditor_Agent":
                _text_full = str(_payload.get("text") or "")
                _parsed_qs = _parse_moderator_questions(_text_full)
                for _q in _parsed_qs:
                    yield {
                        "type": "moderator_question",
                        "target": _q["seat"],
                        "text": _q["text"],
                        "ts": str(_payload.get("ts") or ""),
                    }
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
                # 2026-08-08: 结构化终裁 JSON (机读) 标记, 前端时间线跳过渲染
                "machine_json": bool(_payload.get("machine_json")),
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
        # ADR-0019 (2026-08-06): 失败直接报错, 不再返回 fallback result。
        # 兜底推荐已删除 — 用户看到的是明确错误, 而非圆桌从未作出的推荐。
        yield {
            "type": "error",
            "message": f"market_hotspot_roundtable: {safe_message}",
            "metadata": {
                "provider": "",
                "mode": "market_hotspot_roundtable",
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
    _error_code = getattr(result, "error_code", "") or ""
    if (
        _status in {RoundtableStatus.FAILED, RoundtableStatus.DETERMINISTIC_FALLBACK}
        or _error_code == "moderator_json_missing"
    ):
        logger.error(
            "market-hotspot AutoGen round table invalid/failed: status=%s error=%s",
            _status,
            _error_code or getattr(result, "error", ""),
        )
        # ADR-0019: 失败直接报错, 不再返回 fallback result (同异常分支)。
        reason = _error_code or getattr(result, "error", "failed")
        yield {
            "type": "error",
            "message": f"market_hotspot_roundtable: {safe_error_message(reason)}",
            "metadata": {
                "provider": getattr(result, "llm_provider", "") or "",
                "mode": "market_hotspot_roundtable",
                "model": getattr(result, "model", "") or "",
                "final_decisions_applied": False,
                "roundtable_status": str(_status),
                "error_code": _error_code,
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
    # 2026-08-08: 用 etf_spot 缓存给每条推荐补上 latest_price / change_pct /
    # premium_discount,让前端能渲染可视化卡片 (现价 + 涨跌幅 + 溢价率染色)。
    # 容错: 缓存读不到 / 单只 code 不在缓存 → 字段保持 None (卡片照样渲染)。
    if etf_payload:
        try:
            from ..data_agent.local_cache import get_cached_etf_spot
            from ..data_agent.trading_calendar import resolve_market_trade_date

            spot_td = resolve_market_trade_date(trade_date)
            spot_rows = get_cached_etf_spot(spot_td) or []
            spot_idx: dict[str, dict[str, Any]] = {}
            for r in spot_rows:
                if not isinstance(r, dict):
                    continue
                key = str(r.get("code") or r.get("raw_code") or "").strip()
                if key:
                    spot_idx[key] = r
            for item in etf_payload:
                if not isinstance(item, dict):
                    continue
                hit = spot_idx.get(str(item.get("code") or "").strip())
                if hit is None:
                    continue
                item.setdefault("latest_price", hit.get("latest_price"))
                item.setdefault("change_pct", hit.get("change_pct"))
                item.setdefault("premium_discount", hit.get("premium_discount"))
                item.setdefault("amount", hit.get("amount"))
        except Exception as exc:  # noqa: BLE001 - enrichment 失败不阻断主流程
            logger.debug("etf_recommendations spot enrichment failed: %s", exc)
    # 硬风控兜底 (AGENTS.md §3.1: 代码层硬风控不可覆盖, LLM 不得覆写)。
    # 圆桌 Risk_Agent 已做软性否决; 此处对推荐结果再执行 hard_risk.check_all
    # (ST/停牌/退市), HARD_VETO 的 ETF 从推荐中剔除并记录 warnings。
    hard_vetoes: list[tuple[str, str]] = []
    if risk_lists and etf_payload:
        from ..risk.hard_risk import HardRiskController, RiskVerdictType

        controller = HardRiskController()
        filtered: list[dict[str, Any]] = []
        for item in etf_payload:
            verdict = controller.check_all(
                code=str(item.get("code") or ""),
                st_list=risk_lists.get("st_status") or None,
                suspended_list=risk_lists.get("suspended") or None,
                delisting_list=risk_lists.get("delisting") or None,
            )
            if verdict.verdict == RiskVerdictType.HARD_VETO:
                hard_vetoes.append(
                    (str(item.get("code") or ""), "; ".join(verdict.reasons))
                )
            else:
                filtered.append(item)
        etf_payload = filtered
    if hard_vetoes:
        logger.warning(
            "market-hotspot hard-risk vetoes: %s",
            [f"{c} ({r})" for c, r in hard_vetoes],
        )
    _result_status = getattr(result, "status", RoundtableStatus.COMPLETED)
    _result_error_code = getattr(result, "error_code", "") or ""
    _result_termination = getattr(result, "termination_reason", "") or ""
    _etf_recommendation_event = {
        "type": "etf_recommendation",
        "items": etf_payload,
        "disclaimer": result.disclaimer or DISCLAIMER,
        "fallback": False,
        "trade_date": trade_date,
        "warnings": list(result.warnings or [])
        + [f"hard_risk_veto: {c} ({r})" for c, r in hard_vetoes],
        "roundtable_status": str(_result_status),
        "risk_veto": _result_error_code == "all_candidates_risk_blocked"
        or bool(hard_vetoes),
        # v6.5.10 (issue 2026-08-06-1648): Risk 否决时拿低相关板块 ETF 作为反方案
        # 前端 verdict 块会显示「Risk 否决了热门, 这些是同交易日控制集中度的替代」。
        "risk_veto_alternatives": list(
            getattr(result, "risk_veto_alternatives", []) or []
        ),
        "hard_risk_vetoes": [{"code": c, "reasons": r} for c, r in hard_vetoes],
    }
    yield _etf_recommendation_event

    # ── E. Final verdict ──
    _t_roundtable_ms = int((_time.monotonic() - _t0_roundtable) * 1000)
    _t_total_ms = int((_time.monotonic() - _t0_data) * 1000)
    _final_decisions_applied = (
        bool(etf_payload)
        and str(getattr(result, "final_decision", "") or "").upper() == "RECOMMEND"
        and _result_error_code != "all_candidates_risk_blocked"
    )
    yield {
        "type": "verdict",
        "text": result.verdict or result.summary or "未生成最终结论",
        "metadata": {
            "provider": result.llm_provider or "langgraph",
            "mode": result.mode or "market_hotspot_roundtable",
            "model": result.model or "",
            # 2026-08-09: 透传 result.summary (finalize markdown 含 "4 Agent 立场"
            # 段), 给 contradictions fallback 提供源文。
            "summary": result.summary or "",
            "roundtable_engine": "langgraph",
            "autogen_requested": False,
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
            # ADR-0018: Moderator 终裁 JSON 透传 (2026-08-08 起, 前端 verdict 卡
            # 优先读真实 decision/pressure, 不再靠 etf_items 启发式猜)。
            "final_decision": getattr(result, "final_decision", "") or "",
            "pressure": getattr(result, "pressure", "") or "",
            "risk_veto": _result_error_code == "all_candidates_risk_blocked"
            or bool(hard_vetoes),
            # v6.5.10: 与 etf_recommendation event 同字段, 便于前端统一读 metadata.risk_veto_alternatives
            "risk_veto_alternatives": list(
                getattr(result, "risk_veto_alternatives", []) or []
            ),
            # v8.0 报告总结模板 (2026-08-09): 给 verdict 卡加 5 metric / 矛盾 / 下一步数据源
            # - top_sector:    板块涨幅 + 综合分 (来自 top_sectors[0])
            # - gainers_top:   资金面 / 涨幅代理 (来自 gainers[0])
            # - stance_disagreements: 跨 agent 矛盾 (来自 result.stance_disagreements, 已存在)
            # - hard_veto_count: 硬风控触发数 (用于 5/5 触发 分数盒)
            # 前端 timeline.js renderVerdictCard 接 metrics/contradictions/next_steps
            # 三个新字段, 缺失时显示 "—" (向后兼容旧事件)。
            "top_sector": (
                (getattr(result, "top_sectors", None) or [{}])[0]
                if getattr(result, "top_sectors", None)
                else {}
            ),
            "gainers_top": (
                (getattr(result, "gainers", None) or [{}])[0]
                if getattr(result, "gainers", None)
                else {}
            ),
            "stance_disagreements": list(
                getattr(result, "stance_disagreements", []) or []
            ),
            "hard_veto_count": len(hard_vetoes),
            "risk_veto_count": (
                1 if _result_error_code == "all_candidates_risk_blocked" else 0
            )
            + (1 if hard_vetoes else 0),
            # 2026-08-09 (v9.2 UI 对齐): 完整 meta 行 — rounds / tokens / tools /
            # data_integrity / adr。从 result.raw_messages + agent_outputs 提取
            # (LLM 每次响应附 token_usage, tool_call 事件单算)。设计稿 shots-07
            # 底部要求: 圆桌轮次 2 / token 12,847 / 工具调用 7 / 数据完整度 0.62 /
            # Risk ADR-0011。
            **_accumulate_run_stats(result),
            "adr": "ADR-0011",
        },
    }


def _accumulate_run_stats(result: Any) -> dict[str, Any]:
    """从 result 累加 token / tool_calls / data_integrity / rounds。

    字段语义 (2026-08-10 审计 P1-3 修订):

    - tokens_total:    raw_messages 里真实 token_usage 累加 (prompt+completion+
                        total 取其一); 无 token_usage 时回退 LLM 调用数 × 1500 估算。
    - tool_calls_total: result.tool_calls_total (Task 1: 引擎从 worker 工具循环
                        汇总) 优先; 回退 raw_messages 里 ToolCallRecord /
                        tool_call 记录的 tool_calls 长度累加。
    - data_integrity:  result.data_status 里 ok 占比 (真实口径); 无 data_status
                        时回退 coverage_score/100; 再无 → 0.5 中性默认。
    - rounds:          始终 = 2 (Plan-then-Execute 双轮, ADR-0018 v2)

    返回 keys: rounds / tokens_total / tool_calls_total / data_integrity
    """
    out: dict[str, Any] = {
        "rounds": 2,
        "tokens_total": 0,
        "tool_calls_total": 0,
        "data_integrity": 0.5,
    }
    if result is None:
        return out
    # 1. tokens: 优先累加真实 token_usage；没有 trace 时才退回估算。
    try:
        msgs = list(getattr(result, "raw_messages", []) or [])
        llm_calls = 0
        tokens_total = 0
        has_token_usage = False
        tool_calls_total = 0
        for msg in msgs:
            if not isinstance(msg, dict):
                continue
            source = str(msg.get("source") or msg.get("role") or "").lower()
            msg_type = str(msg.get("type") or "").lower()
            usage = msg.get("token_usage") or {}
            if isinstance(usage, dict):
                prompt_tokens = int(usage.get("prompt_tokens") or 0)
                completion_tokens = int(usage.get("completion_tokens") or 0)
                total_tokens = int(usage.get("total_tokens") or 0)
                usage_total = total_tokens or prompt_tokens + completion_tokens
                if usage_total:
                    tokens_total += usage_total
                    has_token_usage = True
            # assistant / final / moderator / auditor = LLM 产出端；tool_call 不算 LLM 调用
            if msg_type != "tool_call" and msg_type != "toolcallrecord" and (
                source
                in (
                    "assistant",
                    "final",
                    "moderator",
                    "auditor",
                    "moderator_agent",
                    "auditor_agent",
                    "market",
                    "event",
                    "analysis",
                    "risk",
                )
                or source.endswith("_agent")
            ):
                llm_calls += 1
            # 工具调用计数: ToolCallRecord (Task 1, 引擎落) / tool_call 记录
            tcs = msg.get("tool_calls")
            if msg_type in ("toolcallrecord", "tool_call") and isinstance(tcs, list):
                tool_calls_total += len(tcs)
        # 2026-08-10 (审计 P1-3): 引擎已把真实 tool_calls_total 写进 result → 优先
        _engine_total = int(getattr(result, "tool_calls_total", 0) or 0)
        if _engine_total:
            tool_calls_total = _engine_total
        if not has_token_usage:
            if llm_calls == 0 and msgs:
                # 兜底: 任何非 user/system/tool_call 消息都算 1 次 LLM 调用
                llm_calls = sum(
                    1
                    for m in msgs
                    if isinstance(m, dict)
                    and str(m.get("type") or "").lower() not in ("tool_call", "toolcallrecord")
                    and str(m.get("source") or m.get("role") or "").lower()
                    not in ("user", "system", "human")
                )
            tokens_total = llm_calls * 1500
        out["tokens_total"] = tokens_total
        out["tool_calls_total"] = tool_calls_total
    except Exception:
        pass
    # 2. data_integrity: 真实 data_status → ok 占比 (2026-08-10 审计 P1-3)。
    try:
        ds = getattr(result, "data_status", None) or {}
        if ds:
            ok_count = sum(1 for v in ds.values() if str(v).lower() == "ok")
            out["data_integrity"] = round(ok_count / len(ds), 2)
        elif getattr(result, "coverage_score", None) is not None:
            try:
                out["data_integrity"] = round(
                    float(result.coverage_score) / 100.0, 2
                )
            except (TypeError, ValueError):
                out["data_integrity"] = 0.5
    except Exception:
        pass
    return out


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
    data_provider: str | None = None,
    data_model: str | None = None,
    mentioned_codes: list[str] | None = None,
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

        # 批次 1: 本流程上方已 route_to_vendor 拉过 ETF 日线, 直接传入,
        # 避免 _etf_trend_quality 再走 sina 拉一次全历史。
        trend = float(
            SectorETFSelector._etf_trend_quality(etf_code, daily_rows=daily_rows) or 0.0
        )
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

    # ── 圆桌综合 (2026-08-08: 单 ETF 分析接入圆桌 5 角色) ──
    # 确定性 evidence 注入圆桌, 5 角色 (市场/事件/因子/风控/主持人) 辩论后终裁。
    etf_override = {
        "code": etf_code,
        "name": str(info_row.get("name") or spot_row.get("name") or ""),
        "sector": str(info_row.get("sector") or spot_row.get("sector") or ""),
        "score": score,
        "evidence": evidence,
    }
    try:
        _ws_top, _ws_pool = _etf_override_to_worker_inputs(etf_override)
        for ev in _run_market_hotspot_roundtable(
            question,
            trade_date=trade_date,
            etf_override=etf_override,
            top_sectors=_ws_top,
            gainers=[],
            etf_pool=_ws_pool,
            provider=provider,
            model=model,
            api_key=api_key,
            data_provider=data_provider,
            data_model=data_model,
        ):
            if ev.get("type") == "verdict":
                md = ev.setdefault("metadata", {})
                md["mode"] = "etf_eval"
                md["trade_date"] = trade_date
                md["etf_code"] = etf_code
                md["score"] = score
                md["verdict"] = verdict_word
                md["evidence"] = evidence
                md["roundtable"] = True
            yield ev
        return
    except Exception as exc:
        logger.warning("etf roundtable failed, fallback to single-LLM: %s", exc)

    # ── 兜底: 单轮 LLM 综合 (圆桌不可用时) ──
    from ..core._common import get_llm

    # 审计 P0-1 (2026-08-10): 实体绑定 — 问题里其他代码标注为参照, 禁止混用
    binding_note = ""
    if mentioned_codes:
        _others = [c for c in mentioned_codes if c.upper() != etf_code.upper()]
        if _others:
            binding_note = (
                f"\n\n问题中还提到: {', '.join(_others)}。本次只评估目标代码 "
                f"{etf_code}；这些代码仅作对比参照，严禁把它们的指标/结论写到 "
                f"{etf_code} 头上，严禁用其他代码替代目标代码输出。若用户是要对比"
                "多只 ETF，请明确说明当前仅支持单只 ETF 分析。"
            )

    prompt = (
        f"你是 A 股 ETF 研究员。评估 {etf_code} 当前是否值得关注/买入。\n"
        "以下证据全部来自确定性计算, 只基于这些数据回答, 不臆测:\n"
        + json.dumps(evidence, ensure_ascii=False, indent=2)
        + binding_note
        + "\n\n请用中文给出 ≤250 字结论, Markdown, 结构:\n"
        "## 结论: 合适 / 关注 / 不合适\n"
        f"**评分**: {score}/100\n"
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

    # 审计 P0-1 (2026-08-10): 确定性守卫 — 其他代码混入目标答案时标记复核
    entity_binding_warning = ""
    if mentioned_codes:
        _others = [c for c in mentioned_codes if c.upper() != etf_code.upper()]
        for _oc in _others:
            _target_mentions = answer.upper().count(etf_code.upper())
            _other_mentions = answer.upper().count(_oc.upper())
            if _other_mentions and _other_mentions > _target_mentions:
                entity_binding_warning = (
                    f"\n\n> ⚠️ 实体绑定: 回复中 {_oc} 出现次数 ({_other_mentions}) 超过"
                    f"目标代码 {etf_code} ({_target_mentions})，疑似混用代码，已标记需复核。"
                )
                break
    if entity_binding_warning:
        answer += entity_binding_warning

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


# ── 冷缓存后台构建 (审计 P1-2, 2026-08-10) ────────────────────────────
# 未缓存日不再同步阻塞 SSE (build cache/CLS 404/vendor cooling/baostock 登录
# 全在后台 daemon 跑), 前端轮询 data-status 就绪后自动续流。
_BG_CACHE_BUILD_LOCK = threading.Lock()
_BG_CACHE_BUILD_STARTED: dict[str, bool] = {}
_BG_CACHE_BUILD_DONE: dict[str, bool] = {}


def _is_scan_cache_cold(trade_date: str) -> bool:
    """True = 该交易日扫描缓存陈旧/缺失 → 需要后台构建。

    用 DataCoordinator 的工件判定 (纯只读) — 与 ``_stream_build_cache_progress``
    内部逻辑一致; 判定失败时兑底看主缓存文件。
    """
    try:
        from ..data_agent.data_coordinator import (
            DataCoordinator,
            market_hotspot_needs,
        )

        coord = DataCoordinator()
        res = coord.resolve(market_hotspot_needs(), trade_date, background=False)
        return bool(res.refresh_actions)
    except Exception:  # noqa: BLE001 - 判定失败兑底文件检查
        logger.warning(
            "cache cold check failed for %s; falling back to file check",
            trade_date,
        )
        from pathlib import Path

        from ..config import config

        path = (
            Path(str(config.get("results_dir"))) / "local_cache"
            / f"short_term_signals_{trade_date}.json"
        )
        try:
            return not path.exists() or path.stat().st_size == 0
        except OSError:
            return True


def _ensure_bg_cache_build(trade_date: str) -> None:
    """幂等地启动后台缓存构建 daemon (进程内按 trade_date 去重).

    前台快速返回 data_not_ready; 构建完成后端 (data-status 轮询) 检测缓存
    就绪 → 前端自动重跑。daemon 线程不阻塞、不投递, 进程退出即消亡。
    """
    with _BG_CACHE_BUILD_LOCK:
        if _BG_CACHE_BUILD_DONE.get(trade_date):
            return
        if _BG_CACHE_BUILD_STARTED.get(trade_date):
            return
        _BG_CACHE_BUILD_STARTED[trade_date] = True

    def _worker() -> None:
        try:
            from ..data_agent.data_coordinator import (
                DataCoordinator,
                market_hotspot_needs,
            )

            coord = DataCoordinator()
            res = coord.resolve(market_hotspot_needs(), trade_date, background=False)
            coord.run_plan(res.refresh_actions, trade_date)
        except BaseException as exc:  # noqa: BLE001 - 后台构建失败不影响主请求
            logger.warning("bg cache build failed for %s: %s", trade_date, exc)
        finally:
            with _BG_CACHE_BUILD_LOCK:
                _BG_CACHE_BUILD_DONE[trade_date] = True

    threading.Thread(
        target=_worker, daemon=True, name=f"bg-cache-{trade_date}"
    ).start()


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


# ── chat-first 契约: 两步 roundtable (POST /run 排队 → GET /stream 流式) ──
# 前端 main.js 先 POST /api/v1/roundtable/run 拿到 conversation_id, 再用
# EventSource 订阅 GET /api/v1/roundtable/stream。后端在此先登记 pending 运行,
# stream 端点再取出并执行, 把后端原生事件翻译成前端渲染的事件词汇。
_PENDING_RUNS: dict[str, dict[str, Any]] = {}
_PENDING_RUNS_LOCK = threading.Lock()
_PENDING_RUNS_TTL_SECONDS = 600
# 前端 timeline.js 的 stance chip 枚举 (renderRoleNode / renderVoteChip)
# 2026-08-13: 无引用 (前端直接消费后端 stance 字符串), 删除。


def _frontend_role(name: str) -> str:
    """Map backend agent/role labels onto the 5 timeline role keys."""
    n = (name or "").lower()
    if "market" in n:
        return "market"
    if "risk" in n:
        return "risk"
    # market_hotspot 圆桌用 Auditor_Agent 承担 Moderator (roundtable 内部
    # speaker remap 只改 dialogue record, agent_speak 事件仍带 Auditor 标签)
    if "moderator" in n or "auditor" in n:
        return "moderator"
    if "event" in n:
        return "event"
    # analysis / backtest / decision / sector / etf all land here
    return "analysis"


def _clean_agent_text(text: Any) -> str:
    """净化 agent 输出: 去推理块 (<think>) 与裸 JSON 片段, 保留 markdown.

    UI 展示给用户的是结论, 不是 LLM 内部推理/结构:
    - ``<think>...</think>`` / ``<thinking>...</thinking>``: 推理模型 (MiniMax
      M2.7 / DeepSeek-reasoner) 的思考过程, 不应展示给用户
    - 裸 JSON 对象/数组片段: agent 内部结构化输出泄漏 (stance 卡等)
    """
    if text is None:
        return ""
    # 2026-08-08: 防御性 — ev.get('text') 偶尔是 dict/list (e.g. agent 内部
    # 结构化输出泄漏), str() 会变成 "[object Object]"; 改用 JSON 序列化,
    # 这样用户至少能看到结构内容,而不是一个无意义的 token
    if isinstance(text, str):
        s = text
    elif isinstance(text, (dict, list)):
        import json as _json

        try:
            s = _json.dumps(text, ensure_ascii=False, indent=2)
        except Exception:
            s = repr(text)
    else:
        s = str(text)
    if not s.strip():
        return ""
    # 1) 推理块 (跨行非贪婪)
    s = re.sub(r"<think[^>]*>.*?</think>", "", s, flags=re.S)
    s = re.sub(r"<thinking[^>]*>.*?</thinking>", "", s, flags=re.S)
    # 2) 裸 JSON 对象/数组片段 (站内结构泄漏, 非用户内容)
    s = re.sub(r"\{\s*[\"'][a-zA-Z_][\w]*[\"']\s*:.*?\}", "", s, flags=re.S)
    s = re.sub(r"\[\s*\{\s*[\"'][a-zA-Z_][\w]*[\"']\s*:.*?\}\]", "", s, flags=re.S)
    # 3) 压缩行尾空白
    s = re.sub(r"[ \t]+\n", "\n", s)
    return s.strip()


_EVIDENCE_ID_RE = re.compile(r"\[(ev_[A-Za-z0-9_/-]+)\]")
_ROLE_FALLBACK_SOURCES = {
    "market": ["ev_market_context", "ev_sector_context"],
    "analysis": ["ev_etf_pool", "ev_kline_context"],
    "event": ["ev_news_context"],
    "risk": ["ev_risk_context", "ev_etf_pool"],
    "moderator": ["ev_roundtable_dialogue"],
}

_ROLE_EMPTY_SUMMARIES = {
    "market": "Market Agent 未输出可读分析, 已按市场数据不足处理。",
    "analysis": "Analysis Agent 未输出可读分析, 已按因子数据不足处理。",
    "event": "Event Agent 无可读事件分析; 无新闻支撑时按数据不足处理, 维持 NEUTRAL。",
    "risk": "Risk Agent 未输出可读分析, 已按风险信息不足处理。",
    "moderator": "Moderator 未输出可读裁定说明。",
}


def _summary_from_agent_json(raw_text: Any) -> str:
    """Recover a display summary from a JSON-only agent trailer if possible."""
    if isinstance(raw_text, dict):
        obj = raw_text
    else:
        s = str(raw_text or "").strip()
        if not s:
            return ""
        fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, flags=re.S)
        if fenced:
            s = fenced.group(1).strip()
        try:
            obj = json.loads(s)
        except Exception:
            return ""
    if not isinstance(obj, dict):
        return ""
    summary = str(obj.get("summary") or "").strip()
    if summary:
        return summary
    reasons = obj.get("reasons")
    if isinstance(reasons, list):
        joined = "；".join(str(item).strip() for item in reasons if str(item).strip())
        if joined:
            return joined
    return ""


def _extract_evidence_ids(text: str) -> list[str]:
    """Return unique evidence ids in first-seen order."""
    out: list[str] = []
    seen: set[str] = set()
    for match in _EVIDENCE_ID_RE.finditer(text or ""):
        ev_id = match.group(1)
        if ev_id in seen:
            continue
        seen.add(ev_id)
        out.append(ev_id)
    return out


def _frontend_agent_evidence(ev: dict[str, Any], round_no: int = 1) -> dict[str, Any]:
    raw_text = ev.get("text") or ev.get("summary") or ""
    text = _clean_agent_text(raw_text)
    role = _frontend_role(str(ev.get("role") or ev.get("agent") or ""))
    if text in {"{}", "[]"}:
        text = ""
    if not text:
        text = _summary_from_agent_json(raw_text) or _ROLE_EMPTY_SUMMARIES.get(
            role, "该角色未输出可读分析, 已按数据不足处理。"
        )
    sources = _extract_evidence_ids(text) or list(
        _ROLE_FALLBACK_SOURCES.get(role, ["ev_roundtable_context"])
    )
    return {
        "type": "agent_evidence",
        "role": role,
        "stance": "NEUTRAL",
        "summary": text,
        "sources": sources,
        "ts": str(ev.get("ts") or ""),
        "round": int(round_no or 1),
    }


# ── Moderator 4 问面板解析 (v9.2 UI 对齐) ────────────────────────────────
# Moderator 提问 prompt (skills/moderator.py question_template) 要求 LLM 输出:
#   ## Moderator 针对性提问
#   → Market: <提问, 必须引用具体数字, 指出矛盾或缺口>
#   → Event: <提问, 必须追问收入暴露数据源 / chain_quality 判定 / 证伪条件具体性>
#   → Analysis: <提问, 必须追问估值数据源 / 拥挤度触发 / 权重分配 / 历史回测>
#   → Risk: <提问, 必须追问流动性数字 / 估值分位数据源 / 阻断理由具体数字>
#
# 解析出 4 段 → emit 4 条 moderator_question 事件 → 前端 round_divider round=2
# 时累积 → renderModeratorQuestions (timeline.js) 渲染 2x2 独立面板。
# 失败 (非提问文本, 如 finalize) → 返回空 list, 不 emit 任何事件。
_MODERATOR_QUESTION_SEATS = (
    ("market", r"market[:：]"),
    ("event", r"event[:：]"),
    ("analysis", r"analysis[:：]"),
    ("risk", r"risk[:：]"),
)


def _parse_moderator_questions(text):
    """Parse Moderator 提问 markdown 文本为 4 段 (seat, question).

    Returns empty list if the text is not a moderator 提问 output (e.g.
    finalize or unrelated prose).  The first matching segment wins; segments
    are stripped and truncated to a reasonable preview length.
    """
    if not text or "moderator" not in text.lower():
        return []
    if "针对性提问" not in text and "moderator 针对性提问" not in text.lower():
        return []
    out = []
    for seat, marker in _MODERATOR_QUESTION_SEATS:
        # 匹配 "→ Market:" / "Market:" / "## Market" 等宽松前缀
        pat = re.compile(
            rf"(?:^|[\n\r>])\s*(?:→\s*)?{marker}\s*([^\n]+(?:\n(?![#\n]|→\s*(?:Market|Event|Analysis|Risk|MODERATOR))[^\n]+)*)",
            re.IGNORECASE | re.MULTILINE,
        )
        m = pat.search(text)
        if m:
            q = " ".join(
                line.strip() for line in m.group(1).splitlines() if line.strip()
            )
            if q and q not in (item["text"] for item in out):
                out.append({"seat": seat, "text": q})
    return out


def _frontend_verdict_card(
    ev: dict[str, Any],
    etf_items: list[dict[str, Any]],
    etf_warnings: list[str],
    stance_items: list[dict[str, Any]],
    risk_veto: bool,
    risk_veto_alts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build the verdict card shape timeline.js.renderVerdictCard consumes."""
    text = _clean_agent_text(ev.get("text") or ev.get("summary") or "")
    metadata = ev.get("metadata") or {}
    veto = risk_veto or bool(metadata.get("risk_veto"))
    # ADR-0018: 优先用 Moderator 终裁 JSON 的真实 decision/pressure;
    # 缺失/非法时回落启发式 (向后兼容旧 roundtable 路径)。
    real_decision = str(metadata.get("final_decision") or "").strip().upper()
    real_pressure = str(metadata.get("pressure") or "").strip().lower()
    invalid_adjudication = any(
        "auditor_json_missing" in str(item) or "moderator_json_missing" in str(item)
        for item in etf_warnings
    ) or str(metadata.get("roundtable_status") or "").lower() in {
        "deterministic_fallback",
        "failed",
    }
    if real_decision in {"RECOMMEND", "WATCH", "REJECT"}:
        decision = real_decision
        if real_pressure in {"upgrade", "neutral", "downgrade"}:
            pressure = real_pressure
        elif decision == "REJECT":
            pressure = "downgrade"
        else:
            pressure = "neutral"
        confidence = 0.9 if decision == "REJECT" else 0.75
    else:
        if invalid_adjudication:
            decision, pressure, confidence = "NEUTRAL", "neutral", 0.5
        elif veto:
            decision, pressure, confidence = "REJECT", "downgrade", 0.9
        elif etf_items:
            decision, pressure, confidence = "RECOMMEND", "upgrade", 0.75
        else:
            decision, pressure, confidence = "NEUTRAL", "neutral", 0.5

    # 2026-08-09 (v9.2 UI 对齐): 投票盒用 5 桶 (recommend/watch/reject/neutral/exclude)
    # 跟 timeline.js renderVerdictCard 的 vote-tally-bar 完全一致; worker stance
    # 映射 INCLUDE→recommend / WATCH→watch / EXCLUDE→exclude / 其他→neutral, 然后
    # 加上 Moderator 终裁 decision: RECOMMEND→recommend / WATCH→watch /
    # REJECT→reject。
    votes = {"recommend": 0, "watch": 0, "reject": 0, "neutral": 0, "exclude": 0}
    for item in stance_items:
        s = str(item.get("stance") or "").strip().lower()
        if s in ("include", "support", "recommend"):
            votes["recommend"] += 1
        elif s in ("caution", "watch"):
            votes["watch"] += 1
        elif s in ("exclude", "downgrade"):
            votes["exclude"] += 1
        else:
            votes["neutral"] += 1
    # 终裁视为第 5 票 (Moderator decision 单独计), 避免重复 worker 已投过
    if decision == "RECOMMEND":
        votes["recommend"] += 1
    elif decision == "WATCH":
        votes["watch"] += 1
    elif decision == "REJECT":
        votes["reject"] += 1
    elif decision == "NEUTRAL":
        votes["neutral"] += 1
    if not stance_items and not decision:
        votes["recommend"] = len(etf_items)

    sources: list[dict[str, Any]] = []
    if veto:
        for alt in risk_veto_alts:
            if isinstance(alt, dict):
                sources.append(
                    {
                        "up": False,
                        "text": f"{alt.get('code', '')} {alt.get('name', '')}".strip(),
                    }
                )
            else:
                sources.append({"up": False, "text": str(alt)})
    else:
        for item in etf_items:
            if isinstance(item, dict):
                sources.append(
                    {
                        "up": True,
                        "text": f"{item.get('code', '')} {item.get('name', '')}".strip(),
                    }
                )

    return {
        "type": "verdict",
        "decision": decision,
        "pressure": pressure,
        "confidence": confidence,
        "votes": votes,
        "sources": sources,
        "reasoning": text,
        # v8.0 报告总结模板 (2026-08-09): 给前端 timeline.js renderVerdictCard
        # 提供 5 metric 盒 + 矛盾 + 下一步建议。缺失字段时前端显示 "—",
        # 旧 SSE 流不传这些 key 也安全 (前端检测 .metrics 存在性)。
        "metrics": _build_verdict_metrics(
            metadata, etf_items, veto, int(metadata.get("hard_veto_count") or 0)
        ),
        "contradictions": _build_contradictions(
            metadata, stance_items=stance_items, decision=decision
        ),
        "next_steps": _build_next_steps(
            decision=decision,
            pressure=pressure,
            confidence=confidence,
            veto=veto,
            sources=sources,
            etf_items=etf_items,
        ),
        # v8.0 报告总结 (2026-08-09, 对齐 07-preview 的 v-meta): 交易日 / 耗时 /
        # 候选数 — 前端 renderVerdictCard 渲染 .verdict-meta 行, 缺失字段不渲染。
        "meta": {
            "trade_date": str(metadata.get("trade_date") or ""),
            "total_ms": int((metadata.get("timings") or {}).get("total_ms") or 0),
            "etf_count": int(metadata.get("etf_count") or 0),
            "roundtable_status": str(metadata.get("roundtable_status") or ""),
            # 2026-08-09 (v9.2 UI 对齐): 设计稿要求完整 meta 行, 加 rounds/tokens/
            # tools/data_integrity/adr。前端 timeline.js renderVerdictCard 读取这些
            # 字段渲染 .verdict-meta 行, 缺失不渲染 (向后兼容旧 SSE 流)。
            "rounds": int(metadata.get("rounds") or 2),
            "tokens": int(metadata.get("tokens_total") or 0),
            "tools": int(metadata.get("tool_calls_total") or 0),
            "data_integrity": float(metadata.get("data_integrity") or 0.0),
            "adr": str(metadata.get("adr") or ""),
        },
    }


# ---------------------------------------------------------------------------
# v8.0 报告总结模板 (2026-08-09) — 5 metric / 矛盾 / 下一步 三个辅助函数
# ---------------------------------------------------------------------------


def _build_verdict_metrics(
    metadata: dict[str, Any],
    etf_items: list[dict[str, Any]],
    veto: bool,
    hard_veto_count: int = 0,
) -> dict[str, str]:
    """从 SSE verdict metadata 构造 5 个 metric 盒的展示值。

    字段对照 (前端 renderVerdictCard 的 .verdict-metric .lbl):
      - sector_change   板块涨幅
      - width           宽度 / 涨跌停
      - capital_inflow  主力净流入
      - composite_score 综合分 (修正后)
      - hard_risk       硬风控 (触发的风控数 / 总数)

    缺数据 → "—" (前端 fallback), 永远不抛错。
    """
    out: dict[str, str] = {}

    # 1. 板块涨幅 — 从 top_sector.change_pct
    top_sector = metadata.get("top_sector") or {}
    if isinstance(top_sector, dict):
        chg = top_sector.get("change_pct")
        if isinstance(chg, (int, float)):
            out["sector_change"] = f"{chg:+.2f}%"
        elif chg is not None:
            out["sector_change"] = str(chg)

    # 2. 宽度 / 涨跌停 — 当前 SSE 流不直接暴露 (依赖 tier1.sentiment)
    #   兜底: 推 "0 / 0" 是 chat-first 项目里"无涨跌停覆盖"的常见状态;
    #   前端看到 0/0 染红色 is-warn。
    #   注: 真接入需后端 Market_Agent 报告里 structured 出来, 留为 "—"
    #   让用户看到明确缺失, 避免 silent wrong。
    # out["width"] = "0 / 0"   # 暂留 — 前端 fallback 显示 "—"

    # 3. 主力净流入 — 优先 etf_payload[0].change_pct (近似),
    #   或 gainers[0].change_pct (涨幅代理, 不是真净流入, 但前端能染色)
    if etf_items and isinstance(etf_items[0], dict):
        chg = etf_items[0].get("change_pct")
        if isinstance(chg, (int, float)):
            out["capital_inflow"] = f"{chg:+.2f}% (代理)"
    if "capital_inflow" not in out:
        gainers_top = metadata.get("gainers_top") or {}
        if isinstance(gainers_top, dict):
            chg = gainers_top.get("change_pct")
            if isinstance(chg, (int, float)):
                out["capital_inflow"] = f"{chg:+.2f}%"

    # 4. 综合分 (修正后) — top_sector.strength_score (0-10), 转 "/ 3.5 阈值" 显示
    if isinstance(top_sector, dict):
        score = top_sector.get("strength_score")
        if isinstance(score, (int, float)):
            out["composite_score"] = f"{score:.1f} / 3.5"

    # 5. 硬风控 — 触发数 / 5 (5 是模型允许的最大风控数)
    total = 5
    triggered = int(hard_veto_count or 0)
    if veto:
        triggered = max(triggered, 1)
    out["hard_risk"] = f"{triggered} / {total} 触发"

    return out


def _build_contradictions(
    metadata: dict[str, Any],
    stance_items: list[dict[str, Any]] | None = None,
    decision: str = "",
) -> list[str]:
    """从 metadata.stance_disagreements 渲染成矛盾列表。

    原始结构 (来自 detect_stance_disagreements):
      {agent, primary, secondary, source?, evidence?}

    输出: 字符串列表, 每条 ≤ 80 字, 适合前端 .cross-contradictions li 直接渲染。

    三段式保底 (让 contradictions 段永远不空, 满足设计稿 numbered 列表要求):
      L1: metadata.stance_disagreements 显式记录 (LLM detect 出的)
      L2: metadata.summary markdown "X vs Y" / "X 背离 Y" / "X 矛盾 Y" 模式
      L3: worker stance + moderator decision 形成对子 (eg "Market: support vs
          Risk: block"), 反映 "圆桌内部分歧"
    """
    out: list[str] = []
    # L1
    raw = metadata.get("stance_disagreements") or []
    if isinstance(raw, list):
        for item in raw[:6]:
            if not isinstance(item, dict):
                continue
            agent = str(item.get("agent") or item.get("role") or "Agent")
            primary = str(item.get("primary") or "").strip()
            secondary = str(item.get("secondary") or "").strip()
            if not (primary and secondary):
                continue
            agent_short = agent.split("_")[0] if "_" in agent else agent
            out.append(f"**{agent_short}** 立场分裂: {primary} vs {secondary}")

    # L2
    if not out:
        out = _fallback_extract_contradictions(metadata)

    # L3: worker stance 对子 — 当所有 worker 立场都是 NEUTRAL 时, L1/L2 都会
    # 拿到空结果, 但圆桌内部其实仍有 "市场面看多 / 风险面看空" 式的分歧。
    # 把 worker stance 排序 (support/caution/block), 取最 support 与最
    # cautious/block 两条形成对子, 加上 Moderator 终裁 decision, 拼出
    # 2-3 条 numbered 矛盾项。
    if not out and stance_items:
        try:
            stance_norm = []
            for item in stance_items:
                if not isinstance(item, dict):
                    continue
                agent = str(item.get("role") or item.get("agent") or "Agent")
                stance_raw = str(item.get("stance") or "").strip().lower()
                # 标准化: support/include/recommend → 看多; caution/watch → 观望;
                # block/exclude/downgrade → 看空; 其他 → 中性
                if stance_raw in (
                    "support",
                    "include",
                    "recommend",
                    "long",
                    "bull",
                    "看多",
                ):
                    stance_norm.append((agent, "看多"))
                elif stance_raw in ("caution", "watch", "观望", "中性偏多"):
                    stance_norm.append((agent, "观望"))
                elif stance_raw in (
                    "block",
                    "exclude",
                    "downgrade",
                    "short",
                    "bear",
                    "看空",
                ):
                    stance_norm.append((agent, "看空"))
                else:
                    stance_norm.append((agent, "中性"))

            bulls = [(a, s) for a, s in stance_norm if s == "看多"]
            bears = [(a, s) for a, s in stance_norm if s == "看空"]
            watches = [(a, s) for a, s in stance_norm if s == "观望"]
            neutrals = [(a, s) for a, s in stance_norm if s == "中性"]

            if bulls and bears:
                a1 = bulls[0][0].split("_")[0]
                a2 = bears[0][0].split("_")[0]
                out.append(
                    f"**{a1}** 看多 vs **{a2}** 看空: 资金/事件支撑与风险约束冲突"
                )
            if bulls and watches:
                a1 = bulls[0][0].split("_")[0]
                a2 = watches[0][0].split("_")[0]
                out.append(f"**{a1}** 看多 vs **{a2}** 观望: 进出场时机存在分歧")
            if decision == "WATCH" and (bulls or bears):
                # 终裁 WATCH 时, 把 moderator 立场列为冲突点
                who = (bulls or bears)[0][0].split("_")[0]
                out.append(
                    f"**Moderator** 中立 vs **{who}** 倾向: 数据完整度不足以定调"
                )
            if not out and len(neutrals) >= 2:
                a1 = neutrals[0][0].split("_")[0]
                a2 = neutrals[1][0].split("_")[0]
                out.append(f"**{a1}** 与 **{a2}** 均为中性: 数据不足, 圆桌内部分歧弱化")
        except Exception:
            pass

    return out


def _fallback_extract_contradictions(metadata: dict[str, Any]) -> list[str]:
    """从 moderator 终裁 markdown 提取 "X vs Y" 模式 + stance 不一致样本。

    数据源优先级:
    1. result.summary / metadata.summary (finalize markdown)
    2. metadata.stance_disagreements 已经在 _build_contradictions 优先处理
    3. metadata.agent_outputs 里的 stance 字段, 找 stance 不一致

    找到 "X vs Y" 或 "X 与 Y" 字样的句子作为矛盾项。
    """
    text = ""
    if isinstance(metadata, dict):
        text = str(metadata.get("summary") or metadata.get("text") or "")
    if not text:
        return []

    # 抓 "X vs Y" 模式 (贪婪匹配, 每行最多一条)
    out: list[str] = []
    # 1) 数字 / 评分 vs 数字 / 评分 (e.g. "1.3 vs 4.8", "EXCLUDE vs WATCH")
    pat_vs = re.compile(
        r"([A-Za-z\u4e00-\u9fa5][A-Za-z0-9\u4e00-\u9fa5·]{1,30})[^。\n]{0,30}?\bvs\b\s+([A-Za-z0-9\u4e00-\u9fa5+\-%.]+)",
        re.IGNORECASE,
    )
    for m in pat_vs.finditer(text):
        a = m.group(1).strip().rstrip("：:,.。")
        b = m.group(2).strip().rstrip("：:,.。")
        # 过滤过短 / 全数字 / 常见停用词
        if len(a) < 2 or len(b) < 1:
            continue
        if a in ("这里", "那里", "就是"):
            continue
        sentence = f"**{a}** vs **{b}** 立场冲突"
        if sentence not in out:
            out.append(sentence)
        if len(out) >= 4:
            break
    # 2) "X 不一致 / 矛盾 Y" 模式
    if not out:
        pat_conflict = re.compile(
            r"([A-Za-z\u4e00-\u9fa5]{2,15})[^。\n]{0,15}?(?:矛盾|不一致|背离|断裂|倒挂)[^。\n]{0,15}?([A-Za-z0-9\u4e00-\u9fa5+\-%.]+)",
        )
        for m in pat_conflict.finditer(text):
            a = m.group(1).strip()
            b = m.group(2).strip()
            sentence = f"**{a}** 与 **{b}** 数据矛盾"
            if sentence not in out:
                out.append(sentence)
            if len(out) >= 3:
                break
    return out


def _build_next_steps(
    decision: str,
    pressure: str,
    confidence: float,
    veto: bool,
    sources: list[dict[str, Any]],
    etf_items: list[dict[str, Any]],
) -> str:
    """根据终裁构建下一步建议 markdown。启发式, 没用 LLM 调用。

    4 种典型场景:
      1. REJECT + 硬风控触发 → 转向控制集中度的替代方向
      2. REJECT + 无 veto   → 等待 G1-G5 数据完整化后再评估
      3. WATCH              → 关注资金扩散 / 事件锚点
      4. RECOMMEND          → 候选清单, 注意仓位与止损
    """
    items: list[str] = []
    intro = ""

    if veto:
        intro = "**热门候选被风控拦截** (硬风控触发), 建议**转向控制集中度的替代方向**"
        items = [
            "检查被拦截原因 (ST / 停牌 / 退市 / 集中度), 等待解禁窗口",
            "关注其他低相关性板块的同一交易日 ETF, 替代热门方向",
            "等 G1-G5 数据完整化后再评估 (8 月底半年报窗口)",
        ]
    elif decision == "REJECT":
        intro = "**当前不建议配置**, 触发 ADR-0011 硬风控 / 数据缺失兜底"
        items = [
            "等 G1-G5 数据完整化后再评估 (8 月底半年报窗口)",
            "改看**有事件锚点** (政策 / 业绩 / 订单) 的板块",
            "关注**资金扩散** 而非单一 ETF 流入的板块",
        ]
    elif decision == "WATCH":
        intro = "**保留观察**, 信号方向不明确, 暂不建仓"
        items = [
            "继续跟踪关键事件 / 资金面变化 (1-2 周窗口)",
            "等 5 个 metric 全部转正向再升级到 RECOMMEND",
            "若综合分 < 3.5 持续 3 日, 考虑降级到 REJECT",
        ]
    else:  # RECOMMEND / NEUTRAL
        if etf_items and sources:
            intro = f"**候选清单已生成** ({len(sources)} 只), 按 {decision} 立场配置"
            items = [
                "按 etf_payload 顺序评估每只 ETF 的流动性 + 跟踪纯度",
                "设硬止损 (单只 -3%, 板块 -5%) 防极端行情",
                "1 周后复盘综合分变化, 决定加仓 / 减仓 / 退出",
            ]
        else:
            intro = "**当前数据不足以给出明确方向**, 暂不配置"
            items = [
                "等 G1-G5 数据完整化后再评估",
                "关注**有事件锚点** 的板块",
            ]

    # 用 markdown 列表 — 前端 md() 渲染
    body = "\n".join(f"{i + 1}. {it}" for i, it in enumerate(items))
    return f"{intro}\n\n{body}"


def _frontend_final_reply(
    card: dict[str, Any],
    ev: dict[str, Any],
    etf_items: list[dict[str, Any]],
    etf_warnings: list[str],
) -> dict[str, Any]:
    """Build the 3-callout final reply shape timeline.js.renderFinalReply consumes."""
    text = _clean_agent_text(ev.get("text") or ev.get("summary") or "")
    summary = re.sub(r"(?m)^#+\s*", "", text).strip() or "圆桌分析完成"
    recs = [
        f"{item.get('name', '')}（{item.get('code', '')}）"
        for item in etf_items
        if isinstance(item, dict) and (item.get("name") or item.get("code"))
    ]
    recommendations = "；".join(recs) if recs else "见上方裁定卡"
    if card["decision"] == "REJECT":
        risk = "风险否决：热门候选被风控拦截，建议转向控制集中度的替代方向。"
    elif etf_warnings:
        risk = "；".join(str(w) for w in etf_warnings)
    else:
        risk = ""
    # 2026-08-12 (UI 升级): 透传 v8 verdict 卡字段 — timeline.js renderFinalReply
    # 优先用新字段 (decision/pressure/confidence/votes/sources/reasoning/
    # metrics/contradictions/next_steps/disclaimer), 旧字段作为 fallback.
    # disclaimer 缺时使用 P0-1 标准措辞, 与 verdict 卡一致。
    _disclaimer_default = (
        "本结论仅为研究输出，不构成交易建议。系统不下单，不推荐单只标的。"
    )
    return {
        "type": "final_reply",
        # 2026-08-09 (输出格式规范化): 完整 Markdown 报告原样透传 (保留 # 标题),
        # 前端渲染成 .full-report 长报告; summary 仍用于摘要条。
        "full_report": text,
        # 旧字段 (向后兼容)
        "summary": summary,
        "recommendations": recommendations,
        "risk_warnings": risk,
        "action_items": "请结合行情与自身风险承受能力谨慎决策。",
        # v8 verdict 卡字段 (新)
        "decision": card.get("decision", "NEUTRAL"),
        "pressure": card.get("pressure", "neutral"),
        "confidence": card.get("confidence", 0.5),
        "votes": card.get("votes", {}),
        "sources": card.get("sources", []),
        "reasoning": card.get("reasoning", ""),
        "metrics": card.get("metrics", {}),
        "contradictions": card.get("contradictions", []),
        "next_steps": card.get("next_steps", ""),
        "meta": card.get("meta", {}),
        "disclaimer": card.get("disclaimer") or _disclaimer_default,
    }


def _adapt_frontend_events(events):
    """Translate backend roundtable events into the chat-first SSE contract.

    Backend emits intent_meta / data_* / agent_speak / agent_stance /
    etf_recommendation / verdict; the front-end (main.js + timeline.js) renders
    conversation_started / agent_evidence / round_divider / verdict /
    final_reply / error.  Unknown backend events are dropped.  Generator keeps
    the stream live as events arrive from a long-running roundtable.
    """
    started = False
    etf_items: list[dict[str, Any]] = []
    etf_warnings: list[str] = []
    stance_items: list[dict[str, Any]] = []
    risk_veto = False
    risk_veto_alts: list[dict[str, Any]] = []
    # 2026-08-08 (round 标注修复): 按"发言者重复出现且已见满一轮 → 新轮"分段,
    # 与 roundtable_engine._number_rounds 的语义一致 (TEAM_SIZE=5: 4 worker + Moderator)。
    # 只在完整发言 (agent_speak) 时推进: token/thought 是并行 worker 的交错增量流,
    # 逐帧推进会把同一个发言拆成多次轮次切换 (实测 round_divider 刷屏)。
    _ROUND_TEAM_SIZE = 5
    _round_n = 1
    _round_seen: list[str] = []

    def _note_speaker(agent: str) -> bool:
        """按完整发言者推进轮次; 返回是否进入新轮 (需要发 round_divider)。"""
        nonlocal _round_n, _round_seen
        agent = str(agent or "").strip()
        if not agent or agent in _round_seen and len(_round_seen) < _ROUND_TEAM_SIZE:
            return False  # 本轮内重复发言 (工具回注等), 不推进
        if agent in _round_seen and len(_round_seen) >= _ROUND_TEAM_SIZE:
            _round_n += 1
            _round_seen = [agent]
            return True
        _round_seen.append(agent)
        return False

    def _kickstart() -> list[dict[str, Any]]:
        nonlocal started
        if started:
            return []
        started = True
        return [
            {"type": "conversation_started", "agents": []},
            {"type": "round_divider", "round": 1},
        ]

    for ev in events:
        t = ev.get("type")
        if t == "thinking_progress":
            # 2026-08-08: 思考阶段进度 (意图分析 / LLM 语义分析 / 数据路由)
            # 在 conversation_started 之前就推送,让用户看到实时进度而非空白 spinner。
            yield from _kickstart()
            yield {
                "type": "thinking_progress",
                "stage": str(ev.get("stage") or "intent"),
                "message": str(ev.get("message") or "正在分析问题…"),
            }
        elif t == "agent_speak":
            # 2026-08-08: 结构化终裁 JSON (机读) 不进前端时间线 —
            # 长报告已展示, 避免双通道出现两条 Moderator 终裁。
            if ev.get("machine_json"):
                continue
            new_round = _note_speaker(str(ev.get("agent") or ""))
            yield from _kickstart()
            if new_round:
                yield {"type": "round_divider", "round": _round_n}
            yield _frontend_agent_evidence(ev, _round_n)
        elif t == "agent_token":
            # 2026-08-08 (ADR-0025): token 增量透传 (打字机渲染); 附带当前 round
            # (不推进轮次 — 并行 worker 的 token 交错, 推进只在 agent_speak)
            yield from _kickstart()
            yield {**ev, "round": _round_n}
        elif t == "agent_thought":
            # 2026-08-08 (ADR-0025): 推理过程透传 (深度思考折叠区)
            yield from _kickstart()
            yield {**ev, "round": _round_n}
        elif t == "supervisor_decision":
            # 2026-08-08 (ADR-0025): 主 Agent 派发决策透传
            yield from _kickstart()
            yield ev
        elif t == "tool_call":
            # 工具调用日志 (2026-08-08): 只转发工具名 + 成功/失败,
            # 不含参数/返回值 (简洁 + 不泄露敏感细节)。前端可折叠展示。
            yield from _kickstart()
            yield {
                "type": "tool_activity",
                "agent": _frontend_role(str(ev.get("agent") or "")),
                "calls": list(ev.get("calls") or []),
                "ts": str(ev.get("ts") or ""),
            }
        elif t == "moderator_question":
            # 2026-08-09 (v9.2 UI 对齐): Moderator 4 问独立面板 — console.py 已经在
            # speak 分支 parse + emit 4 条 moderator_question 事件, 这里直接透传
            # 到前端 round_divider round=2 触发的 .mod-questions 渲染。
            yield from _kickstart()
            yield ev
        elif t == "data_not_ready":
            # 审计 P1-2 (2026-08-10): 冷缓存快速返回 — 透传给前端轮询续流
            yield from _kickstart()
            yield {**ev}
        elif t == "build_cache_progress":
            # 数据未采集好: 先回复“正在采集数据” (进度事件 → data_prep_progress)
            yield from _kickstart()
            msg = str(ev.get("msg") or ev.get("stage") or "").strip()
            yield {
                "type": "data_prep_progress",
                "message": f"正在采集数据：{msg}" if msg else "正在采集数据…",
                # 2026-08-08: 转发 elapsed_s 给前端,渲染实时计时器 +
                # indeterminate 进度条 (build_cache 总时长不可预估, 3-6min)
                "elapsed_s": int(ev.get("elapsed_s") or 0),
            }
        elif t == "agent_stance":
            stance_items = list(ev.get("items") or [])
        elif t == "etf_recommendation":
            etf_items = list(ev.get("items") or [])
            etf_warnings = list(ev.get("warnings") or [])
            risk_veto = bool(ev.get("risk_veto"))
            risk_veto_alts = list(ev.get("risk_veto_alternatives") or [])
            # 2026-08-08: 单独 emit etf_recommendations 事件,前端渲染成卡片
            # (而不是塞进 final_reply.recommendations 文本)。先于 verdict 推送
            # 顺序上紧跟 etf_recommendation; 同一 session 内 items 只在最后一轮更新。
            yield from _kickstart()
            yield {
                "type": "etf_recommendations",
                "items": [dict(it) for it in etf_items if isinstance(it, dict)],
                "warnings": list(etf_warnings),
                "risk_veto": risk_veto,
                "risk_veto_alternatives": [
                    dict(a) for a in risk_veto_alts if isinstance(a, dict)
                ],
            }
        elif t == "verdict":
            yield from _kickstart()
            card = _frontend_verdict_card(
                ev, etf_items, etf_warnings, stance_items, risk_veto, risk_veto_alts
            )
            if card:
                yield card
                yield _frontend_final_reply(card, ev, etf_items, etf_warnings)
        elif t == "error":
            yield from _kickstart()
            yield {
                "type": "error",
                "message": str(ev.get("message") or "unknown error"),
            }


# ═══════════════════════════════════════════════════════════════
#  Pydantic 请求模型 (POST 端点)
# ═══════════════════════════════════════════════════════════════
# 字段类型提供 OpenAPI 请求 schema; 取值合法性 (日期格式/范围/必填) 仍在
# handler 手动校验, 以保留测试锁定的 400 错误语义 (Pydantic 只做结构解析).
# cache_days / unit_shares 用 ``int | str`` 兼容旧调用方传字符串数字/非法值.


class RoundtableRunRequest(BaseModel):
    message: str | None = None
    q: str | None = None
    conversation_id: str | None = None
    trade_date: str | None = None
    session_token: str | None = None
    provider: str | None = None
    model: str | None = None
    api_key: str | None = None
    live_confirmed: bool | None = None
    # ADR-0026 双模型: data_provider/data_model = 数据准备/工具模型槽
    # (思考模型不支持 tool_choice 时由 DataPrep 优先使用)。
    data_provider: str | None = None
    data_model: str | None = None


class RoundtableConfirmRequest(BaseModel):
    session_token: str | None = None


class RoundtableAuditRequest(BaseModel):
    trade_date: str | None = None
    live_confirmed: bool | None = None


# api_status and api_llm_config moved to routers/system.py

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
async def api_roundtable_confirm(payload: RoundtableConfirmRequest):
    """确认数据就绪 → 解锁续流 (幂等). 失败返回 404/409 语义."""
    token = str(payload.session_token or "").strip()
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


@app.get("/api/v1/roundtable/data-status")
async def api_roundtable_data_status(
    trade_date: str = Query(..., description="交易日 YYYY-MM-DD"),
):
    """冷缓存构建状态轮询 (审计 P1-2, 2026-08-10).

    ready=True → 缓存已就绪, 前端可带原问题重跑 (hot path 快速通过数据准备)。
    冷缓存时后台 daemon 正在构建, 前端每 10s 轮询。
    """
    try:
        cold = _is_scan_cache_cold(trade_date)
    except Exception as exc:  # noqa: BLE001 - 判定失败按未就绪处理
        return JSONResponse(
            content={
                "ready": False,
                "cold": True,
                "trade_date": trade_date,
                "message": safe_error_message(exc),
            },
            status_code=200,
        )
    return JSONResponse(
        content={
            "ready": not cold,
            "cold": cold,
            "trade_date": trade_date,
            "message": "数据未就绪，正在后台构建" if cold else "数据已就绪",
        },
        status_code=200,
    )


@app.post("/api/v1/roundtable/audit")
async def api_roundtable_audit(payload: RoundtableAuditRequest, request: Request):
    requested_trade_date = payload.trade_date
    if requested_trade_date is None or str(requested_trade_date).strip() == "":
        trade_date = date.today().isoformat()
    else:
        trade_date = _normalize_iso_trade_date(requested_trade_date)
        if trade_date is None:
            return _invalid_trade_date_response()
    if not bool(payload.live_confirmed):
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
        # 冷启动扫描 + build_cache 进度转发都放到 worker 线程, 避免阻塞
        # event loop (扫描可能 3-6 分钟); 与 run/stream 端点同一模式.
        queue: asyncio.Queue[dict | None] = asyncio.Queue()
        cancel_event = threading.Event()

        def work():
            try:
                queue.put_nowait({"type": "session_meta", "trade_date": trade_date})
                try:
                    for ev in _stream_build_cache_progress(trade_date):
                        if cancel_event.is_set():
                            return
                        queue.put_nowait(ev)
                except Exception as exc:
                    logger.warning("audit build_cache progress stream failed: %s", exc)
                if cancel_event.is_set():
                    return
                bundle, context = _scan_market_hotspots(trade_date)
                snapshot = _market_data_quality_snapshot(bundle, context)
                audit = _format_data_quality_audit(snapshot)
                queue.put_nowait(
                    {
                        "type": "data_source",
                        "status": "ok",
                        "msg": audit,
                        "snapshot": snapshot,
                        "items": snapshot.get("items", []),
                    }
                )
                queue.put_nowait(
                    {
                        "type": "audit_complete",
                        "status": "ok",
                        "msg": "数据源审计完成",
                    }
                )
            except Exception as exc:
                logger.error("data audit failed: %s", exc)
                queue.put_nowait({"type": "error", "message": safe_error_message(exc)})
            finally:
                _LIVE_RUN_LOCK.release()
                queue.put_nowait(None)

        t = threading.Thread(target=work, daemon=True)
        t.start()
        while True:
            # 客户端断开则置取消标记, 停止 build_cache 转发与后续扫描.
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


@app.post("/api/v1/roundtable/run")
async def api_roundtable_post(payload: RoundtableRunRequest, request: Request):
    """Chat-first contract: accept ``{message, conversation_id}`` and reply with
    the accepted ``conversation_id`` as JSON.  The heavy roundtable work is then
    streamed by ``GET /api/v1/roundtable/stream`` as SSE.

    Legacy callers that send ``q`` / ``live_confirmed`` still work: ``q`` is
    accepted as a fallback alias, and the live-mode lock no longer blocks a
    plain chat request (the front-end has no live toggle).
    """
    q = str(payload.message or payload.q or "").strip()
    if not q:
        return JSONResponse(
            content={"type": "error", "message": "missing q or message"},
            status_code=400,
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
    trade_date = payload.trade_date
    conversation_id = payload.conversation_id
    session_token = str(payload.session_token or "").strip() or None
    if trade_date is not None and str(trade_date).strip() != "":
        if _normalize_iso_trade_date(trade_date) is None:
            return _invalid_trade_date_response()
    if payload.api_key:
        return JSONResponse(
            content={
                "type": "error",
                "message": "send api key via X-LLM-API-Key header",
            },
            status_code=400,
        )
    provider = request.headers.get("X-LLM-Provider") or payload.provider
    model = request.headers.get("X-LLM-Model") or payload.model
    api_key = request.headers.get("X-LLM-API-Key")
    # ADR-0026 双模型: data 槽 = 数据准备/工具模型 (thinking 模型 tool_choice
    # 受限时由 DataPrep 优先使用)。header 优先于 payload。
    data_provider = request.headers.get("X-LLM-Data-Provider") or payload.data_provider
    data_model = request.headers.get("X-LLM-Data-Model") or payload.data_model

    cid = str(conversation_id or "").strip() or f"conv-{uuid.uuid4().hex[:8]}"
    with _PENDING_RUNS_LOCK:
        # 清理从未被 stream 消费的过期 pending (防内存缓慢增长)
        _expire_before = time.time() - _PENDING_RUNS_TTL_SECONDS
        for _stale in [
            _k
            for _k, _v in _PENDING_RUNS.items()
            if _v.get("created_at", 0) < _expire_before
        ]:
            _PENDING_RUNS.pop(_stale, None)
        _PENDING_RUNS[cid] = {
            "q": q,
            "trade_date": trade_date,
            "conversation_id": cid,
            "provider": provider,
            "model": model,
            "api_key": api_key,
            "session_token": session_token,
            "data_provider": data_provider,
            "data_model": data_model,
            "created_at": time.time(),
        }
    return JSONResponse(
        content={"conversation_id": cid, "type": "accepted"},
        status_code=200,
    )


@app.get("/api/v1/roundtable/stream")
async def api_roundtable_stream(
    conversation_id: str = Query(...), request: Request = None
):
    """SSE stream for a pending roundtable run (chat-first contract).

    ``POST /api/v1/roundtable/run`` queues a run under a conversation id; this
    endpoint pops it and streams front-end-shaped events (conversation_started /
    agent_evidence / verdict / final_reply / error).  Unknown ids get a terminal
    error event so an EventSource reconnect loop cannot re-run expensive work.
    """
    with _PENDING_RUNS_LOCK:
        pending = _PENDING_RUNS.pop(conversation_id, None)
    if pending is None:
        return StreamingResponse(
            iter(
                [
                    f"data: {json.dumps({'type': 'error', 'message': '会话不存在或已过期，请重新提问'}, ensure_ascii=False)}\n\n"
                ]
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    async def gen():
        queue: asyncio.Queue[dict | None] = asyncio.Queue()
        cancel_event = threading.Event()
        _cid = str(pending.get("conversation_id") or "")
        _buffer = _SSE_EVENT_BUFFER.setdefault(_cid, [])
        _seq = _SSE_EVENT_SEQ.setdefault(_cid, 0)

        # 断线续传 (ADR-0025): 客户端断线后 EventSource 重连自动带
        # ``Last-Event-ID`` 头 → 从缓冲幂等补发未收到的事件, 不重跑 LLM。
        # 缓冲含 stream_end 时补发到结束; 无则补发后补一个 stream_end。
        _last_event_id = request.headers.get("last-event-id")
        if _last_event_id and _buffer:
            try:
                _resume_from = int(_last_event_id) + 1
            except ValueError:
                _resume_from = 0
            for _s, _ev in _buffer:
                if _s >= _resume_from:
                    yield (f"id: {_s}\ndata: {json.dumps(_ev, ensure_ascii=False)}\n\n")
            if not any(_ev.get("type") == "stream_end" for _, _ev in _buffer):
                yield (
                    "data: "
                    + json.dumps({"type": "stream_end", "ok": True}, ensure_ascii=False)
                    + "\n\n"
                )
            return

        def work():
            try:
                for ev in _adapt_frontend_events(
                    run_roundtable(
                        pending["q"],
                        trade_date=pending.get("trade_date"),
                        conversation_id=pending.get("conversation_id"),
                        provider=pending.get("provider"),
                        model=pending.get("model"),
                        api_key=pending.get("api_key"),
                        session_token=pending.get("session_token"),
                        data_provider=pending.get("data_provider"),
                        data_model=pending.get("data_model"),
                    )
                ):
                    if cancel_event.is_set():
                        break
                    queue.put_nowait(ev)
            except Exception as e:
                logger.error("roundtable stream failed: %s", e)
                queue.put_nowait({"type": "error", "message": safe_error_message(e)})
            finally:
                queue.put_nowait(None)

        t = threading.Thread(target=work, daemon=True)
        t.start()
        _idle_since = 0
        while True:
            # 客户端断开则置取消标记, 让 work() 停掉生成器 (不再产生新的
            # LLM 调用), 避免关页面后持续烧 token。
            if await request.is_disconnected():
                cancel_event.set()
                break
            try:
                ev = await asyncio.wait_for(queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                # 2026-08-08 (ADR-0025): SSE 心跳 — 静默超 25s 发 :ping 注释保活
                # (注释行不会触发 EventSource 事件, 只保 TCP 连接不被中间层断开)。
                _idle_since += 1
                if _idle_since >= 25:
                    _idle_since = 0
                    yield ": ping\n\n"
                continue
            _idle_since = 0
            if ev is None:
                # Sentinel: tell frontend stream ended cleanly (avoid EventSource retry-loop).
                # 没有它, SSE 连接关闭会被 EventSource 当成异常 → 无限重连。
                _seq += 1
                _buffer.append((_seq, {"type": "stream_end", "ok": True}))
                if len(_buffer) > _SSE_BUFFER_LIMIT:
                    _buffer.pop(0)
                yield (
                    f"id: {_seq}\n"
                    "data: "
                    + json.dumps({"type": "stream_end", "ok": True}, ensure_ascii=False)
                    + "\n\n"
                )
                break
            _seq += 1
            _buffer.append((_seq, ev))
            if len(_buffer) > _SSE_BUFFER_LIMIT:
                _buffer.pop(0)
            yield f"id: {_seq}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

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


# Data endpoints (api_data_health, api_cache_refresh) moved to
# routers/data.py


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


# Health/readiness/metrics endpoints (healthz, readyz, metrics, _safe_check,
# _check_memory, _check_cache, _check_llm) moved to routers/system.py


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
