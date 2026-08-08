"""反思审计 API — POST /api/v1/reflection/audit

模仿 Vibe-Research backend/reflection.py 设计, 但走钱盾的 LangGraph + Pydantic 栈。

入口: POST /api/v1/reflection/audit
- Body: {text: str (≤ 20000 chars), context?: dict, provider?, model?, api_key?}
- Rate limit: 走全局 _RATE_LIMITER, 路径已加入 _RT_PATHS → 自动归类 rt (15/min)
- 鉴权: 复用 ATA_WEB_AUTH_TOKEN (若有)
- 响应: {ok: True, data: ReflectionAuditEnvelope, meta: {...}}
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ...agents.reflection_audit import (
    ReflectionAuditError,
    ReflectionReport,
    run_reflection_audit,
)
from ..security import safe_error_message

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/reflection", tags=["reflection"])


# ── Request / Response 模型 ────────────────────────────────────────


class ReflectionAuditRequest(BaseModel):
    text: str = Field(
        ..., min_length=10, max_length=20000, description="要审计的分析文本"
    )
    context: dict[str, Any] | None = Field(
        default=None, description="可选上下文 (sector / ticker / date)"
    )
    provider: str | None = None
    model: str | None = None
    api_key: str | None = Field(
        default=None, description="per-request LLM key (不持久化)"
    )
    use_cache: bool = True


class ReflectionAuditEnvelope(BaseModel):
    """完整响应包 — 给前端带 meta"""

    report: ReflectionReport
    latency_ms: int
    truncated: bool
    cached: bool
    provider: str
    model: str
    chars_in: int


# ── 路由 ────────────────────────────────────────────────────────────


@router.post("/audit", response_model=None)
def audit(req: ReflectionAuditRequest, request: Request) -> dict[str, Any]:
    """对一段文本做反思审计 — 单次 LLM 调用, 输出严格 JSON schema.

    限流: 由全局中间件走 _RATE_LIMITER.is_limited_path / check 处理
    (路径 /api/v1/reflection/audit 已加入 web/security.py: _RT_PATHS,
    归类到 rt family, 默认 15/min/IP)。

    注: 返回的 dict 由全局 envelope 中间件自动包装 {ok, data, meta},
    这里不要再嵌套 ok/data/meta (会双重包装)。
    """
    try:
        report, meta = run_reflection_audit(
            text=req.text,
            context=req.context,
            provider=req.provider,
            model=req.model,
            api_key=req.api_key,
            use_cache=req.use_cache,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Invalid input: {e}") from e
    except ReflectionAuditError as e:
        logger.warning("reflection_audit failed: %s", e)
        raise HTTPException(
            status_code=502,
            detail=f"LLM 反思审计失败: {safe_error_message(e)}",
        ) from e
    except Exception as e:  # noqa: BLE001
        logger.exception("reflection_audit unexpected error: %s", e)
        raise HTTPException(
            status_code=500,
            detail=f"反思审计内部错误: {safe_error_message(e)}",
        ) from e

    envelope = ReflectionAuditEnvelope(
        report=report,
        latency_ms=meta["latency_ms"],
        truncated=meta["truncated"],
        cached=meta["cached"],
        provider=meta["provider"],
        model=meta["model"],
        chars_in=meta["chars_in"],
    )
    return envelope.model_dump()
