from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import advanced_trading_agent.data_agent.cache_readiness as cache_readiness
from advanced_trading_agent.data_agent.scanner import ScanResult
import advanced_trading_agent.web.console as console
from advanced_trading_agent.web.console import TEMPLATES
from advanced_trading_agent.web.console import (
    _classify_roundtable_intent,
    _data_source_profile,
    _format_data_quality_audit,
    _is_market_hotspot_query,
    _market_data_quality_snapshot,
    _resolve_query_trade_date,
    _runtime_context_status_cached,
    app,
    preview_roundtable,
    run_roundtable,
)


def test_roundtable_date_uses_picker_when_question_has_no_date():
    assert _resolve_query_trade_date("分析市场热点", "2026-07-15") == "2026-07-15"


def test_roundtable_date_prefers_question_date_over_picker():
    assert (
        _resolve_query_trade_date("分析 2026-07-15 市场热点", "2026-07-24")
        == "2026-07-15"
    )


def test_roundtable_date_extracts_iso_date_from_question():
    assert _resolve_query_trade_date("分析 2026-07-15 市场热点", None) == "2026-07-15"


def test_roundtable_date_extracts_compact_date_from_question():
    assert _resolve_query_trade_date("分析20260715市场热点", None) == "2026-07-15"


def test_market_hotspot_intent_wins_over_incidental_ticker():
    assert _is_market_hotspot_query("分析市场热点为什么启动完整多智能体分析: 000001.SZ")
    assert _is_market_hotspot_query("今日热点扫描")
    assert not _is_market_hotspot_query("分析 000001.SZ")
    meta = _classify_roundtable_intent("分析市场热点 半导体 000001.SZ", "2026-07-15")
    assert meta["intent"] == "market_hotspot"
    assert meta["ticker"] == "000001.SZ"
    assert meta["sector"] == "半导体"
    assert "市场热点" in meta["reason"]


def test_dated_market_hotspot_question_still_stays_market_wide():
    meta = _classify_roundtable_intent(
        "分析 2026-07-15 市场热点为什么启动完整多智能体分析: 000001.SZ",
        "2026-07-15",
    )

    assert meta["intent"] == "market_hotspot"
    assert meta["data_scope"] == "market_wide"
    assert meta["ticker"] == "000001.SZ"
    assert meta["route"] == "MarketScanner.scan_and_collect"


