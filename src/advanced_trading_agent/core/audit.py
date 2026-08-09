"""Audit trail — structured event log woven through the analysis pipeline.

Each event has:
  - timestamp: ISO 8601 UTC
  - stage: which pipeline stage (data, market_agent, risk_check_1, roundtable, etc.)
  - level: info | warning | veto | error
  - message: human-readable one-liner
  - detail: optional structured payload (vendor used, record counts, veto reasons, etc.)
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def audit_event(
    stage: str,
    message: str,
    *,
    level: str = "info",
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "stage": stage,
        "level": level,
        "message": message,
        "detail": detail or {},
    }



def build_data_collection_summary(
    raw_payload: dict[str, Any],
    vendor_health: dict[str, Any],
    route_trace: list[dict[str, Any]],
) -> dict[str, Any]:
    """Summarize what data was collected and from which vendors."""
    categories: dict[str, dict[str, Any]] = {}

    category_map = {
        "daily": "日线行情",
        "capital_flow": "资金流向",
        "news": "新闻资讯",
        "sector": "板块数据",
        "factors": "因子数据",
        "risk_st": "ST风险",
        "risk_suspended": "停牌风险",
        "risk_delisting": "退市风险",
    }

    for key, label in category_map.items():
        if key == "sector":
            data = raw_payload.get("sector_context")
        elif key == "factors":
            data = raw_payload.get("factors")
            if data is None:
                categories[key] = {
                    "label": label,
                    "status": "computed",
                    "count": 0,
                    "vendor": "FactorCalculator",
                }
                continue
        elif key.startswith("risk_"):
            risk = raw_payload.get("risk", {})
            sub_key = {
                "risk_st": "st_status",
                "risk_suspended": "suspended",
                "risk_delisting": "delisting",
            }.get(key, key)
            data = risk.get(sub_key) if isinstance(risk, dict) else None
        else:
            data = raw_payload.get(key)
        if data is None:
            categories[key] = {
                "label": label,
                "status": "not_requested",
                "count": 0,
                "vendor": None,
            }
            continue

        if isinstance(data, dict) and "error" in data:
            categories[key] = {
                "label": label,
                "status": "error",
                "count": 0,
                "vendor": data.get("vendor"),
                "error": data.get("error"),
            }
            continue

        if isinstance(data, list):
            count = len(data)
        elif isinstance(data, dict):
            count = len(data)
        else:
            count = 1 if data else 0

        vendor = _find_vendor_for_method(route_trace, key)
        categories[key] = {
            "label": label,
            "status": "ok" if count > 0 else "empty",
            "count": count,
            "vendor": vendor,
        }

    with_data = sum(1 for c in categories.values() if c["status"] == "ok")
    computed = sum(1 for c in categories.values() if c["status"] == "computed")

    return {
        "categories": categories,
        "vendor_health": vendor_health,
        "total_categories": len(categories),
        "categories_with_data": with_data,
        "categories_computed": computed,
        "categories_failed": sum(
            1 for c in categories.values() if c["status"] == "error"
        ),
        "categories_empty": sum(
            1 for c in categories.values() if c["status"] == "empty"
        ),
    }



def _find_vendor_for_method(
    route_trace: list[dict[str, Any]], method: str
) -> str | None:
    for entry in route_trace:
        if entry.get("method") == method and entry.get("status") in {"ok", "success"}:
            return entry.get("vendor")
    return None



def _extract_impact(text: str) -> str:
    """Extract impact direction from agent answer text."""
    lowered = text.lower()
    if any(w in lowered for w in ["upgrade", "升级", "上调", "看多"]):
        return "UPGRADE"
    if any(w in lowered for w in ["downgrade", "降级", "下调", "看空"]):
        return "DOWNGRADE"
    return "NEUTRAL"
