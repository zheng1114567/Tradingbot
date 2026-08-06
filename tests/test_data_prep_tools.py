"""DataPrep agent 工具白名单测试 (spec 2026-08-06 §4)."""

from __future__ import annotations

from advanced_trading_agent.tool_nodes.registry import (
    AGENT_TOOL_NAMES,
    get_agent_tools,
    get_allowed_tool_names,
)


def test_data_prep_tool_whitelist_registered():
    """data_prep agent 注册了 4 个确定性工具, 且白名单可查询."""
    names = get_allowed_tool_names("data_prep")
    assert set(names) == {
        "check_cache_readiness",
        "check_data_health",
        "trigger_data_collection",
        "get_coverage_report",
    }
    tools = get_agent_tools("data_prep")
    assert len(tools) == 4


def test_data_prep_whitelist_excludes_vendor_tools():
    """白名单不得包含 vendor 层工具 (akshare/baostock/mootdx 等)."""
    names = set(AGENT_TOOL_NAMES["data_prep"])
    vendor_names = {
        name
        for name in names
        if any(
            v in name
            for v in ("akshare", "baostock", "mootdx", "tushare", "eastmoney")
        )
    }
    assert vendor_names == set()


def test_check_cache_readiness_returns_snapshot(monkeypatch):
    """check_cache_readiness 返回 readiness 快照 (status/score/items)."""
    from advanced_trading_agent.data_agent import cache_readiness
    from advanced_trading_agent.tool_nodes import data_prep_tools as dpt

    def fake_build(trade_date=None, **_kwargs):
        return {"status": "ready", "score": 92, "items": [], "remediation": []}

    monkeypatch.setattr(cache_readiness, "build_local_cache_readiness", fake_build)
    result = dpt.check_cache_readiness("2026-08-06")
    assert result["status"] == "ready"
    assert result["score"] == 92


def test_check_data_health_tolerates_failure(monkeypatch):
    """data_health 异常时返回 unknown 快照, 不抛错 (工具必须容错)."""
    from advanced_trading_agent.tool_nodes import data_prep_tools as dpt

    def boom():
        raise RuntimeError("health service down")

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.data_health.build_daily_health_report",
        boom,
    )
    result = dpt.check_data_health("northbound")
    assert result["status"] == "unknown"
    assert "down" in str(result.get("detail"))


def test_trigger_data_collection_returns_report(monkeypatch):
    """trigger_data_collection 调 DataCoordinator.refresh 并返回采集报告."""
    from advanced_trading_agent.tool_nodes import data_prep_tools as dpt

    class _FakeCoord:
        def refresh(self, trade_date=None, **kwargs):
            return type("Report", (), {"errors": [], "refreshed": ["news"]})()

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.data_coordinator.DataCoordinator",
        lambda: _FakeCoord(),
    )
    result = dpt.trigger_data_collection("2026-08-06")
    assert result["status"] == "ok"
    assert result["refreshed"] == ["news"]


def test_get_coverage_report_aggregates_gaps(monkeypatch):
    """get_coverage_report 汇总 readiness 的 missing/warn 项为 gaps."""
    from advanced_trading_agent.tool_nodes import data_prep_tools as dpt

    items = [
        {"id": "board_index", "status": "ok"},
        {"id": "northbound", "status": "missing"},
        {"id": "news", "status": "warn"},
    ]
    monkeypatch.setattr(
        dpt,
        "check_cache_readiness",
        lambda td: {"status": "degraded", "score": 40, "items": items, "remediation": []},
    )
    monkeypatch.setattr(dpt, "check_data_health", lambda domain="": {})
    report = dpt.get_coverage_report("2026-08-06")
    assert report["coverage_score"] == 40
    assert "northbound" in report["gaps"]
    assert "news" in report["gaps"]
