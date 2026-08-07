"""DataPrep React agent 的确定性采集工具 (白名单, 无 vendor 层).

设计约束 (spec 2026-08-06 §7): LLM 只能通过这些工具触发采集,
工具内部仍是确定性供应商链 (DataCoordinator / scanner / cache_readiness)。
LLM 直接调 vendor 层 (akshare/baostock/mootdx) = 违规, 由 registry 白名单拒绝。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def check_cache_readiness(trade_date: str = "") -> dict[str, Any]:
    """返回本地缓存就绪快照 (status/score/items/remediation). 只读, 不采集."""
    from ..data_agent import cache_readiness

    td = trade_date or _today_iso()
    try:
        return cache_readiness.build_local_cache_readiness(td)
    except Exception as exc:  # pragma: no cover - 防御
        logger.warning("check_cache_readiness failed: %s", exc)
        return {
            "status": "unknown",
            "score": 0,
            "items": [],
            "remediation": [f"readiness 检查失败: {exc}"],
        }


def check_data_health(domain: str = "") -> dict[str, Any]:
    """返回指定数据域的健康快照 (可用/降级/失败). 只读.

    ``build_daily_health_report`` 需要日线 records; 这里从本地缓存 manifest
    读取当日线记录 (不触发任何 vendor 网络调用), 无缓存时返回
    ``unavailable`` 快照。``domain`` 可过滤到指定 ticker 子串, 空值 = 全局日线。
    """
    from ..data_agent import data_health
    from ..data_agent.cache_manifest import CacheManifest
    from ..data_agent.local_cache import LocalCache

    domain_key = (domain or "").strip().lower()
    try:
        manifest = CacheManifest(LocalCache().cache_dir)
        records: list[dict[str, Any]] = []
        for entry in manifest.entries.values():
            if entry.kind != "daily":
                continue
            if domain_key and domain_key not in entry.ticker.lower():
                continue
            path = Path(entry.path)
            if not path.is_file():
                continue
            rows = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(rows, list):
                records.extend(rows)
            elif isinstance(rows, dict):
                records.extend(rows.get("records") or rows.get("data") or [])
            if records:
                break
        report = data_health.build_daily_health_report(
            records, cache_entry={"domain": domain_key or "daily"}
        )
        report["domain"] = domain_key or "daily"
        return report
    except Exception as exc:  # pragma: no cover - 防御
        logger.warning("check_data_health failed: %s", exc)
        return {
            "domain": domain_key or "daily",
            "status": "unknown",
            "detail": str(exc),
        }


def trigger_data_collection(
    trade_date: str = "", domains: str = "", **_kwargs: Any
) -> dict[str, Any]:
    """触发确定性采集 (DataCoordinator.refresh), 返回采集报告.

    进度条由 console 层的日志桥 (`_stream_build_cache_progress`) 转发,
    工具本身只负责触发并返回结果。
    """
    from ..data_agent.data_coordinator import DataCoordinator

    td = trade_date or _today_iso()
    try:
        coord = DataCoordinator()
        report = coord.refresh(trade_date=td)
        errors_raw = getattr(report, "errors", None)
        return {
            "status": "ok" if not getattr(report, "errors", None) else "degraded",
            "trade_date": td,
            # RefreshReport.refreshed 是 bool; 旧代码 list(bool) 抛
            # 'bool' object is not iterable, 这里显式转 bool。
            "refreshed": bool(getattr(report, "refreshed", False)),
            # RefreshReport 无 errors 字段; 防御: 非 list/tuple (如 bool) 一律按空。
            "errors": [
                str(e)
                for e in (errors_raw if isinstance(errors_raw, (list, tuple)) else [])
            ][:20],
            "detail": str(report),
        }
    except Exception as exc:  # pragma: no cover - 防御
        logger.warning("trigger_data_collection failed: %s", exc)
        return {"status": "failed", "trade_date": td, "detail": str(exc)}


def get_coverage_report(trade_date: str = "") -> dict[str, Any]:
    """汇总覆盖/缺口 (readiness + health), 供 LLM 写报告用. 只读."""
    readiness = check_cache_readiness(trade_date)
    health = check_data_health()
    return {
        "trade_date": trade_date or _today_iso(),
        "readiness": readiness,
        "health": health,
        "coverage_score": readiness.get("score", 0),
        "gaps": [
            item.get("id")
            for item in (readiness.get("items") or [])
            if item.get("status") in ("missing", "warn")
        ],
    }


def _today_iso() -> str:
    from datetime import date

    return date.today().isoformat()
