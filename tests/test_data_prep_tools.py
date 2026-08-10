"""DataPrep agent 工具白名单测试 (spec 2026-08-06 §4)."""

from __future__ import annotations

from advanced_trading_agent.tool_nodes.registry import (
    AGENT_TOOL_NAMES,
    get_agent_tools,
    get_allowed_tool_names,
)


def test_data_prep_tool_whitelist_registered():
    """data_prep agent 注册了确定性工具, 且白名单可查询.

    2026-08-10: + sync_full_market_daily (mootdx 全市场日线, DataAgent 自主拉取)。
    """
    names = get_allowed_tool_names("data_prep")
    assert set(names) == {
        "check_cache_readiness",
        "check_data_health",
        "trigger_data_collection",
        "get_coverage_report",
        "sync_full_market_daily",
    }
    tools = get_agent_tools("data_prep")
    assert len(tools) == 5


def test_data_prep_whitelist_excludes_vendor_tools():
    """白名单不得包含 vendor 层工具 (akshare/baostock/mootdx 等)."""
    names = set(AGENT_TOOL_NAMES["data_prep"])
    vendor_names = {
        name
        for name in names
        if any(
            v in name for v in ("akshare", "baostock", "mootdx", "tushare", "eastmoney")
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

    def boom(*_args, **_kwargs):
        raise RuntimeError("health service down")

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.data_health.build_daily_health_report",
        boom,
    )
    result = dpt.check_data_health("northbound")
    assert result["status"] == "unknown"
    assert "down" in str(result.get("detail"))


def test_check_data_health_reads_cached_daily_records(monkeypatch, tmp_path):
    """check_data_health 从本地缓存 manifest 读日线 records 生成健康报告 (成功路径).

    回归: 修复前调用 `build_daily_health_report()` 缺必填 `records` 参数 →
    恒 TypeError → 工具恒返回 status="unknown"。
    """
    import json

    from advanced_trading_agent.tool_nodes import data_prep_tools as dpt

    cache_dir = tmp_path / "local_cache"
    cache_dir.mkdir()
    # 2026-08-08: check_data_health 改走 get_cached_daily (SQLite 主读 +
    # parquet 惰性迁移), 不再读旧 JSON daily 文件 — 构造有效 parquet。
    import pandas as pd

    daily_dir = cache_dir / "daily"
    daily_dir.mkdir(exist_ok=True)
    daily_path = daily_dir / "600000.parquet"
    pd.DataFrame(
        {
            "ticker": "600000",
            "trade_date": pd.to_datetime(
                ["2026-08-04", "2026-08-05", "2026-08-06"]
            ),
            "open": [10.0, 10.2, 10.5],
            "high": [10.5, 10.8, 10.9],
            "low": [9.8, 10.0, 10.3],
            "close": [10.0, 10.5, 10.8],
            "volume": [1000.0, 1200.0, 1300.0],
            "amount": [10000.0, 12000.0, 13000.0],
        }
    ).to_parquet(daily_path, index=False)
    manifest = {
        "schema_version": "1",
        "entries": {
            "daily:600000:1d": {
                "key": "daily:600000:1d",
                "kind": "daily",
                "ticker": "600000",
                "freq": "1d",
                "path": str(daily_path),
                "start_date": "2026-08-04",
                "end_date": "2026-08-06",
                "source": "test",
                "row_count": 3,
                "schema_version": "1",
                "last_updated_at": "",
                "checksum": "",
                "status": "ready",
                "notes": None,
            }
        },
    }
    (cache_dir / "cache_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )

    class _FakeLocalCache:
        @staticmethod
        def _records_with_cache_status(df, status):
            """get_cached_daily 内部依赖的装饰方法 (记录转 dict + 状态标记)."""
            return df.to_dict("records")

    _FakeLocalCache.cache_dir = cache_dir  # noqa: N806

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.LocalCache", _FakeLocalCache
    )

    report = dpt.check_data_health()
    assert report["domain"] == "daily"
    assert report["status"] == "ok"
    assert report["row_count"] == 3

    # domain 过滤到不存在的 ticker → 无 records → unavailable, 不抛错
    report = dpt.check_data_health("999999")
    assert report["status"] in ("unavailable", "unknown")


def test_trigger_data_collection_returns_report(monkeypatch):
    """trigger_data_collection 调 DataCoordinator.refresh 并返回采集报告."""
    from advanced_trading_agent.tool_nodes import data_prep_tools as dpt

    class _FakeCoord:
        def refresh(self, trade_date=None, **kwargs):
            # 真实 RefreshReport.refreshed 是 bool, 不是 list
            return type("Report", (), {"errors": [], "refreshed": True})()

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.data_coordinator.DataCoordinator",
        lambda: _FakeCoord(),
    )
    result = dpt.trigger_data_collection("2026-08-06")
    assert result["status"] == "ok"
    assert result["refreshed"] is True  # RefreshReport.refreshed 是 bool


