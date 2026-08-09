"""Envelope-aware cache write helpers (ADR-0030 / ADR-0031 / Sprint 0 T4).

提供 ``write_with_envelope()``：把 records 写到 cache 时同步生成 ``.meta.json``
sidecar，列出 ``envelope_version=v1`` / raw_hash / source / is_proxy /
proxy_reason。proxy 数据文件名加 ``_proxy_`` 后缀，与真数据隔离。

不侵入既有 build_cache / local_cache 写盘逻辑；调用方按需接入。
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

from .envelope import ENVELOPE_VERSION, DataEnvelope


def _stable_payload_bytes(payload: Any) -> bytes:
    try:
        return json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    except TypeError:
        return repr(payload).encode("utf-8")


def _compute_raw_hash(payload: Any) -> str:
    return hashlib.sha256(_stable_payload_bytes(payload)).hexdigest()


def proxy_filename(path: str | Path) -> str:
    """返回 proxy 文件名：``northbound_top10_2026-08-10.json`` →
    ``northbound_top10_2026-08-10_proxy.json``。

    已有 ``_proxy_`` 时返回原路径（幂等）。
    """
    import re
    p = Path(path)
    name = p.name
    suffix = "".join(p.suffixes)  # .json
    stem = name[: -len(suffix)] if suffix else name
    # 严格判定：尾部 + 日期/版本前才认为是已标记
    if re.search(r"_proxy(_\d{4}-\d{2}-\d{2})?$", stem):
        return str(p)
    return str(p.with_name(f"{stem}_proxy{suffix}"))


def _coerce_date_str(v: Any) -> str:
    if isinstance(v, date) and not isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, datetime):
        return v.date().isoformat()
    return str(v)[:10]


def write_with_envelope(
    *,
    path: str | Path,
    records: Iterable[dict[str, Any]] | dict[str, Any],
    method: str,
    source: str,
    source_endpoint: str,
    upstream_family: str,
    as_of_date: Any,
    available_at: Any = None,
    event_time: Any = None,
    ingested_at: datetime | None = None,
    vendor_version: str | None = None,
    is_proxy: bool = False,
    proxy_reason: str = "",
    atomic: bool = True,
) -> tuple[Path, Path]:
    """写 cache 主文件 + .meta.json sidecar。

    Returns: ``(main_path, meta_path)``.
    - is_proxy=True → 主文件名自动加 ``_proxy`` 后缀。
    - sidecar 必带 ``envelope_version="v1"``。
    """
    path = Path(path)
    if is_proxy:
        path = Path(proxy_filename(path))

    payload: Any
    if isinstance(records, dict):
        payload = records
    else:
        payload = list(records)

    if atomic:
        from ..core.atomic_write import atomic_write_text

        atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    raw_hash = _compute_raw_hash(payload)
    meta = {
        "envelope_version": ENVELOPE_VERSION,
        "method": method,
        "source": source,
        "source_endpoint": source_endpoint,
        "upstream_family": upstream_family,
        "as_of_date": _coerce_date_str(as_of_date),
        "available_at": available_at.isoformat() if isinstance(available_at, datetime) else available_at,
        "event_time": event_time.isoformat() if isinstance(event_time, datetime) else event_time,
        "ingested_at": (ingested_at or datetime.now()).isoformat(),
        "vendor_version": vendor_version,
        "is_proxy": is_proxy,
        "proxy_reason": proxy_reason,
        "raw_hash": raw_hash,
        "record_count": len(payload) if isinstance(payload, list) else None,
    }
    meta_path = path.with_suffix(path.suffix + ".meta.json")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return path, meta_path


__all__ = ["write_with_envelope", "proxy_filename"]