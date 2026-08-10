"""Scan API routes — ``/api/v1/scan/*``.

Split from web/console.py (2026-08-07). Live market scan streaming endpoint.
"""

from __future__ import annotations

import asyncio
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
        # 用户主动打开扫描流时，不应被 stale/missing cache 卡死；
        # 让 vendor_router 先读 local_cache，miss 后实时抓取并回填。
        cache_only=False,
        auto_refresh_cache=False,
    )

    # 用 asyncio 超时包装同步 generator, 防止 baostock 死连接导致
    # 线程池永久阻塞 (WinError 10054 死循环场景).
    SCAN_STREAM_TIMEOUT_S = 30.0

    # Python 3.11 已知坑: asyncio.to_thread(next, gen) 里生成器抛 StopIteration
    # 时, wait_for 取消的 Future 链会报
    #   TypeError: StopIteration interacts badly with generators
    # 修复: 用哨兵包装, 把 StopIteration 转成普通返回值, 不走 Future 异常链.
    _STOP = object()

    async def event_stream():
        try:
            # 同步 generator 跑在线程池中; 用 timeout 防止 baostock
            # 死连接时 scanner.scan_streaming() 无限阻塞.
            gen = iter(scanner.scan_streaming(trade_date=trade_date, top_n=top_n))

            def _safe_next():
                try:
                    return next(gen)
                except StopIteration:
                    return _STOP

            while True:
                try:
                    event = await asyncio.wait_for(
                        asyncio.to_thread(_safe_next), timeout=SCAN_STREAM_TIMEOUT_S
                    )
                except asyncio.TimeoutError:
                    logger.warning(
                        "scan stream timed out after %ss", SCAN_STREAM_TIMEOUT_S
                    )
                    error_event = {
                        "event": "error",
                        "message": f"扫描超时 ({SCAN_STREAM_TIMEOUT_S}s), 可能数据源不可用",
                    }
                    yield f"data: {json.dumps(error_event, ensure_ascii=False)}\n\n"
                    break
                if event is _STOP:
                    break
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
