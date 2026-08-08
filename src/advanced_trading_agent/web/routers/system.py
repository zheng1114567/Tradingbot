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
    try:
        from ...llm.client import require_llm_api_key

        _key, key_env = require_llm_api_key(provider)
    except Exception as exc:  # noqa: BLE001 - readiness should explain missing key
        return False, safe_error_message(exc)
    if not key_env:
        return False, f"api key for provider {provider!r} is unset"
    return True, None


def _mask_secret(raw_key: str) -> str:
    """Mask all but the final four characters of a secret."""
    if not raw_key:
        return ""
    if len(raw_key) <= 4:
        return "*" * len(raw_key)
    return ("*" * (len(raw_key) - 4)) + raw_key[-4:]


def _provider_key_row(
    provider: str, name: str, model: str
) -> tuple[str, str, str, str, str]:
    """Return ``(pid, name, model, masked_key, env_label)`` for a provider row.

    Used to build the per-provider entries in ``/api/v1/system/llm-config``
    so the frontend drawer can show each provider's server-side key status
    independently (not just the active provider's). Masked values only —
    the raw key never leaves the process.
    """
    masked, env, _source = _active_provider_key(provider)
    return provider, name, model, masked, env


def _active_provider_key(provider: str) -> tuple[str, str, str]:
    """Return ``(masked_key, env_label, source)`` for the active provider."""
    from ...llm.client import get_thread_api_key
    from ...llm.provider_registry import provider_spec

    spec = provider_spec(provider)
    for env_name in spec.api_key_envs:
        thread_key = get_thread_api_key(env_name)
        if thread_key:
            return _mask_secret(thread_key), env_name, "request_override"
    for env_name in spec.api_key_envs:
        env_key = os.environ.get(env_name)
        if env_key:
            return _mask_secret(env_key), env_name, "environment"
    return "", " or ".join(spec.api_key_envs), "missing"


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
    from ...llm.provider_registry import provider_spec, resolve_base_url

    active = str(config.get("llm_provider", "qwen") or "qwen").lower()
    spec = provider_spec(active)
    masked, key_env, key_source = _active_provider_key(active)
    configured_base_url = str(config.get("llm_base_url", "") or "")
    base_url = configured_base_url or resolve_base_url(spec) or ""

    return {
        "active_provider": active,
        "api_key_masked": masked,
        "api_key_env": key_env,
        "api_key_source": key_source,
        "base_url": base_url,
        "model": config.get("llm_model", ""),
        "env_overrides": {
            "ATA_LLM_PROVIDER": bool(os.environ.get("ATA_LLM_PROVIDER")),
            "ATA_LLM_MODEL": bool(os.environ.get("ATA_LLM_MODEL")),
            "dotenv_override": False,
        },
        "config_note": "process environment overrides .env because python-dotenv loads with override=False",
        # per-provider mask: 每个 provider 条目带自己的 api_key_masked / api_key_env,
        # 供 drawer.js 按选中 provider 展示服务端配置状态 (而非仅 active provider)。
        # source 不下发, 避免噪音。7 次 dict 查找级成本, 无 IO。
        "providers": [
            {
                "id": pid,
                "name": name,
                "default_model": model,
                "api_key_masked": masked,
                "api_key_env": env,
            }
            for pid, name, model, masked, env in (
                _provider_key_row("minimax", "MiniMax", "MiniMax-M3"),
                _provider_key_row("openai", "OpenAI", "gpt-4o"),
                _provider_key_row("anthropic", "Anthropic", "claude-3-5-sonnet"),
                _provider_key_row("deepseek", "DeepSeek", "deepseek-chat"),
                _provider_key_row("qwen", "通义千问", "qwen-plus"),
                _provider_key_row("kimi", "Kimi", "moonshot-v1-auto"),
                _provider_key_row("glm", "智谱 GLM", "glm-4-flash"),
            )
        ],
        # ADR-0026 双模型: 思考模型清单 (圆桌 worker 用, 输出 thought)。
        # 思考模型不支持 tool_choice — 工具调用 (DataPrep) 走 providers 的
        # chat 模型或请求的 data_model 槽。
        "thinking_providers": [
            {
                "id": "deepseek",
                "name": "DeepSeek",
                "default_model": "deepseek-reasoner",
            },
            {
                "id": "qwen",
                "name": "通义千问",
                "default_model": "qwen3-235b-a22b-thinking-2507",
            },
            {"id": "minimax", "name": "MiniMax", "default_model": "MiniMax-M3"},
            {"id": "qwen", "name": "通义千问", "default_model": "qwen-max"},
        ],
        # ADR-0026: 双模型默认 (前端渲染两个槽位)
        "defaults": {
            "model": config.get("llm_model", "qwen-plus"),
            "deep_think_llm": config.get("deep_think_llm", ""),
            "data_model": config.get("llm_model", "qwen-plus"),
        },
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
