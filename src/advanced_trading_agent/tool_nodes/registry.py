"""LangGraph tool whitelist for agent ReAct execution.

2026-08-08: 幽灵 agent 清理后只剩 data_prep 活跃 (web 数据准备链路)。
market/event/analysis/backtest/hot_money/policy/unlock/risk/system 白名单
对应 specs key 已删 — 保留注册表机制供 data_prep 使用。

2026-08-08 (ADR-XXXX): 圆桌角色获得白名单工具 (search_news 等 4 个,
免费源无需 API key), 按角色分配 AGENT_TOOL_NAMES; LLM 调未注册工具 = 拒答。
"""

from __future__ import annotations

from typing import Any

from .data_prep_tools import (
    check_cache_readiness,
    check_data_health,
    get_coverage_report,
    sync_full_market_daily,
    trigger_data_collection,
)
from .roundtable_tools import (
    get_capital_flow,
    get_daily_bars,
    get_etf_holdings,
    get_etf_spot_detail,
    get_index_daily,
    get_moneyflow,
    get_sector_rank,
    get_sector_rotation,
    search_news,
    web_search,
)


_TOOLS_BY_NAME: dict[str, Any] = {
    "check_cache_readiness": check_cache_readiness,
    "check_data_health": check_data_health,
    "trigger_data_collection": trigger_data_collection,
    "get_coverage_report": get_coverage_report,
    "sync_full_market_daily": sync_full_market_daily,  # mootdx 全市场日线 (2026-08-10)
    # 圆桌角色工具 (ADR-0022, 免费源)
    "search_news": search_news,
    "web_search": web_search,  # 通用 web 搜索 (cn.bing.com, 不限 A 股域)
    "get_sector_rank": get_sector_rank,
    "get_sector_rotation": get_sector_rotation,  # 板块轮动 (Market Agent Step 3)
    "get_capital_flow": get_capital_flow,  # 资金流 (Market Agent Step 2)
    "get_moneyflow": get_moneyflow,  # 板块级主力净流入 (2026-08-12, 背离筛选)
    "get_etf_spot_detail": get_etf_spot_detail,
    "get_etf_holdings": get_etf_holdings,  # ETF 前十大持仓 (天天基金, 2026-08-10)
    "get_daily_bars": get_daily_bars,
    "get_index_daily": get_index_daily,  # 沪深300 等指数基准 (2026-08-10)
}


AGENT_TOOL_NAMES: dict[str, tuple[str, ...]] = {
    "data_prep": (
        "check_cache_readiness",
        "check_data_health",
        "trigger_data_collection",
        "get_coverage_report",
        "sync_full_market_daily",  # 2026-08-10: DataAgent 自主拉全市场日线 (mootdx)
    ),
    # 圆桌角色 (market_hotspot_autogen._build_agents 绑 FunctionTool)
    # Market Agent: 板块轮动 + 资金流 + 板块排名 (5 步思考模板的 Step 1-3 全覆盖)
    "market": (
        "get_sector_rotation",
        "get_capital_flow",
        "get_moneyflow",  # 板块级主力净流入 (2026-08-12)
        "get_sector_rank",
        "search_news",
        "web_search",
    ),
    "event": ("search_news", "web_search", "get_etf_holdings"),
    "analysis": ("get_daily_bars", "get_index_daily", "get_etf_holdings", "web_search"),
    "risk": ("get_etf_spot_detail", "get_etf_holdings", "web_search"),
    "moderator": (),  # Auditor/Moderator 整合用, 不调工具
}


def get_agent_tools(agent_key: str) -> list[Any]:
    """Return the whitelisted tool callables for *agent_key*."""
    names = AGENT_TOOL_NAMES.get(agent_key, ())
    return [_TOOLS_BY_NAME[name] for name in names if name in _TOOLS_BY_NAME]


def get_allowed_tool_names(agent_key: str) -> list[str]:
    """Return the whitelisted tool names for *agent_key* (for prompt building)."""
    return list(AGENT_TOOL_NAMES.get(agent_key, ()))
