"""Envelope summary helpers (ADR-0030/0031 T8).

扫描缓存根目录下 ``*.meta.json`` sidecar，统计 proxy / legacy / last_ingested_at
等指标，供 ``/api/v1/data/health`` 暴露。

不做网络请求，纯文件扫描；与 live cache 写入并行不阻塞。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import config

logger = logging.getLogger(__name__)

ENVELOPE_LEGACY_VERSIONS = {"legacy"}


def _cache_roots() -> list[Path]:
    """两个缓存根目录并存：results/local_cache 与 data/cache。"""
    out: list[Path] = []
    for key in ("results_dir", "data_cache_dir"):
        base = config.get(key)
        if not base:
            continue
        p = Path(base).expanduser()
        if key == "results_dir":
            p = p / "local_cache"
        if p.exists():
            out.append(p)
    # 兼容老路径 (config 没设置时)
    default_results = Path("data/results/local_cache")
    if default_results.exists() and default_results not in out:
        out.append(default_results)
    return out


def _scan_envelopes(roots: list[Path]) -> dict[str, Any]:
    """扫描所有 .meta.json sidecar。"""
    is_proxy_count = 0
    legacy_count = 0
    envelope_v1_count = 0
    last_ingested: datetime | None = None
    proxy_items: list[dict[str, Any]] = []
    legacy_items: list[dict[str, Any]] = []

    for root in roots:
        if not root.exists():
            continue
        for sidecar in root.rglob("*.meta.json"):
            try:
                with sidecar.open("r", encoding="utf-8") as f:
                    meta = json.load(f)
            except (json.JSONDecodeError, UnicodeDecodeError, OSError):
                continue
            ev = str(meta.get("envelope_version") or "")
            if ev in ENVELOPE_LEGACY_VERSIONS:
                legacy_count += 1
                if len(legacy_items) < 20:
                    legacy_items.append({
                        "file": str(sidecar.relative_to(sidecar.parent.parent)) if False else sidecar.name,
                        "as_of_date": meta.get("as_of_date") or "",
                        "source": meta.get("source") or "",
                    })
            elif ev == "v1":
                envelope_v1_count += 1

            if meta.get("is_proxy"):
                is_proxy_count += 1
                if len(proxy_items) < 20:
                    proxy_items.append({
                        "file": sidecar.name,
                        "proxy_reason": meta.get("proxy_reason") or "",
                        "method": meta.get("method") or "",
                    })

            ingested = meta.get("ingested_at")
            if isinstance(ingested, str) and ingested:
                try:
                    dt = datetime.fromisoformat(ingested)
                    if last_ingested is None or dt > last_ingested:
                        last_ingested = dt
                except ValueError:
                    pass

    return {
        "is_proxy_count": is_proxy_count,
        "legacy_unknown_count": legacy_count,
        "envelope_v1_count": envelope_v1_count,
        "last_ingested_at": last_ingested.isoformat() if last_ingested else None,
        "proxy_items": proxy_items,
        "legacy_items": legacy_items,
        "cache_roots_scanned": [str(r) for r in roots],
    }


def compute_envelope_summary() -> dict[str, Any]:
    """扫描缓存，返回 envelope summary dict。"""
    roots = _cache_roots()
    return _scan_envelopes(roots)


__all__ = ["compute_envelope_summary"]