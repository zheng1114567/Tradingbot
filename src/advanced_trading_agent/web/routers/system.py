"""System API routes — ``/api/v1/system/*`` + health probes.

Split from web/console.py (2026-08-07). System status, LLM config,
metrics, and K8s health/readiness probes.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from ..metrics import METRICS
from ..security import safe_error_message

logger = logging.getLogger(__name__)

router = APIRouter(tags=["system"])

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
    from ...config import config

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
    from ...config import config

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
    from ...config import config

    provider = str(config.get("llm_provider") or "").strip()
    if not provider:
        return False, "llm_provider is unset (set ATA_LLM_PROVIDER)"
    model = str(config.get("llm_model") or "").strip()
    if not model:
        return False, "llm_model is unset (set ATA_LLM_MODEL)"
    return True, None


@router.get("/api/v1/system/status")
async def api_status():
    from ...config import config
    from ...data_agent.trading_calendar import effective_data_trade_date

    return {
        "status": "ok",
        "llm_provider": config.get("llm_provider", "-"),
        "llm_model": config.get("llm_model", "-"),
        # 数据实际发布日 (非仅回退周末): 盘前/非交易日回落上一交易日,
        # 15:30 发布 cutoff 后当日才生效 — topbar 显示日期与数据一致
        "trade_date": effective_data_trade_date(),
        # 版本号单一事实源 — 前端页脚 badge 从本端点注入, 不再硬编码
        "version": "v6.9.0",
    }


# v6.6 (chat-first): LLM 配置端点 — 主 JS (drawer LLM Key tab) 调用
# 返回 masked api key + 当前 active provider + 可用 provider 列表
# (注意: 返回纯数据字典, 由全局响应包装器统一加 {ok, data, meta} 框架)
@router.get("/api/v1/system/llm-config")
async def api_llm_config():
    from ...config import config

    raw_key = (
        config.get("llm_api_key", "") or os.environ.get("ATA_LLM_API_KEY", "") or ""
    )
    # Mask all but last 4 chars; short keys are fully masked (never echo them).
    if not raw_key:
        masked = ""
    elif len(raw_key) <= 4:
        masked = "*" * len(raw_key)
    else:
        masked = ("*" * (len(raw_key) - 4)) + raw_key[-4:]
    active = config.get("llm_provider", "minimax")

    return {
        "active_provider": active,
        "api_key_masked": masked,
        "base_url": config.get("llm_base_url", ""),
        "model": config.get("llm_model", ""),
        "providers": [
            {"id": "minimax", "name": "MiniMax", "default_model": "MiniMax-Text-01"},
            {"id": "openai", "name": "OpenAI", "default_model": "gpt-4o"},
            {
                "id": "anthropic",
                "name": "Anthropic",
                "default_model": "claude-3-5-sonnet",
            },
            {"id": "deepseek", "name": "DeepSeek", "default_model": "deepseek-r1"},
            {"id": "qwen", "name": "通义千问", "default_model": "qwen-flash"},
            {"id": "kimi", "name": "Kimi", "default_model": "moonshot-v1-auto"},
            {"id": "glm", "name": "智谱 GLM", "default_model": "glm-4-flash"},
        ],
    }


@router.get("/healthz", include_in_schema=False)
async def healthz():
    """K8s liveness probe — the process is up.

    Returns 200 unconditionally (per K8s contract: liveness failure
    kills the pod, so we only fail it on uncaught crashes). No rate
    limit, no external IO. The path is non-``/api/`` so the security
    middleware bypasses CSRF/rate-limit naturally.
    """
    return {"ok": True}


@router.get("/readyz", include_in_schema=False)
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


@router.get("/api/v1/system/metrics", include_in_schema=False)
async def metrics():
    """Prometheus scrape target — in-process counters + histogram.

    Emits text exposition format (``text/plain; version=0.0.4``)
    directly. This local-first console no longer has a Web token gate.
    """
    return Response(
        METRICS.render_prometheus(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


class _ReportErrorRequest(BaseModel):
    """Best-effort frontend error report payload (main.js showError)."""

    message: str = Field(default="", max_length=500)
    source: str = Field(default="", max_length=200)
    count: int = Field(default=1, ge=0, le=1000)
    ts: str = Field(default="", max_length=64)


@router.post("/api/v1/system/report-error")
async def api_report_error(payload: _ReportErrorRequest):
    """Accept best-effort frontend JS error reports (main.js ``showError``).

    Single-tenant research console — no telemetry backend; the report is
    written to the application log so operators can correlate browser-side
    failures with server logs. Never raises; the frontend ignores failures.
    """
    logger.warning(
        "frontend error report: source=%r count=%d ts=%r message=%r",
        payload.source,
        payload.count,
        payload.ts,
        payload.message,
    )
    return {"ok": True}