def test_market_hotspot_query_stays_market_wide(monkeypatch):
    cache_ensures = []

    class FakeScanner:
        calls = []
        scan_calls = []

        def __init__(self, **kwargs):
            self.__class__.calls.append(kwargs)
            self._last_scan_context = {
                "hot_sectors": [
                    {"sector_name": "机器人", "change_pct": 3.2, "strength_score": 4.1},
                    {"sector_name": "半导体", "change_pct": 2.4, "strength_score": 3.7},
                ],
                "limit_up_summary": {
                    "first_board": 18,
                    "second_board": 4,
                    "third_plus": 2,
                },
            }

        def scan_and_collect(self, trade_date, **kwargs):
            assert trade_date == "2026-07-15"
            self.__class__.scan_calls.append(kwargs)
            results = [
                ScanResult(
                    ticker="300750.SZ",
                    name="宁德时代",
                    source="hot_sector+short_term_signal",
                    sector="新能源",
                    score=8.6,
                    reason="热点板块与短线趋势共振",
                ),
                ScanResult(
                    ticker="688012.SH",
                    name="中微公司",
                    source="hot_sector",
                    sector="半导体",
                    score=7.9,
                    reason="半导体板块强度靠前",
                ),
            ]
            return SimpleNamespace(
                results=results,
                shared_raw={
                    "limit_up_summary": self._last_scan_context["limit_up_summary"]
                },
                scan_context=self._last_scan_context,
                ticker_data={
                    "300750.SZ": {
                        "daily": [{"close": 1, "_cache_status": "cache_hit"}],
                        "capital_flow": [{"net": 1}],
                        "news": [],
                    },
                    "688012.SH": {
                        "daily": [{"close": 1, "_cache_status": "stale_cache_used"}],
                        "capital_flow": [],
                        "news": [{"title": "半导体"}],
                    },
                },
                route_trace=[
                    {
                        "method": "get_sector",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 2,
                        "stage": "discovery",
                    },
                    {
                        "method": "get_sector_constituents",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 20,
                        "stage": "discovery",
                    },
                    {
                        "method": "get_limit_up_tiers",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 1,
                        "stage": "discovery",
                    },
                    {
                        "method": "get_northbound_top10",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 10,
                        "stage": "discovery",
                    },
                    {
                        "method": "get_dragon_tiger",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 3,
                        "stage": "discovery",
                    },
                    {
                        "method": "get_daily",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 1,
                        "stage": "shared",
                    },
                    {
                        "method": "get_sector",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 20,
                        "stage": "shared",
                    },
                    {
                        "method": "get_limit_up_tiers",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 1,
                        "stage": "shared",
                    },
                    {
                        "method": "get_dragon_tiger",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 3,
                        "stage": "shared",
                    },
                    {
                        "method": "get_market_breadth",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 1,
                        "stage": "shared",
                    },
                    {
                        "method": "get_st_status",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 0,
                        "stage": "shared",
                    },
                    {
                        "method": "get_suspended",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 0,
                        "stage": "shared",
                    },
                    {
                        "method": "get_delisting",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 0,
                        "stage": "shared",
                    },
                    {
                        "method": "get_daily",
                        "vendor": "local_cache",
                        "status": "success",
                        "record_count": 1,
                        "stage": "ticker",
                    },
                    {
                        "method": "get_capital_flow",
                        "vendor": "local_cache",
                        "status": "no_data",
                        "error": "empty",
                        "stage": "ticker",
                    },
                ],
                collection_meta={
                    "ticker_start_date": "2026-06-01",
                    "ticker_end_date": "2026-07-15",
                    "ticker_limit": 36,
                    "ranked_candidate_count": 8,
                    "selected_candidate_count": 2,
                    "result_count_before_collection": 2,
                    "returned_result_count": 2,
                    "collected_ticker_count": 2,
                    "coverage_policy": "selected_results_all_layers",
                    "collection_scope": "selected_results_collected",
                    "collect_all_selected": True,
                    "expected_layers_per_ticker": ["daily", "capital_flow", "news"],
                    "full_selected_candidate_collection": True,
                },
            )

    class FakeMemoryStore:
        def recall_conversation(self, target="", limit=5):
            return ""

        def store_conversation(self, **kwargs):
            return None

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.scanner.MarketScanner", FakeScanner
    )
    monkeypatch.setattr(
        "advanced_trading_agent.agents.memory_agent.MemoryStore", FakeMemoryStore
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._runtime_context_status",
        lambda: {"memory": {}, "knowledge_base": {}},
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._knowledge_snippets", lambda question: []
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._ensure_market_hotspot_cache",
        lambda trade_date: cache_ensures.append(trade_date),
    )

    events = list(
        run_roundtable(
            "分析市场热点为什么启动完整多智能体分析: 000001.SZ", trade_date="2026-07-15"
        )
    )
    joined = "\n".join(json.dumps(event, ensure_ascii=False) for event in events)

    intent_events = [event for event in events if event["type"] == "intent_meta"]
    session_events = [event for event in events if event["type"] == "session_meta"]
    assert session_events[0]["trade_date_source"] == "picker"
    assert not any(event["type"] == "knowledge_context" for event in events)
    assert intent_events
    assert intent_events[0]["intent"] == "market_hotspot"
    assert intent_events[0]["ticker"] == "000001.SZ"
    assert not any(
        str(event.get("event_id", "")).startswith("data:ticker:") for event in events
    )
    assert "300750.SZ" in joined
    assert "市场热点扫描" in joined
    assert "数据源质量" in joined
    assert "覆盖评分" in joined
    assert "阶段覆盖" in joined
    quality_events = [event for event in events if event["type"] == "data_quality"]
    assert quality_events
    assert quality_events[0]["snapshot"]["coverage_score"] >= 70
    assert quality_events[0]["snapshot"]["route_attempt_count"] == 15
    assert any(
        event["type"] == "verdict" and "热点候选" in event["text"] for event in events
    )
    agent_events = [event for event in events if event["type"] == "agent_speak"]
    done_events = [event for event in events if event["type"] == "agent_done"]
    assert agent_events
    assert all(event.get("phase") in {"discussion", "risk"} for event in agent_events)
    assert all(event.get("role") for event in agent_events)
    assert all(event.get("seat_id") for event in agent_events)
    assert all(
        event.get("status") in {"speaking", "thinking"} for event in agent_events
    )
    assert all(event.get("phase") for event in done_events)
    assert all(event.get("seat_id") for event in done_events)
    assert all(event.get("text", "").strip() for event in agent_events)
    assert all(event.get("status") == "speaking" for event in agent_events)
    risk_event = next(
        event for event in agent_events if event["agent"] == "Market Risk Analyst"
    )
    assert risk_event["phase"] == "risk"
    assert risk_event["role"] == "risk"
    assert cache_ensures == ["2026-07-15"]
    assert FakeScanner.calls
    assert FakeScanner.calls[0]["cache_only"] is True
    assert FakeScanner.calls[0]["auto_refresh_cache"] is False
    assert FakeScanner.calls[0]["live_news_fallback"] is True
    assert FakeScanner.scan_calls
    assert FakeScanner.scan_calls[0]["live_news"] is True
    assert FakeScanner.scan_calls[0]["collect_all_selected"] is True
    assert any(
        event["type"] == "data_quality"
        and event["snapshot"]["collection_meta"].get("collect_all_selected") is True
        for event in events
    )


