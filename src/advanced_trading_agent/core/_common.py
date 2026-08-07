"""Shared helpers used across the project entry points.

Centralizes:

- :func:`setup_logging` — root logger init (called once at process start)
- :func:`compact_exception` — scrub API keys from exception text before logging
- :func:`get_llm` — lazy LLMClient construction with deepseek fallback
- Structured JSON logging with per-request id injection

History: these previously lived in ``advanced_trading_agent.cli._common``.
After the 2026-07-31 CLI removal they migrated to :mod:`.core._common` so
that :mod:`.cli_helpers` (which no longer has its own subpackage) can still
share them.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from ..config import config


# Per-request context variable for structured logging.
# Set by the request_id middleware in web/console.py on every HTTP request.
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default="-"
)


class RequestIdFilter(logging.Filter):
    """Inject ``request_id`` from :data:`request_id_var` into every log record.

    The middleware sets the contextvar per-request; this filter reads it so
    the JSON formatter can include it without thread-local hacks.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()  # type: ignore[attr-defined]
        return True


class JsonFormatter(logging.Formatter):
    """Emit one JSON object per log line.

    Fields: ``timestamp``, ``level``, ``logger``, ``message``, ``request_id``.
    Falls back to ``"-"`` when no request id is in context (e.g. background
    tasks, CLI invocations).
    """

    def format(self, record: logging.LogRecord) -> str:
        log_data = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        rid = getattr(record, "request_id", None)
        if rid and rid != "-":
            log_data["request_id"] = rid
        if record.exc_info and record.exc_info[0] is not None:
            log_data["exception"] = self.formatException(record.exc_info)
        return json.dumps(log_data, ensure_ascii=False, default=str)


_LOGGER_CONFIGURED = False


def setup_logging(*, json_format: bool = False) -> None:
    """Configure the root logger once.

    Writes to both stderr and ``results_dir/runtime.log``. Idempotent — safe
    to call from every entry point without duplicating handlers.

    Parameters
    ----------
    json_format:
        When *True*, use :class:`JsonFormatter` for structured JSON output.
        Defaults to *False* (human-readable format) for local development.
        Set via ``ATA_JSON_LOG=1`` environment variable or pass explicitly.
    """
    global _LOGGER_CONFIGURED
    if _LOGGER_CONFIGURED:
        return
    log_dir = Path(config.get("results_dir"))
    log_dir.mkdir(parents=True, exist_ok=True)

    # Allow env-var override so production deployments can flip JSON logs
    # without code changes.
    use_json = json_format or os.environ.get("ATA_JSON_LOG", "").strip() in (
        "1",
        "true",
        "yes",
    )

    request_id_filter = RequestIdFilter()

    if use_json:
        fmt = JsonFormatter()
    else:
        fmt = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s [%(request_id)s]: %(message)s"
        )

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(fmt)
    stream_handler.addFilter(request_id_filter)

    file_handler = logging.FileHandler(log_dir / "runtime.log", encoding="utf-8")
    file_handler.setFormatter(fmt)
    file_handler.addFilter(request_id_filter)

    logging.basicConfig(
        level=logging.INFO,
        handlers=[stream_handler, file_handler],
    )
    _LOGGER_CONFIGURED = True


# Subset of well-known LLM key env vars; see also :data:`llm.provider_registry`.
_LLM_KEY_ENV_VARS = (
    "DASHSCOPE_API_KEY",
    "QWEN_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENAI_API_KEY",
    "KIMI_API_KEY",
    "MOONSHOT_API_KEY",
    "GLM_API_KEY",
    "ZHIPU_API_KEY",
    "ANTHROPIC_API_KEY",
)


def compact_exception(exc: Exception, *, max_length: int = 1000) -> str:
    """Return an audit-friendly exception string without leaking configured secrets.

    Replaces every configured LLM API key with ``***`` so error reports and
    audit logs are safe to share with the operations team.
    """
    text = f"{type(exc).__name__}: {exc}"
    for key in _LLM_KEY_ENV_VARS:
        secret = os.environ.get(key)
        if secret:
            text = text.replace(secret, "***")
    if len(text) > max_length:
        return text[: max_length - 3] + "..."
    return text


def get_llm():
    """Get or create LLM client, trying configured provider then deepseek.

    The deepseek fallback matches the legacy behavior of ``main._get_llm``:
    if the configured provider cannot be constructed (e.g. missing key),
    try deepseek before giving up.
    """
    from ..llm.client import create_llm

    try:
        return create_llm()
    except Exception:
        return create_llm(provider="deepseek")
