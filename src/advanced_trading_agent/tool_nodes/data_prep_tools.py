"""DataPrep React agent 的确定性采集工具 (白名单, 无 vendor 层).

设计约束 (spec 2026-08-06 §7): LLM 只能通过这些工具触发采集,
工具内部仍是确定性供应商链 (DataCoordinator / scanner / cache_readiness)。
LLM 直接调 vendor 层 (akshare/baostock/mootdx) = 违规, 由 registry 白名单拒绝。
"""

from __future__ import annotations

import logging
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
    """返回指定数据域的健康快照 (可用/降级/失败). 只读."""
    from ..data_agent import data_health

    try:
        report = data_health.build_daily_health_report()
    except Exception as exc:  # pragma: no cover - 防御
        logger.warning("check_data_health failed: %s", exc)
        return {"domain": domain, "status": "unknown", "detail": str(exc)}
    return report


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
        return {
            "status": "ok" if not getattr(report, "errors", None) else "degraded",
            "trade_date": td,
            "refreshed": list(getattr(report, "refreshed", []) or []),
            "errors": [str(e) for e in (getattr(report, "errors", None) or [])][:20],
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