def test_market_data_quality_snapshot_scores_coverage():
    bundle = SimpleNamespace(
        results=[
            ScanResult("300750.SZ", "宁德时代", "hot_sector", "新能源", 8.0, "test")
        ],
        shared_raw={"limit_up_summary": {"first_board": 2}},
        ticker_data={
            "300750.SZ": {
                "daily": [{"_cache_status": "cache_hit"}],
                "capital_flow": [{"net": 1}],
                "news": [{"title": "news"}],
            }
        },
        route_trace=[
            {
                "method": "get_sector",
                "vendor": "local_cache",
                "status": "success",
                "stage": "discovery",
            },
            {
                "method": "get_sector_constituents",
                "vendor": "local_cache",
                "status": "success",
                "stage": "discovery",
            },
            {
                "method": "get_limit_up_tiers",
                "vendor": "local_cache",
                "status": "success",
                "stage": "discovery",
            },
            {
                "method": "get_northbound_top10",
                "vendor": "local_cache",
                "status": "success",
                "stage": "discovery",
            },
            {
                "method": "get_dragon_tiger",
                "vendor": "local_cache",
                "status": "success",
                "stage": "discovery",
            },
            {
                "method": "get_daily",
                "vendor": "local_cache",
                "status": "success",
                "stage": "shared",
            },
            {
                "method": "get_sector",
                "vendor": "local_cache",
                "status": "success",
                "stage": "shared",
            },
            {
                "method": "get_limit_up_tiers",
                "vendor": "local_cache",
                "status": "success",
                "stage": "shared",
            },
            {
                "method": "get_dragon_tiger",
                "vendor": "local_cache",
                "status": "success",
                "stage": "shared",
            },
            {
                "method": "get_market_breadth",
                "vendor": "local_cache",
                "status": "success",
                "stage": "shared",
            },
            {
                "method": "get_st_status",
                "vendor": "local_cache",
                "status": "success",
                "stage": "shared",
            },
            {
                "method": "get_suspended",
                "vendor": "local_cache",
                "status": "success",
                "stage": "shared",
            },
            {
                "method": "get_delisting",
                "vendor": "local_cache",
                "status": "success",
                "stage": "shared",
            },
            {
                "method": "get_daily",
                "vendor": "local_cache",
                "status": "success",
                "stage": "ticker",
            },
            {
                "method": "get_capital_flow",
                "vendor": "local_cache",
                "status": "success",
                "stage": "ticker",
            },
            {
                "method": "get_news",
                "vendor": "eastmoney",
                "status": "error",
                "error": "blocked",
                "stage": "ticker",
            },
        ],
    )
    ctx = {
        "hot_sectors": [{"sector_name": "新能源"}],
        "limit_up_summary": {"first_board": 2},
    }

    snapshot = _market_data_quality_snapshot(bundle, ctx)

    assert snapshot["coverage_score"] >= 80
    assert snapshot["route_statuses"]["success"] == 15
    assert snapshot["route_statuses"]["error"] == 1
    assert snapshot["route_stages"]["discovery"] == 5
    assert snapshot["route_stages"]["shared"] == 8
    assert snapshot["route_stages"]["ticker"] == 3
    assert snapshot["stage_method_gaps"] == {}
    assert snapshot["cache_statuses"]["cache_hit"] == 1
    assert snapshot["method_summary"]["get_news"]["status"] == "error"
    assert any(
        row["method"] == "get_news" and row["status"] == "error"
        for row in snapshot["method_rows"]
    )
    assert any("get_news" in item["detail"] for item in snapshot["remediation"])


def test_market_data_quality_treats_successful_fallback_as_resolved():
    bundle = SimpleNamespace(
        results=[
            ScanResult("300750.SZ", "宁德时代", "hot_sector", "新能源", 8.0, "test")
        ],
        shared_raw={"limit_up_summary": {"first_board": 2}},
        ticker_data={
            "300750.SZ": {
                "daily": [{"_cache_status": "cache_hit"}],
                "capital_flow": [{"net": 1}],
                "news": [{"title": "news"}],
            }
        },
        route_trace=[
            {
                "method": "get_news",
                "vendor": "eastmoney",
                "status": "error",
                "error": "blocked",
                "stage": "ticker",
            },
            {
                "method": "get_news",
                "vendor": "akshare",
                "status": "success",
                "record_count": 3,
                "stage": "ticker",
            },
        ],
    )

    snapshot = _market_data_quality_snapshot(bundle, {})
    source_items = {item["name"]: item for item in snapshot["items"]}

    assert snapshot["route_statuses"]["error"] == 1
    assert snapshot["unresolved_error_count"] == 0
    assert snapshot["method_summary"]["get_news"]["status"] == "ok"
    assert source_items["供应商错误"]["status"] == "ok"
    assert not any(item["title"] == "处理供应商错误或限流" for item in snapshot["remediation"])


def test_market_data_quality_audit_lists_missing_hotspot_methods():
    bundle = SimpleNamespace(
        results=[
            ScanResult("300750.SZ", "宁德时代", "hot_sector", "新能源", 8.0, "test")
        ],
        shared_raw={"limit_up_summary": {"first_board": 2}},
        ticker_data={
            "300750.SZ": {
                "daily": [{"_cache_status": "cache_hit"}],
                "capital_flow": [],
                "news": [],
            }
        },
        route_trace=[
            {
                "method": "get_sector",
                "vendor": "local_cache",
                "status": "success",
                "stage": "discovery",
            },
            {
                "method": "get_daily",
                "vendor": "local_cache",
                "status": "success",
                "stage": "ticker",
            },
        ],
    )
    ctx = {
        "hot_sectors": [{"sector_name": "新能源"}],
        "limit_up_summary": {"first_board": 2},
    }

    snapshot = _market_data_quality_snapshot(bundle, ctx)
    audit = _format_data_quality_audit(bundle, ctx)

    assert "缺失方法" in audit
    assert "get_sector_constituents" in snapshot["stage_method_gaps"]["discovery"]
    assert "热点链路方法未完全覆盖" in audit
    assert any(
        "get_sector_constituents" in item["detail"] for item in snapshot["remediation"]
    )


def test_market_data_quality_snapshot_requires_each_candidate_data_layer():
    bundle = SimpleNamespace(
        results=[
            ScanResult("300750.SZ", "宁德时代", "hot_sector", "新能源", 8.0, "test"),
            ScanResult("688012.SH", "中微公司", "hot_sector", "半导体", 7.5, "test"),
        ],
        shared_raw={"limit_up_summary": {"first_board": 2}},
        ticker_data={
            "300750.SZ": {
                "daily": [{"_cache_status": "cache_hit"}],
                "capital_flow": [],
                "news": [],
            }
        },
        route_trace=[],
    )
    ctx = {"hot_sectors": [{"sector_name": "新能源"}]}

    snapshot = _market_data_quality_snapshot(bundle, ctx)
    coverage = snapshot["ticker_coverage"]

    assert coverage["expected_ticker_count"] == 2
    assert coverage["daily_ok"] == 1
    assert coverage["capital_flow_ok"] == 0
    assert coverage["news_ok"] == 0
    assert "688012.SH" in coverage["missing_raw"]
    assert "688012.SH" in coverage["missing_daily"]
    assert any("补齐候选逐票数据" == item["title"] for item in snapshot["remediation"])


