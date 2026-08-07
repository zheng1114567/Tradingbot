"""Memory API routes — ``/api/v1/memory/*``.

W5a 拆分 (2026-08-04): 从 web/console.py 抽出最少依赖的内存路由, 建立
``web/routers/`` 包模式。2026-08-07 起 data/scan/system 也拆入 ``web/routers/``;
roundtable SSE (``/api/v1/roundtable/stream``) 留在 console.py。
"""

from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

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
