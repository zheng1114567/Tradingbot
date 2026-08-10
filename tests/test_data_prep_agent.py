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
    # 2026-08-10: 真实快检会抢在 mock 前 (数据全→ready) — 禁用快速路径测 LLM 分支
    monkeypatch.setattr(agent, "_try_fast_ready", lambda td: None)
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
    monkeypatch.setattr(agent, "_load_cached_report", lambda td: None)
    report, trace = agent.prepare("今天行情怎么样", trade_date="2026-08-06")
    assert report is fake_report
    assert trace[0]["tool"] == "check_cache_readiness"


def test_prepare_deterministic_fallback_when_llm_unavailable(monkeypatch):
    """thinking 模型/LLM 不可用 → 确定性兜底 (不抛错, 产出真实报告)."""
    from advanced_trading_agent.agents.data_prep_agent import DataPrepReactAgent
    from advanced_trading_agent.tool_nodes import data_prep_tools

    fake_report = {
        "trade_date": "2026-08-08",
        "coverage_score": 90,
        "gaps": [],
        "readiness": {
            "items": [
                {"id": "board_index", "status": "ok"},
                {"id": "news", "status": "ok"},
            ]
        },
    }
    monkeypatch.setattr(
        data_prep_tools, "get_coverage_report", lambda td="": dict(fake_report)
    )
    monkeypatch.setattr(
        data_prep_tools, "trigger_data_collection", lambda td="": None
    )

    agent = DataPrepReactAgent()
    # build() 返回 None (LLM 不可用) → prepare 应走确定性兜底而非抛错
    monkeypatch.setattr(agent, "build", lambda: None)
    monkeypatch.setattr(agent, "_try_fast_ready", lambda td: None)  # 2026-08-10: 禁快速路径
    monkeypatch.setattr(agent, "_load_cached_report", lambda td: None)
    report, trace = agent.prepare("今日市场热点", trade_date="2026-08-08")
    assert report is not None
    assert report.status == "ready"
    assert report.coverage_score == 90
    assert report.domains_covered == ["board_index", "news"]


def test_prepare_deterministic_fallback_reports_insufficient_gaps(monkeypatch):
    """确定性兜底: required 域缺失 → insufficient (数据不足真实报告, 不伪造)."""
    from advanced_trading_agent.agents.data_prep_agent import DataPrepReactAgent
    from advanced_trading_agent.tool_nodes import data_prep_tools

    def fake_coverage(td=""):
        return {
            "trade_date": "2026-08-08",
            "coverage_score": 30,
            "gaps": ["northbound"],
            "degraded": [],
            "readiness": {
                "items": [
                    {"id": "northbound", "required": True, "status": "missing"},
                    {"id": "news", "required": False, "status": "warn"},
                ],
                "score": 30,
                "status": "missing_required",
            },
        }

    monkeypatch.setattr(data_prep_tools, "get_coverage_report", fake_coverage)
    monkeypatch.setattr(
        data_prep_tools, "trigger_data_collection", lambda td="": None
    )

    agent = DataPrepReactAgent()
    monkeypatch.setattr(agent, "build", lambda: None)
    monkeypatch.setattr(agent, "_try_fast_ready", lambda td: None)  # 2026-08-10: 禁快速路径
    # 2026-08-10: DataPrepReport 缓存隔离 — 测试必须走 deterministic (真实缓存可能命中)
    monkeypatch.setattr(agent, "_load_cached_report", lambda td: None)
    report, _trace = agent.prepare("今日市场热点", trade_date="2026-08-08")
    assert report is not None
    assert report.status == "insufficient"
    assert report.gaps == ["northbound"]
