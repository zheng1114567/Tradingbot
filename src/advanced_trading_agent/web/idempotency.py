"""Idempotency-Key cache for POST endpoints.

POST endpoints can accept an `Idempotency-Key` header. A second request with
the same key + same body within TTL returns the cached response instead of
re-running the operation. Standard 24h TTL.

Uses a JSON file per (key, body) in $ATA_IDEMPOTENCY_DIR (default ./data/idempotency).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from threading import Lock

_LOCK = Lock()
_TTL_SECONDS = 24 * 3600


def _cache_dir() -> Path:
    """Resolve cache dir on every call so tests can monkeypatch ATA_IDEMPOTENCY_DIR."""
    d = Path(os.environ.get("ATA_IDEMPOTENCY_DIR", "./data/idempotency"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _digest(key: str, payload: dict) -> str:
    raw = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(f"{key}:{raw}".encode("utf-8")).hexdigest()


def get_cached(key: str | None, payload: dict) -> dict | None:
    """Return cached response if key seen before, else None.

    Caller pattern:
        if cached := get_cached(idempotency_key, payload_dict):
            return cached
        # ... do the work ...
        response = build_response(...)
        cache(idempotency_key, payload_dict, response)
        return response
    """
    if not key:
        return None
    digest = _digest(key, payload)
    path = _cache_dir() / f"{digest}.json"
    with _LOCK:
        if path.exists():
            age = time.time() - path.stat().st_mtime
            if age < _TTL_SECONDS:
                return json.loads(path.read_text(encoding="utf-8"))
            path.unlink(missing_ok=True)
    return None


def cache(key: str, payload: dict, response: dict) -> None:
    """Persist a response for the next call with the same (key, payload)."""
    if not key:
        return
    digest = _digest(key, payload)
    path = _cache_dir() / f"{digest}.json"
    with _LOCK:
        path.write_text(
            json.dumps(response, ensure_ascii=False, default=str),
            encoding="utf-8",
        )


def clear_expired() -> int:
    """Remove all expired cache entries. Returns count removed."""
    now = time.time()
    removed = 0
    with _LOCK:
        for path in _cache_dir().glob("*.json"):
            if now - path.stat().st_mtime > _TTL_SECONDS:
                path.unlink(missing_ok=True)
                removed += 1
    return removed