def test_market_data_quality_audit_explains_collected_candidate_scope():
    bundle = SimpleNamespace(
        results=[
            ScanResult("300750.SZ", "宁德时代", "hot_sector", "新能源", 8.0, "test"),
            ScanResult("688012.SH", "中微公司", "hot_sector", "半导体", 7.5, "test"),
        ],
        shared_raw={"limit_up_summary": {"first_board": 2}},
        ticker_data={
            "300750.SZ": {
                "daily": [{"_cache_status": "cache_hit"}],
                "capital_flow": [{"net": 1}],
                "news": [{"title": "news"}],
            },
            "688012.SH": {
                "daily": [{"_cache_status": "cache_hit"}],
                "capital_flow": [{"net": 1}],
                "news": [{"title": "news"}],
            },
        },
        route_trace=[],
        collection_meta={
            "ticker_start_date": "2026-06-01",
            "ticker_end_date": "2026-07-15",
            "ticker_limit": 2,
            "ranked_candidate_count": 12,
            "selected_candidate_count": 2,
            "result_count_before_collection": 5,
            "returned_result_count": 2,
            "collected_ticker_count": 2,
            "coverage_policy": "selected_results_all_layers",
            "collect_all_selected": True,
            "expected_layers_per_ticker": ["daily", "capital_flow", "news"],
            "full_selected_candidate_collection": True,
        },
    )

    audit = _format_data_quality_audit(bundle, {"hot_sectors": [{"sector_name": "新能源"}]})

    assert "候选采集策略" in audit
    assert "全市场排名池 12 只" in audit
    assert "入围 2 只" in audit
    assert "本轮返回 2 只" in audit
    assert "入围候选是否全采集：是" in audit
    assert "采集层：daily, capital_flow, news" in audit


def test_market_hotspot_cache_refresh_requires_news(monkeypatch):
    calls = []

    def fake_ensure_scan_cache(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.build_cache.ensure_scan_cache",
        fake_ensure_scan_cache,
    )

    console._ensure_market_hotspot_cache("2026-07-15")

    assert calls == [
        (
            ("2026-07-15",),
            {
                "compute_signals": False,
                "require_news": False,
                "refresh_news": False,
            },
        )
    ]


def test_status_data_source_profile_exposes_market_hotspot_contract():
    profile = _data_source_profile(
        {
            "data_vendors": {
                "market_data": "local_cache,akshare",
                "news_data": "local_cache,eastmoney",
                "capital_flow": "local_cache",
                "risk_data": "local_cache,baostock",
            }
        }
    )

    hotspot = profile["market_hotspot"]

    assert hotspot["route"] == "MarketScanner.scan_and_collect"
    assert hotspot["vendor_priority"]["market_data"] == ["local_cache", "akshare"]
    assert hotspot["vendor_priority"]["news_data"] == ["local_cache", "eastmoney"]
    assert hotspot["required_method_count"] == 16
    assert [stage["id"] for stage in hotspot["stages"]] == [
        "discovery",
        "shared",
        "ticker",
    ]
    assert any(
        "get_sector_constituents" in stage["methods"] for stage in hotspot["stages"]
    )
    assert any("get_news" in stage["methods"] for stage in hotspot["stages"])
    assert (
        profile["vendor_capabilities"]["total_methods"]
        >= hotspot["required_method_count"]
    )
    assert "readiness_score" in profile["vendor_capabilities"]
    assert profile["vendor_capabilities"]["readiness_score"] == 100
    assert profile["vendor_capabilities"]["critical_gap_count"] == 0
    assert "recommendations" in profile["vendor_capabilities"]
    assert "top_gaps" in profile["vendor_capabilities"]
    assert profile["vendor_capabilities"]["categories"]


def test_runtime_context_status_cached_avoids_repeated_local_scans(monkeypatch):
    calls = []
    console._RUNTIME_CONTEXT_CACHE["payload"] = None
    console._RUNTIME_CONTEXT_CACHE["expires_at"] = 0.0

    def fake_status():
        calls.append("called")
        return {
            "memory": {"entries": len(calls)},
            "knowledge_base": {"indexed_files": 1},
        }

    monkeypatch.setattr(console, "_runtime_context_status", fake_status)

    first = _runtime_context_status_cached()
    second = _runtime_context_status_cached()

    assert first == second
    assert calls == ["called"]
    console._RUNTIME_CONTEXT_CACHE["payload"] = None
    console._RUNTIME_CONTEXT_CACHE["expires_at"] = 0.0


