"""Shared helpers used by the business entry points in :mod:`.cli_helpers`.

Centralizes:

- :func:`setup_logging` — root logger init (called once at process start)
- :func:`compact_exception` — scrub API keys from exception text before logging
- :func:`get_llm` — lazy LLMClient construction with deepseek fallback

History: these previously lived in ``advanced_trading_agent.cli._common``.
After the 2026-07-31 CLI removal they migrated to :mod:`.core._common` so
that :mod:`.cli_helpers` (which no longer has its own subpackage) can still
share them.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from ..config import config


_LOGGER_CONFIGURED = False


def setup_logging() -> None:
    """Configure the root logger once.

    Writes to both stderr and ``results_dir/runtime.log``. Idempotent — safe
    to call from every entry point without duplicating handlers.
    """
    global _LOGGER_CONFIGURED
    if _LOGGER_CONFIGURED:
        return
    log_dir = Path(config.get("results_dir"))
    log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(log_dir / "runtime.log", encoding="utf-8"),
        ],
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