def test_trigger_data_collection_tolerates_bool_errors(monkeypatch):
    """防御: report.errors 为 bool (非 iterable) 时不得抛异常."""
    from advanced_trading_agent.tool_nodes import data_prep_tools as dpt

    class _FakeCoord:
        def refresh(self, trade_date=None, **kwargs):
            # 真实 RefreshReport 无 errors 字段; 即使被塞成 bool 也不能崩
            return type("Report", (), {"errors": True, "refreshed": False})()

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.data_coordinator.DataCoordinator",
        lambda: _FakeCoord(),
    )
    result = dpt.trigger_data_collection("2026-08-06")
    assert result["status"] == "degraded"
    assert result["errors"] == []
    assert result["refreshed"] is False


def test_get_coverage_report_only_blocks_on_required_gaps(monkeypatch):
    """可选缓存缺失只降级解释力，不得把 DataPrep 判成 insufficient."""
    from advanced_trading_agent.tool_nodes import data_prep_tools as dpt

    items = [
        {"id": "board_index", "status": "ok", "required": True},
        {"id": "northbound", "status": "missing", "required": True},
        {"id": "news", "status": "warn", "required": False},
    ]
    monkeypatch.setattr(
        dpt,
        "check_cache_readiness",
        lambda td: {
            "status": "degraded",
            "score": 40,
            "items": items,
            "remediation": [],
        },
    )
    monkeypatch.setattr(dpt, "check_data_health", lambda domain="": {})
    report = dpt.get_coverage_report("2026-08-06")
    assert report["coverage_score"] == 40
    assert report["gaps"] == ["northbound"]
    assert report["degraded"] == ["news"]


# ============================================================
# warn vs missing 语义 (2026-08-13 probe 修复)
# ============================================================

import pytest


def test_coverage_gaps_only_missing_not_warn(monkeypatch):
    """get_coverage_report 的 gaps 只含 required+missing; warn (文件在但 0 记录)
    不算阻断 — 数据源为空应降级分析, 不挡圆桌."""
    import advanced_trading_agent.tool_nodes.data_prep_tools as dpt

    # 构造 fake readiness: board_index 为 warn, limit_up 为 missing
    # (check_cache_readiness 返回的是 readiness dict, 顶层即 items/score/status)
    fake_items = [
        {"id": "board_index", "required": True, "status": "warn", "detail": "文件存在但没有可计数记录"},
        {"id": "limit_up", "required": True, "status": "missing", "detail": "文件不存在"},
        {"id": "news", "required": False, "status": "warn"},
    ]

    def fake_check(td=""):
        return {
            "trade_date": td or "2026-08-07",
            "items": fake_items,
            "score": 60,
            "status": "degraded",
        }

    monkeypatch.setattr(dpt, "check_cache_readiness", fake_check)
    cov = dpt.get_coverage_report("2026-08-07")
    # warn 的 board_index 不进 gaps (不再阻断), 但 missing 的 limit_up 进
    assert cov["gaps"] == ["limit_up"], cov["gaps"]
    assert "board_index" not in cov["gaps"]


def test_deterministic_prepare_warn_is_degraded_not_insufficient(monkeypatch):
    """_deterministic_prepare: 只有 required+missing 才 insufficient; warn → degraded."""
    from advanced_trading_agent.agents.data_prep_agent import DataPrepReactAgent
    import advanced_trading_agent.tool_nodes.data_prep_tools as dpt

    fake_items = [
        {"id": "board_index", "required": True, "status": "warn", "detail": "文件存在但没有可计数记录"},
        {"id": "limit_up", "required": True, "status": "ok"},
        {"id": "northbound", "required": True, "status": "ok"},
        {"id": "dragon_tiger", "required": True, "status": "ok"},
        {"id": "risk_snapshot", "required": True, "status": "ok"},
        {"id": "etf_spot", "required": True, "status": "ok"},
    ]

    def fake_cov(td=""):
        return {
            "trade_date": td or "2026-08-07",
            "coverage_score": 80,
            "gaps": [],
            "degraded": ["board_index"],
            "readiness": {"items": fake_items, "score": 80, "status": "degraded"},
        }

    monkeypatch.setattr(dpt, "get_coverage_report", fake_cov)
    r = DataPrepReactAgent()._deterministic_prepare("2026-08-07")
    assert r.status == "degraded", f"warn 不应 insufficient, got {r.status}"
    assert r.gaps == []
    assert "board_index" in r.degraded
