"""Memory API routes — ``/api/v1/memory/*``.

W5a 拆分 (2026-08-04): 从 web/console.py 抽出最少依赖的内存路由, 建立
``web/routers/`` 包模式。2026-08-07 起 data/scan/system 也拆入 ``web/routers/``;
roundtable SSE (``/api/v1/roundtable/stream``) 留在 console.py。
"""

from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from ..errors import APIError, ErrorCode

router = APIRouter(prefix="/api/v1/memory", tags=["memory"])


@router.get("/decisions")
async def api_memory_decisions(limit: int = Query(50, ge=1, le=500)):
    """Return recent trading decisions stored in the memory agent."""
    from ...agents.memory_agent import MemoryStore

    entries = list(reversed(MemoryStore().load_entries()[-limit:]))
    return JSONResponse(content={"items": entries, "count": len(entries)})


@router.get("/conversations")
async def api_memory_conversations():
    """Return conversation groups for the history drawer."""
    from ...agents.memory_agent import MemoryStore

    return JSONResponse(content={"items": MemoryStore().list_conversations()})


@router.get("/summaries")
async def api_memory_summaries():
    """Return generated memory summaries."""
    from ...agents.memory_summarizer import list_summaries

    items = list_summaries()
    return JSONResponse(content={"items": items, "count": len(items)})


@router.post("/summarize")
async def api_memory_summarize(
    max_groups: int = Query(10, ge=1, le=50),
    use_llm: bool = Query(
        True,
        description="True requires configured LLM; false writes deterministic summary.",
    ),
):
    """Generate full-text memory summaries and append them to memory JSONL.

    默认要求 LLM: 如果没有 API key / LLM 调用失败, 直接返回错误, 不静默
    降级为 deterministic summary。CI / smoke 如需离线路径, 必须显式传
    ``use_llm=false``。
    """
    from ...agents.memory_summarizer import MemorySummaryLLMError, summarize_recent

    llm = None
    provider = None
    if use_llm:
        try:
            from ...config import config
            from ...llm.client import LLMClient, MissingAPIKeyError, require_llm_api_key

            provider = str(config.get("llm_provider", "qwen") or "qwen")
            require_llm_api_key(provider)
            llm = LLMClient(provider=provider)
        except MissingAPIKeyError as exc:
            raise APIError(
                ErrorCode.E_SERVICE_UNAVAILABLE,
                f"LLM 未配置, 无法生成记忆全文总结: {exc}",
                status=503,
                details={"provider": provider},
            ) from exc

    try:
        items = summarize_recent(llm, max_groups=max_groups, require_llm=use_llm)
    except MemorySummaryLLMError as exc:
        raise APIError(
            ErrorCode.E_SERVICE_UNAVAILABLE,
            f"LLM 记忆总结失败: {exc}",
            status=503,
            details={"provider": provider},
        ) from exc
    return JSONResponse(
        content={
            "items": items,
            "count": len(items),
            "used_llm": bool(use_llm),
        }
    )


@router.delete("/clear")
async def api_memory_clear(kinds: str | None = None):
    """Clear memory rows, optionally filtered by kind.

    Query params:
        kinds: comma-separated list of kinds to clear, e.g. "decision,decision_event".
               Omit to clear ALL memory rows (conversation + decision + decision_event).

    Returns:
        {"removed": int, "kept": int, "per_kind": {kind: count, ...}}
    """
    from ...agents.memory_agent import MemoryStore

    store = MemoryStore()
    kind_list = [k.strip() for k in (kinds or "").split(",") if k.strip()] or None
    summary = store.clear_all(kind_list)
    return JSONResponse(content=summary)
