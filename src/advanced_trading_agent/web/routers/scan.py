"""Scan API routes — ``/api/v1/scan/*``.

Split from web/console.py (2026-08-07). Live market scan streaming endpoint.
"""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

router = APIRouter(prefix="/api/v1/scan", tags=["scan"])
logger = logging.getLogger(__name__)


@router.get("/stream")
async def api_scan_stream(
    trade_date: str | None = Query(None),
    top_n: int = Query(10, ge=1, le=200),
    top_sectors: int = Query(5, ge=1, le=20),
):
    """SSE stream of live market scan progress and results.

    Each event is a ``data: {json}\\n\\n`` frame. The generator yields
    lifecycle events: ``start`` → sector/ticker progress → ``end`` /
    ``stream_close``.
    """
    from ...data_agent.scanner import MarketScanner

    scanner = MarketScanner(
        top_sectors=top_sectors,
        top_n=top_n,
        cache_only=True,
        auto_refresh_cache=False,
    )

    def event_stream():
        try:
            for event in scanner.scan_streaming(trade_date=trade_date, top_n=top_n):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except Exception as exc:
            logger.error("scan stream failed: %s", exc)
            error_event = {"event": "error", "message": str(exc)}
            yield f"data: {json.dumps(error_event, ensure_ascii=False)}\n\n"
        finally:
            close_event = {"event": "stream_close"}
            yield f"data: {json.dumps(close_event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
