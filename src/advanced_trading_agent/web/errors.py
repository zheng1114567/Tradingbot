"""统一错误码体系 (Layer 0.5, 2026-07-31).

Why a new module
----------------
旧的 console.py 同时混用 ``JSONResponse({"detail": "..."})`` (FastAPI 默认) 和
``JSONResponse({"type": "error", "message": "..."})`` (前端 SSE 协议) 两种
错误体；不同端点不一致，客户端要做两套解析。Layer 0.5 统一为
``{ok: false, error: {code, message, details}, meta}`` 后, 业务方只要
写 ``raise APIError(ErrorCode.E_FOO, "msg", status=400)`` 即可。

错误码到 HTTP status 的映射在 :mod:`web.console` 的 envelope 中间件
里维护, 这里只定义错误码字符串和业务异常 + FastAPI exception handler。
"""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


class ErrorCode:
    """错误码常量集合.

    新增端点时直接引用, 不要在调用处硬编码字符串, 便于 grep。
    """

    # 鉴权 / 限流
    E_AUTH_MISSING = "E_AUTH_MISSING"
    E_AUTH_INVALID = "E_AUTH_INVALID"
    E_RATE_LIMITED = "E_RATE_LIMITED"

    # 入参 / 资源
    E_VALIDATION = "E_VALIDATION"
    E_NOT_FOUND = "E_NOT_FOUND"

    # 风控
    E_RISK_HARD_VETO = "E_RISK_HARD_VETO"
    E_RISK_SOFT_VETO = "E_RISK_SOFT_VETO"

    # LLM
    E_LLM_TIMEOUT = "E_LLM_TIMEOUT"
    E_LLM_CIRCUIT_OPEN = "E_LLM_CIRCUIT_OPEN"

    # 数据
    E_DATA_INSUFFICIENT = "E_DATA_INSUFFICIENT"

    # 幂等
    E_IDEMPOTENT_REPLAY = "E_IDEMPOTENT_REPLAY"

    # 系统
    E_INTERNAL = "E_INTERNAL"
    E_SERVICE_UNAVAILABLE = "E_SERVICE_UNAVAILABLE"


class APIError(Exception):
    """业务异常 — envelope middleware 会自动捕获并包装成 {ok: false, ...}.

    使用方式::

        from .errors import APIError, ErrorCode

        if not code:
            raise APIError(ErrorCode.E_VALIDATION, "code is required", status=400)
    """

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}
        super().__init__(message)


async def api_error_handler(request: Request, exc: APIError) -> JSONResponse:
    """FastAPI 异常 handler — 转换 APIError 为中间 JSONResponse.

    envelope 中间件会读 ``_error_code`` 字段, 把 status_code 和
    ``_error_code`` / ``_error_details`` 翻译成统一 envelope。
    """
    return JSONResponse(
        status_code=exc.status,
        content={
            "detail": exc.message,
            "_error_code": exc.code,
            "_error_details": exc.details,
        },
    )


# Stable status → error code mapping used by envelope middleware.
_STATUS_TO_CODE: dict[int, str] = {
    400: ErrorCode.E_VALIDATION,
    401: ErrorCode.E_AUTH_MISSING,
    403: ErrorCode.E_AUTH_INVALID,
    404: ErrorCode.E_NOT_FOUND,
    422: ErrorCode.E_VALIDATION,
    429: ErrorCode.E_RATE_LIMITED,
    500: ErrorCode.E_INTERNAL,
    503: ErrorCode.E_SERVICE_UNAVAILABLE,
    504: ErrorCode.E_LLM_TIMEOUT,
}


def status_to_error_code(status: int) -> str:
    """Map an HTTP status code to a stable ErrorCode string."""
    return _STATUS_TO_CODE.get(status, f"E_HTTP_{status}")