def test_roundtable_preview_is_cost_safe_and_keeps_market_hotspot_route(monkeypatch):
    monkeypatch.setattr(
        console,
        "_runtime_context_status_cached",
        lambda: {"memory": {"entries": 2}, "knowledge_base": {"indexed_files": 3}},
    )
    monkeypatch.setattr(
        console,
        "_knowledge_snippets",
        lambda question: [
            {"title": "热点复盘", "path": "notes.md", "text": "市场热点", "score": 2}
        ],
    )
    monkeypatch.setattr(
        console, "_preview_memory_context", lambda intent, td: "历史热点记忆"
    )
    monkeypatch.setattr(
        cache_readiness,
        "build_local_cache_readiness",
        lambda td: {"status": "ready", "score": 100, "items": [], "remediation": []},
    )

    payload = preview_roundtable(
        "分析市场热点为什么启动完整多智能体分析: 000001.SZ",
        trade_date="2026-07-15",
    )

    assert payload["mode"] == "preview"
    assert payload["trade_date_source"] == "picker"
    assert "未调用 LLM" in payload["cost_note"]
    assert "未访问外部供应商" in payload["cost_note"]
    assert "问题里写明日期" in payload["cost_note"]
    assert payload["intent"]["intent"] == "market_hotspot"
    assert payload["intent"]["ticker"] == "000001.SZ"
    assert payload["runtime_context"]["memory"]["entries"] == 2
    assert payload["memory_context"] == "历史热点记忆"
    assert payload["cache_readiness"]["status"] == "ready"
    assert payload["knowledge_snippets"] == []
    assert (
        payload["data_sources"]["market_hotspot"]["route"]
        == "MarketScanner.scan_and_collect"
    )
    assert payload["data_sources"]["vendor_capabilities"]["status"] == "ready"
    assert payload["data_sources"]["vendor_capabilities"]["readiness_score"] == 100

    dated_payload = preview_roundtable(
        "分析 2026-07-15 市场热点",
        trade_date="2026-07-24",
    )
    assert dated_payload["trade_date"] == "2026-07-15"
    assert dated_payload["trade_date_source"] == "question"


def test_sector_etf_preview_does_not_require_stock_daily_cache(monkeypatch):
    monkeypatch.setattr(
        console,
        "_runtime_context_status_cached",
        lambda: {"memory": {"entries": 0}},
    )

    payload = preview_roundtable(
        "半导体板块为什么不好？",
        trade_date="2026-07-24",
    )
    joined = json.dumps(payload, ensure_ascii=False)

    assert payload["intent"]["intent"] == "sector"
    assert payload["intent"]["route"] == "SectorETFTradingSystem.analyze"
    assert "首选ETF日线趋势" in joined
    assert "候选逐票日线" not in joined
    assert "个股日线" not in joined


def test_sector_etf_live_events_keep_etf_data_scope(monkeypatch):
    monkeypatch.setattr(
        console,
        "_runtime_context_status",
        lambda: {"memory": {"entries": 0}},
    )
    monkeypatch.setattr(console, "_dialog_memory_context", lambda *args, **kwargs: "")

    class FakeSectorETFTradingSystem:
        def analyze(self, sector, *, question=None, trade_date=None, store_memory=True):
            return (
                {
                    "sector_evidence": {
                        "sector_name": sector,
                        "status": "matched",
                        "score": 6.5,
                        "verdict": "可关注",
                        "reasons": ["ETF映射有效"],
                        "risks": [],
                        "primary_etf": {"code": "512480.SH", "name": "半导体ETF"},
                        "candidate": {"raw": {"news": []}},
                    }
                },
                "fake report",
            )

    monkeypatch.setattr(
        console,
        "_create_sector_etf_trading_system",
        FakeSectorETFTradingSystem,
    )

    events = list(run_roundtable("半导体板块为什么不好？", trade_date="2026-07-24"))
    data_events = [event for event in events if event["type"] == "data_source"]
    joined = json.dumps(data_events, ensure_ascii=False)

    assert data_events
    assert all(event.get("data_scope") == "sector_etf" for event in data_events)
    assert not any(
        str(event.get("event_id", "")).startswith("data:ticker:")
        for event in events
    )
    assert "ETF日线" in joined
    assert "个股日线" not in joined
    assert "候选逐票" not in joined


