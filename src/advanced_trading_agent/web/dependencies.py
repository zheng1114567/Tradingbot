"""Shared dependencies for web routers.

Extracted from console.py during router refactoring (2026-08-07).
Contains helper functions and utilities used by multiple routers.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from fastapi.responses import JSONResponse

# Regex for strict YYYY-MM-DD date validation
_DATE_ISO_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")


def _normalize_iso_trade_date(value: Any) -> str | None:
    """Return a strict YYYY-MM-DD date, or None for invalid user input."""
    raw = str(value or "").strip()
    if not _DATE_ISO_RE.fullmatch(raw):
        return None
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        return None


def _invalid_trade_date_response() -> JSONResponse:
    return JSONResponse(
        content={
            "type": "error",
            "error": "invalid_trade_date",
            "detail": "trade_date must be a valid YYYY-MM-DD date.",
        },
        status_code=400,
    )
