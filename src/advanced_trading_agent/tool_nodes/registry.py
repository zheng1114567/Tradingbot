"""LangGraph tool whitelist for agent ReAct execution.

2026-08-08: 幽灵 agent 清理后只剩 data_prep 活跃 (web 数据准备链路)。
market/event/analysis/backtest/hot_money/policy/unlock/risk/system 白名单
对应 specs key 已删 — 保留注册表机制供 data_prep 使用。
"""

from __future__ import annotations

from typing import Any

from .data_prep_tools import (
    check_cache_readiness,
    check_data_health,
    get_coverage_report,
    trigger_data_collection,
)


_TOOLS_BY_NAME: dict[str, Any] = {
    "check_cache_readiness": check_cache_readiness,
    "check_data_health": check_data_health,
    "trigger_data_collection": trigger_data_collection,
    "get_coverage_report": get_coverage_report,
}


AGENT_TOOL_NAMES: dict[str, tuple[str, ...]] = {
    "data_prep": (
        "check_cache_readiness",
        "check_data_health",
        "trigger_data_collection",
        "get_coverage_report",
    ),
}


def get_agent_tools(agent_key: str) -> list[Any]:
    """Return the whitelisted tool callables for *agent_key*."""
    names = AGENT_TOOL_NAMES.get(agent_key, ())
    return [_TOOLS_BY_NAME[name] for name in names if name in _TOOLS_BY_NAME]


def get_allowed_tool_names(agent_key: str) -> list[str]:
    """Return the whitelisted tool names for *agent_key* (for prompt building)."""
    return list(AGENT_TOOL_NAMES.get(agent_key, ()))