def test_data_audit_endpoint_streams_sse_text(monkeypatch):
    bundle = SimpleNamespace(
        results=[
            ScanResult("300750.SZ", "宁德时代", "hot_sector", "新能源", 8.0, "test"),
        ],
        shared_raw={"limit_up_summary": {"first_board": 1}},
        ticker_data={
            "300750.SZ": {
                "daily": [{"_cache_status": "cache_hit"}],
                "capital_flow": [{"net": 1}],
                "news": [{"title": "news"}],
            },
        },
        route_trace=[],
        collection_meta={
            "returned_result_count": 1,
            "collected_ticker_count": 1,
            "coverage_policy": "selected_results_all_layers",
            "full_selected_candidate_collection": True,
        },
    )

    scan_calls = []

    def fake_scan_market_hotspots(td):
        scan_calls.append(td)
        return bundle, {"hot_sectors": [{"sector_name": "新能源"}]}

    monkeypatch.setattr(
        console,
        "_runtime_context_status_cached",
        lambda: {"memory": {}, "knowledge_base": {}},
    )
    monkeypatch.setattr(console, "_scan_market_hotspots", fake_scan_market_hotspots)

    client = TestClient(app, headers={"Origin": "http://testserver"})
    get_response = client.get("/api/rt/audit", params={"trade_date": "2026-07-15"})
    # Without live_confirmed, audit is locked
    locked_response = client.post(
        "/api/rt/audit",
        json={"trade_date": "2026-07-15", "live_confirmed": False},
    )
    assert console._LIVE_RUN_LOCK.acquire(blocking=False)
    try:
        busy_response = client.post(
            "/api/rt/audit",
            json={
                "trade_date": "2026-07-15",
                "live_confirmed": True,
            },
        )
    finally:
        console._LIVE_RUN_LOCK.release()

    assert get_response.status_code == 405
    assert locked_response.status_code == 200
    assert "数据源审计已锁定" in locked_response.text
    assert busy_response.status_code == 200
    assert "已有真实采集正在运行" in busy_response.text
    assert scan_calls == []

    response = client.post(
        "/api/rt/audit",
        json={
            "trade_date": "2026-07-15",
            "live_confirmed": True,
        },
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "data: " in response.text
    assert '"type": "session_meta"' in response.text
    assert '"type": "data_source"' in response.text
    assert '"type": "audit_complete"' in response.text
    assert "dict object has no attribute" not in response.text
    assert scan_calls == ["2026-07-15"]


def test_ticker_roundtable_stream_keeps_only_agents_with_speech(monkeypatch):
    class FakeWorkflow:
        def stream(self, state):
            yield {"System Init": {}}
            yield {
                "Market Agent": {
                    "market_report": "市场代理认为数据可以进入观察，但仍要看成交额和事件持续性。"
                }
            }
            yield {"Risk Check 2": {}}
            yield {
                "System Final Decision": {
                    "system_decision_obj": {
                        "decision": "观察",
                        "reasons": ["数据覆盖可用，但信号还需要复核。"],
                        "objections": [],
                    },
                    "system_rubric": {
                        "total_score": 6,
                        "recommendation_floor": "观察",
                    },
                }
            }

        def invoke(self, state):
            return {
                "final_report": "# 最终报告\n\n观察为主。",
                "system_decision_obj": {
                    "decision": "观察",
                    "reasons": ["数据覆盖可用，但信号还需要复核。"],
                    "objections": [],
                },
                "system_rubric": {"total_score": 6, "recommendation_floor": "观察"},
                "round2_state": {},
            }

    class FakeTradingSystem:
        @staticmethod
        def _load_data(ticker, trade_date):
            return {"market": {"sentiment": "neutral"}}, {"price_data": [{"close": 1}]}

        def __init__(self, *args, **kwargs):
            self.workflow = FakeWorkflow()

        # F2: Web 路径现在走 system.analyze(use_multi_agent=True), 旧测试
        # 的 FakeTradingSystem 必须暴露 analyze 才能继续工作。analyze 把
        # 原 stream() 的 chunk 数据汇总到 final_state, 跟真实
        # analyze_multi_agent 的输出一致 (market_report / system_decision_obj
        # 等键都存在), 这样合成 stream 能正确还原 agent_speak 事件。
        def analyze(self, ticker, trade_date=None, **kwargs):
            aggregated: dict = {}
            for chunk in self.workflow.stream({}):
                node_name = next(iter(chunk))
                node_data = chunk[node_name]
                if isinstance(node_data, dict):
                    aggregated.update(node_data)
            aggregated.setdefault(
                "market_report",
                "市场代理认为数据可以进入观察，但仍要看成交额和事件持续性。",
            )
            aggregated.setdefault(
                "system_decision_obj",
                {
                    "decision": "观察",
                    "reasons": ["数据覆盖可用，但信号还需要复核。"],
                    "objections": [],
                },
            )
            aggregated.setdefault(
                "system_rubric",
                {"total_score": 6, "recommendation_floor": "观察"},
            )
            aggregated.setdefault("final_report", "# 最终报告\n\n观察为主。")
            aggregated.setdefault("round2_state", {})
            return aggregated, aggregated.get("final_report", "")

    monkeypatch.setattr(
        "advanced_trading_agent.graph.workflow.TradingSystem", FakeTradingSystem
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._runtime_context_status",
        lambda: {"memory": {}, "knowledge_base": {}},
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._knowledge_snippets", lambda question: []
    )

    events = list(run_roundtable("分析 000001.SZ", trade_date="2026-07-15"))
    agent_events = [event for event in events if event["type"] == "agent_speak"]

    assert agent_events
    assert all(event.get("text", "").strip() for event in agent_events)
    assert {event["agent"] for event in agent_events} == {
        "Market Agent",
        "System Final Decision",
    }
    assert not any(event["agent"] in {"System Init", "Risk Check 2"} for event in agent_events)


def test_live_roundtable_endpoint_requires_explicit_unlock(monkeypatch):
    calls = []

    def fake_run_roundtable(*args, **kwargs):
        calls.append((args, kwargs))
        return iter([{"type": "verdict", "text": "ok"}])

    monkeypatch.setattr(console, "run_roundtable", fake_run_roundtable)

    client = TestClient(app, headers={"Origin": "http://testserver"})
    get_response = client.get(
        "/api/rt", params={"q": "分析市场热点", "trade_date": "2026-07-15"}
    )
    locked_response = client.post(
        "/api/rt",
        json={"q": "分析市场热点", "trade_date": "2026-07-15", "live_confirmed": False},
    )

    assert get_response.status_code == 405
    assert locked_response.status_code == 200
    assert "正式分析已锁定" in locked_response.text
    assert calls == []

    unlocked_response = client.post(
        "/api/rt",
        json={
            "q": "分析市场热点",
            "trade_date": "2026-07-15",
            "live_confirmed": True,
            "conversation_id": "conv_test",
        },
    )

    assert unlocked_response.status_code == 200
    assert '"type": "verdict"' in unlocked_response.text
    assert calls == [
        (("分析市场热点",), {"trade_date": "2026-07-15", "conversation_id": "conv_test",
          "provider": None, "model": None, "api_key": None})
    ]


def test_live_roundtable_errors_no_api_key_before_data_collection(monkeypatch):
    from advanced_trading_agent.config import config

    old_provider = config.get("llm_provider")
    config.update({"llm_provider": "qwen"})
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.delenv("QWEN_API_KEY", raising=False)
    monkeypatch.setattr(
        console,
        "_runtime_context_status",
        lambda: {"memory": {}, "knowledge_base": {}},
    )
    try:
        events = list(run_roundtable("生成 ETF 观察池", trade_date="2026-07-15"))
    finally:
        config.update({"llm_provider": old_provider})

    assert any(event["type"] == "error" and "no apikey" in event["message"] for event in events)
    assert not any(event["type"] == "data_start" for event in events)


def test_console_security_defaults_and_removed_destructive_routes():
    client = TestClient(app, headers={"Origin": "http://testserver"})

    page = client.get("/")
    assert page.status_code == 200
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["x-frame-options"] == "DENY"
    csp = page.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp
    assert "script-src 'self'" in csp
    assert "script-src 'self' 'unsafe-inline'" not in csp

    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
    assert client.post("/api/memory/clear").status_code == 404
    assert client.get("/api/rt/demo", params={"q": "分析市场热点"}).status_code == 404


def test_csrf_allows_same_origin_with_port_and_rejects_cross_origin():
    client = TestClient(app)

    same_origin = client.post(
        "/api/rt",
        json={"q": "分析市场热点", "live_confirmed": False},
        headers={"Host": "testserver:8000", "Origin": "http://testserver:8000"},
    )
    cross_origin = client.post(
        "/api/rt",
        json={"q": "分析市场热点", "live_confirmed": False},
        headers={"Host": "testserver:8000", "Origin": "http://evil.example"},
    )

    assert same_origin.status_code == 200
    assert "正式分析已锁定" in same_origin.text
    assert cross_origin.status_code == 403


def test_roundtable_template_keeps_only_real_agent_speech_and_uses_pages():
    template = TEMPLATES.get_template("base.html").render()
    assert 'rel="icon"' in template
    assert '<script src="/static/console.js"></script>' in template
    assert "\n  <script>\n" not in template
    template += "\n" + (console.static_dir / "console.js").read_text(encoding="utf-8")

    assert "addAgentCard(ev)" in template
    assert "if ((ev.text || '').trim()) addAgentCard(ev)" in template
    assert "if (!text.trim()) return;" in template
    assert "正在读取数据源、交叉核对上下文并形成观点" not in template
    assert (
        "setPhase(ev.phase || fallbackAgentPhase(ev.agent, ev.label), 'active')"
        in template
    )
    assert "agentLooksLikeRisk" not in template
    assert "eventSlug(ev)" in template
    # 纯讨论流设计: 圆桌卡片直接呈现真实发言, 不用"会议进程 / 席位状态 / 逐轮" 之类的旧导航
    assert "圆桌讨论" in template
    assert "等待开会" in template
    assert "agent-card" in template
    assert "每轮发言" in template
    assert "运行日志" in template
    assert "全市场热点链路" in template
    assert "不降级为单票分析" in template
    assert "speakerGrid" in template
    assert "turnCounter" in template
    assert "appendSystemTurn" in template
    assert "addLogTurn" in template
    assert "runLog" in template
    assert "logCounter" in template
    # 当前设计用 drawer 切换审计 / 记忆 / 日志 / 设置, 不再使用 page-tabs
    assert 'data-drawer="audit"' in template
    assert 'data-drawer="memory"' in template
    assert 'data-drawer="logs"' in template
    assert 'data-drawer="settings"' in template
    assert "aria-selected" in template
    assert "setActivePage" in template
    assert "ticker_coverage" in template
    assert "逐票覆盖" in template
    assert "collection_meta" in template
    assert "排名池" in template
    assert "入围池" in template
    assert "返回候选" in template
    assert "入围候选全采集" in template
    assert "覆盖策略" in template
    assert "compactSpeech" in template
    assert "seat-quote" in template
    assert "round-seat-quote" in template
    assert "roundtableMap" in template
    assert "evidenceBoard" in template
    assert "证据看板" in template
    assert "syncRoundSeat(ev, status)" in template
    assert "renderEvidenceBoard(ev)" in template
    assert "data_quality" in template
    assert "qualityPanel" in template
    assert "quality-methods" in template
    assert "quality-actions" in template
    assert "intent_meta" in template
    assert "intentPanel" in template
    assert "renderIntentMeta" in template
    assert "数据进度" in template
    assert "sourcePlan" in template
    assert "renderSourcePlan" in template
    assert "renderProgressPlan" in template
    assert "renderProgressFromItems" in template
    assert "updateCollectionStepsFromItems(ev.items || [], ev.status || 'ok', ev.data_scope || '')" in template
    assert "dataScope === 'sector_etf'" in template
    assert "progress-row" in template
    assert "新对话" in template
    assert "清空记忆" not in template
    assert "/api/memory/clear" not in template
    assert "conversation_id" in template
    assert "/api/rt/preview" in template
    assert "previewRoute()" in template
    assert "previewBtn" in template
    assert "/api/rt/demo" not in template
    assert "runDemo()" not in template
    assert "demoBtn" not in template
    assert "按 Enter 预检" in template
    assert "允许真实采集" in template
    assert 'id="liveArm"' in template
    assert 'id="liveConfirm"' not in template
    assert "ALLOW_LIVE_DATA" not in template
    assert "isLiveRunArmed()" in template
    assert "live_confirmed" in template
    assert "live_unlock_code" not in template
    assert "liveArm.checked = false" in template
    assert "允许真实采集" in template
    assert "liveUnlockHint" in template
    assert "live_confirmed: Boolean(options.liveConfirmed)" in template
    assert "onclick=" not in template
    assert "addEventListener('click', newConversation)" in template
    assert "addEventListener('click', runAudit)" in template
    assert "数据源审计已锁定" in template
    assert "setActivePage('meeting')" in template
    assert "正式采集已锁定" in template
    assert "勾选" in template
    assert "成本护栏" in template
    assert "默认只预检，正式分析需解锁" in template
    assert 'data-quick="demo"' not in template
    assert 'data-quick="preview"' in template
    assert "日期规则" in template
    assert "tradeDateSourceLabel" in template
    assert "layoutRoundSeats" in template
    assert "phaseLabelShort" in template
    assert "function classToken" in template
    assert "classToken(item.status || 'ok')" in template
    assert "正式发送后采集" in template
    assert "成本护栏" in template
    assert "默认只预检，正式分析需解锁" in template
    assert "记忆预检" in template
    assert "当前对话没有可召回记忆" in template
    assert "本地缓存就绪度" in template
    assert "readinessStatusLabel" in template


# ═══════════════════════════════════════════════════════════════
#  Conversation history API (/api/conversations)
# ═══════════════════════════════════════════════════════════════


@pytest.fixture
def conversation_client():
    """A FastAPI test client with same-origin headers (CSRF middleware is
    permissive on the loopback test host) and a private memory.jsonl so we
    don't perturb other tests.
    """
    return TestClient(app, headers={"Origin": "http://testserver"})


@pytest.fixture
def seed_conversations(tmp_path, monkeypatch):
    """Seed two distinct conversations directly into the store and return
    the conversation ids so tests can assert against them.
    """
    from advanced_trading_agent.agents.memory_agent import MemoryStore

    monkeypatch.setenv("ATA_MEMORY_PATH", str(tmp_path / "memory.jsonl"))
    from advanced_trading_agent.config import config

    old_path = config.get("memory_path")
    config.update({"memory_path": str(tmp_path / "memory.jsonl")})
    store = MemoryStore()
    for cid, qs in {
        "conv-A": [("A1", "2026-07-15T09:00:00"), ("A2", "2026-07-15T10:00:00")],
        "conv-B": [
            ("B1", "2026-07-15T11:00:00"),
            ("B2", "2026-07-15T12:00:00"),
            ("B3", "2026-07-15T13:00:00"),
        ],
    }.items():
        for q, ts in qs:
            store.store_conversation(
                question=q,
                answer=f"answer for {q}",
                trade_date="2026-07-15",
                target_type="ticker",
                target="X",
                conversation_id=cid,
            )
    # Pin created_at for deterministic ordering
    entries = store.load()
    cid_order = {"conv-A": [], "conv-B": []}
    for e in entries:
        cid = e.get("conversation_id")
        if cid in cid_order:
            idx = len(cid_order[cid])
            if idx < len(cid_order[cid]) + 10:
                e["created_at"] = (
                    f"2026-07-15T{10 + cid_order[cid].count(cid):02d}:00:00"
                )
                cid_order[cid].append(cid)
    store._write_index_entries(entries)

    yield {"ids": ["conv-A", "conv-B"]}

    config.update({"memory_path": old_path})


def test_api_list_returns_seeded_conversations(conversation_client, seed_conversations):
    response = conversation_client.get("/api/conversations")
    assert response.status_code == 200
    payload = response.json()
    assert "items" in payload
    ids = {it["id"] for it in payload["items"]}
    assert ids == {"conv-A", "conv-B"}
    # Sorted by last_active desc → B (newest) first
    assert payload["items"][0]["id"] == "conv-B"
    counts = {it["id"]: it["count"] for it in payload["items"]}
    assert counts == {"conv-A": 2, "conv-B": 3}
    for it in payload["items"]:
        assert it["title"]
        assert it["first_active"]
        assert it["last_active"]
        assert isinstance(it["trade_dates"], list)


def test_api_get_returns_qa_detail(conversation_client, seed_conversations):
    response = conversation_client.get("/api/conversations/conv-A")
    assert response.status_code == 200
    items = response.json()["items"]
    # Two entries, oldest first
    assert [it["question"] for it in items] == ["A1", "A2"]
    for it in items:
        assert set(it.keys()) == {"ts", "role", "question", "answer", "trade_date"}
        assert it["answer"].startswith("answer for ")
        assert it["trade_date"] == "2026-07-15"
        assert it["ts"]


def test_api_delete_removes_conversation(conversation_client, seed_conversations):
    # Sanity: A is currently there
    list_resp = conversation_client.get("/api/conversations")
    assert "conv-A" in {it["id"] for it in list_resp.json()["items"]}

    response = conversation_client.delete("/api/conversations/conv-A")
    assert response.status_code == 204
    assert response.text == ""

    # Now A is gone, B remains
    list_resp = conversation_client.get("/api/conversations")
    remaining = {it["id"] for it in list_resp.json()["items"]}
    assert "conv-A" not in remaining
    assert "conv-B" in remaining


def test_api_delete_unknown_id_returns_404(conversation_client, seed_conversations):
    response = conversation_client.delete("/api/conversations/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert "detail" in body
    assert "does-not-exist" in body["detail"] or "not found" in body["detail"].lower()


def test_api_get_unknown_id_returns_empty(conversation_client, seed_conversations):
    response = conversation_client.get("/api/conversations/no-such-conv")
    assert response.status_code == 200
    assert response.json() == {"items": []}


def test_api_list_isolates_conversations(conversation_client, seed_conversations):
    """Regression guard: A and B must not leak entries into each other."""
    a = conversation_client.get("/api/conversations/conv-A").json()["items"]
    b = conversation_client.get("/api/conversations/conv-B").json()["items"]
    assert [it["question"] for it in a] == ["A1", "A2"]
    assert [it["question"] for it in b] == ["B1", "B2", "B3"]
    assert not any("B" in it["question"] for it in a)
    assert not any("A" in it["question"] for it in b)
