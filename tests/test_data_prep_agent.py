"""DataPrepReactAgent 测试 (spec 2026-08-06 §4/§8)."""

from __future__ import annotations

from unittest.mock import MagicMock

from advanced_trading_agent.agents.data_prep_agent import (
    DataPrepReport,
    DataPrepReactAgent,
)
from advanced_trading_agent.tool_nodes.registry import get_allowed_tool_names


def test_report_model_status_enum():
    """DataPrepReport.status 只允许 ready/degraded/insufficient."""
    r = DataPrepReport(
        status="ready",
        coverage_score=92,
        domains_covered=["行情", "新闻"],
        gaps=[],
        degraded=[],
        summary="数据就绪",
    )
    assert r.status == "ready"


def test_agent_builds_react_agent_with_whitelisted_tools():
    """build() 用白名单工具 + response_format 构造 ReAct agent."""
    llm = MagicMock()
    llm.as_langchain_chat_model.return_value = MagicMock()
    agent = DataPrepReactAgent(llm=llm)
    built = agent.build()
    assert built is not None
    assert agent.tool_names == set(get_allowed_tool_names("data_prep"))


def test_prepare_runs_agent_and_returns_report(monkeypatch):
    """prepare() 调 run_react_agent, 返回 (report, tool_trace)."""
    llm = MagicMock()
    agent = DataPrepReactAgent(llm=llm)
    fake_report = DataPrepReport(
        status="ready",
        coverage_score=90,
        domains_covered=["行情"],
        gaps=[],
        degraded=[],
        summary="ok",
    )
    monkeypatch.setattr(
        "advanced_trading_agent.agents.data_prep_agent.run_react_agent",
        lambda *a, **k: (fake_report, [{"tool": "check_cache_readiness", "args": {}}]),
    )
    report, trace = agent.prepare("今天行情怎么样", trade_date="2026-08-06")
    assert report is fake_report
    assert trace[0]["tool"] == "check_cache_readiness"
