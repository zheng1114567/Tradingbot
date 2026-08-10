from __future__ import annotations

import json
import logging
import sys
from types import ModuleType, SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import advanced_trading_agent.data_agent.cache_readiness as cache_readiness
from advanced_trading_agent.data_agent.scanner import ScanResult
from advanced_trading_agent.roundtable.roundtable_engine import (
    RoundtableStatus,
)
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
from advanced_trading_agent.web.security import client_ip_from_headers


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """每个测试前后重置 per-IP 限流器, 避免全量运行时 rt/data 桶被前序测试占满
    造成 429 flake."""
    console._RATE_LIMITER.reset()
    yield
    console._RATE_LIMITER.reset()


# ── 确认 gate (ADR-0019) 两段式 helper ─────────────────────
# run_roundtable 的 market_hotspot 分支已拆分: 准备段产出
# confirmation_requested 后停止, 续流段带 session_token 才跑圆桌。
# 旧测试大多只关心“最终事件流”, 用 _run_market_hotspot_two_phase
# 先拿 token 再续流, 合并两段事件返回。


class _FakeDataPrepAgent:
    """DataPrepReactAgent 替身: 直接返回 ready 报告, 不碰 LLM."""

    def __init__(self, *args, **kwargs):
        pass

    def prepare(self, question, trade_date=None, **kwargs):
        from advanced_trading_agent.agents.data_prep_agent import DataPrepReport

        return (
            DataPrepReport(
                status="ready",
                coverage_score=90,
                domains_covered=["行情"],
                gaps=[],
                degraded=[],
                summary="数据就绪",
            ),
            [],
        )


@pytest.fixture
def mock_data_prep_agent(monkeypatch):
    """mock 掉 DataPrepReactAgent, 让准备段快速产出 ready 报告 (不调 LLM)."""
    monkeypatch.setattr(
        "advanced_trading_agent.agents.data_prep_agent.DataPrepReactAgent",
        lambda *a, **k: _FakeDataPrepAgent(),
    )


def _run_market_hotspot_two_phase(q: str, trade_date: str, **kwargs):
    """chat-first: 市场热点自动续流 (准备段后直接跑圆桌), 返回全部事件.

    名称保留 (历史两段式), 但 confirmation gate 已移除 — 现在一次
    run_roundtable 就会把准备段 + 圆桌段事件都产出来.
    """
    return list(console.run_roundtable(q, trade_date=trade_date, **kwargs))


def _family_max_requests(family: str) -> int:
    """Return the configured max_requests for ``family`` (rt/data/write/default).

    Tests use this to stay in lockstep with ``RateLimiter.DEFAULT_LIMITS`` /
    env overrides — bumping the cap no longer requires editing every test.
    """
    window, max_req = console._RATE_LIMITER._limits[family]
    assert window == 60.0, "tests assume 60-second window"
    return max_req


@pytest.fixture(autouse=True)
def _clear_thread_llm_overrides():
    """每个测试前后清 thread LLM provider/model override.

    ``_thread_llm_overrides`` 是模块级 dict, 前序测试若设置了 provider/model
    override 且未清, 会泄漏到后序测试 (LLMClient 现在会消费它)."""
    from advanced_trading_agent.llm.client import (
        clear_thread_llm_overrides,
    )

    clear_thread_llm_overrides()
    yield
    clear_thread_llm_overrides()


# 2026-08-05: safe_error_message 在 25cf71e 被从 web/security.py 移除
# (并发 reset 后的清理), 但 test_safe_error_message_redacts_common_secret_values
# 还在引用. 模块级 try-import 让 test 集合能 collect, 失败测试单独 skip.
try:
    from advanced_trading_agent.web.security import safe_error_message  # noqa: E402

    _SAFE_ERROR_MESSAGE_AVAILABLE = True
except ImportError:
    _SAFE_ERROR_MESSAGE_AVAILABLE = False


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


def test_accumulate_run_stats_counts_tool_call_records():
    """tool_call 原始记录也应计入 metadata，避免前端显示工具调用 0。"""
    result = SimpleNamespace(
        raw_messages=[
            {"source": "Market_Agent", "token_usage": {"prompt_tokens": 3, "completion_tokens": 4}},
            {"type": "tool_call", "source": "Market_Agent", "tool_calls": [{"name": "get_sector_rank"}]},
            {"type": "tool_call", "source": "Risk_Agent", "tool_calls": [{"name": "get_etf_spot_detail"}, {"name": "web_search"}]},
        ]
    )

    stats = console._accumulate_run_stats(result)

    assert stats["tokens_total"] == 7
    assert stats["tool_calls_total"] == 3
    assert stats["data_integrity"] == 0.5


def test_accumulate_run_stats_uses_real_fields():
    """审计 P1-3: tool_calls_total / data_integrity 读 result 真实字段。

    Task 1 落地后引擎把 ToolCallRecord + data_status 写进 result；这里断言
    统计不再硬编码 0.5 / 不数 raw_messages 里根本不存在的 tool_call 记录。
    """
    result = SimpleNamespace(
        raw_messages=[
            {
                "type": "ToolCallRecord",
                "source": "Market_Agent",
                "tool_calls": ["get_sector_rank", "get_capital_flow"],
            },
            {
                "type": "ToolCallRecord",
                "source": "Event_Agent",
                "tool_calls": ["web_search"],
            },
            {
                "source": "Market_Agent",
                "token_usage": {"prompt_tokens": 3, "completion_tokens": 4},
            },
        ],
        tool_calls_total=3,
        data_status={
            "Market_Agent": "ok",
            "Event_Agent": "insufficient",
            "Analysis_Agent": "ok",
            "Risk_Agent": "ok",
        },
    )

    stats = console._accumulate_run_stats(result)

    assert stats["tool_calls_total"] == 3
    assert stats["data_integrity"] == 0.75, stats["data_integrity"]  # 3/4 ok
    assert stats["tokens_total"] == 7  # 真实 token_usage 累加


def test_verdict_metadata_engine_is_langgraph(monkeypatch):
    """审计 P1-3: verdict metadata 不得再写死 autogen (当前已是 LangGraph 引擎)。"""

    class _FakeRoundtable:
        def run_stream(self, **_kwargs):
            async def _gen():
                yield (
                    "result",
                    SimpleNamespace(
                        etf_recommendations=[],
                        verdict="最终保留半导体。",
                        summary="半导体轮动。",
                        disclaimer="不构成交易建议。",
                        warnings=[],
                        llm_provider="deepseek",
                        model="deepseek-chat",
                        mode="market_hotspot_roundtable",
                        status=RoundtableStatus.COMPLETED,
                        raw_messages=[],
                        agent_outputs=[],
                        error_code="",
                        termination_reason="converged",
                        risk_veto_alternatives=[],
                        final_decision="RECOMMEND",
                        pressure="upgrade",
                        top_sectors=[{"sector": "半导体", "score": 8}],
                        gainers=[],
                        tool_calls_total=0,
                        data_status={},
                    ),
                )

            return _gen()

    monkeypatch.setattr(
        "advanced_trading_agent.roundtable.market_hotspot.MarketHotspotRoundtable",
        lambda: _FakeRoundtable(),
    )
    events = list(
        console._run_market_hotspot_roundtable(
            "市场热点", trade_date="2026-07-15", data_context="ctx", data_items=[]
        )
    )
    verdict = next(e for e in events if e["type"] == "verdict")
    assert verdict["metadata"]["roundtable_engine"] == "langgraph"
    assert verdict["metadata"]["autogen_requested"] is False

def test_extract_tickers_plural_preserves_order():
    """审计 P0-1: 复数提取全部代码 (单只 `_extract_ticker` 只取第一个)。"""
    assert console._extract_tickers("对比 512480.SH 和 513310.SH 谁好") == [
        "512480.SH",
        "513310.SH",
    ]
    assert console._extract_tickers("今天热点") == []
    assert console._extract_tickers("512480.SH 512480.SH") == ["512480.SH"]
    # 裸代码也提取 (与 _extract_ticker 的 bare 分支一致)
    assert console._extract_tickers("512480 和 513310 对比") == [
        "512480.SH",
        "513310.SH",
    ]


def test_cold_cache_defaults_to_live_fallback(monkeypatch):
    """默认路径: 冷缓存也要启动后台构建并继续实时补抓。"""
    scan_calls: list[str] = []
    bg_calls: list[str] = []
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._is_scan_cache_cold",
        lambda td: True,
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._ensure_bg_cache_build",
        lambda td: bg_calls.append(td),
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console.require_llm_api_key",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._stream_build_cache_progress",
        lambda td: iter(()),
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._scan_market_hotspots",
        lambda td: scan_calls.append(td) or (None, {}),
    )

    evs = list(console.run_roundtable("今天热点板块", trade_date="2026-08-07"))

    assert bg_calls == ["2026-08-07"], "冷缓存仍应后台构建"
    assert scan_calls == ["2026-08-07"], "默认应继续走实时补抓兜底"
    assert not any(e["type"] == "data_not_ready" for e in evs)



def test_data_status_endpoint(monkeypatch):
    """数据就绪轮询端点 (审计 P1-2): 冷→ready False, 热→ready True。"""
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._is_scan_cache_cold",
        lambda td: True,
    )
    client = TestClient(app, headers={"Origin": "http://testserver"})
    r = client.get("/api/v1/roundtable/data-status?trade_date=2026-08-07")
    assert r.status_code == 200
    assert r.json()["data"]["ready"] is False

    monkeypatch.setattr(
        "advanced_trading_agent.web.console._is_scan_cache_cold",
        lambda td: False,
    )
    r2 = client.get("/api/v1/roundtable/data-status?trade_date=2026-08-07")
    assert r2.status_code == 200
    assert r2.json()["data"]["ready"] is True


def test_is_scan_cache_cold_ignores_optional_stale(monkeypatch):
    """用户反馈 (2026-08-10): 8/7 必需数据在 + 可选 news/etf_spot TTL 过期 →
    不算冷。凌晨请求历史日不能被新闻 30 分钟 TTL 卡成 data_not_ready。
    """
    from advanced_trading_agent.data_agent.data_coordinator import ArtifactStatus

    def fake_resolve(*args, **kwargs):
        return SimpleNamespace(
            statuses=[
                ArtifactStatus("sector_ranking", "fresh"),  # 必需, 在
                ArtifactStatus("limit_up", "fresh"),
                ArtifactStatus("risk", "fresh"),
                ArtifactStatus("news", "stale"),  # 可选, TTL 过期
                ArtifactStatus("etf_spot", "stale"),  # 可选, TTL 过期
            ],
            refresh_actions=[
                ("news_batch", "2026-08-07"),
                ("etf_spot", "2026-08-07"),
            ],
        )

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.data_coordinator.DataCoordinator.resolve",
        fake_resolve,
    )
    assert console._is_scan_cache_cold("2026-08-07") is False


def test_is_scan_cache_cold_true_when_required_missing(monkeypatch):
    """必需工件 (板块排名) 缺失 → 真冷, 才需要后台构建。"""
    from advanced_trading_agent.data_agent.data_coordinator import ArtifactStatus

    def fake_resolve(*args, **kwargs):
        return SimpleNamespace(
            statuses=[
                ArtifactStatus("sector_ranking", "missing"),  # 必需, 缺失
                ArtifactStatus("limit_up", "fresh"),
                ArtifactStatus("news", "stale"),
            ],
            refresh_actions=[("scan_cache", "2026-08-07")],
        )

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.data_coordinator.DataCoordinator.resolve",
        fake_resolve,
    )
    assert console._is_scan_cache_cold("2026-08-07") is True


def test_out_of_scope_skips_data_prep(monkeypatch):
    """审计 P1-1: 闲聊问题不得触发缓存/数据准备。

    "今天天气怎么样" → intent=open, LLM 重分类仍 unknown, 无量化关键词
    → 直接 System 拒答返回, 不跑 _scan_market_hotspots。
    """
    scan_calls: list[str] = []
    monkeypatch.setattr(
        "advanced_trading_agent.web.console.require_llm_api_key",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._reclassify_open_with_llm",
        lambda q, td, intent, llm: intent,  # 保持 unknown
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._scan_market_hotspots",
        lambda td: scan_calls.append(td) or (None, {}),
    )

    evs = list(console.run_roundtable("今天天气怎么样"))

    assert not scan_calls, "out-of-scope 问题不应触发数据扫描"
    verdict = next(e for e in evs if e["type"] == "verdict")
    assert "暂不回答" in str(verdict.get("text", ""))


def test_out_of_scope_quant_protected_still_analyzes(monkeypatch):
    """含量化关键词的问题不受拒答影响 (走正常流程)。"""
    scan_calls: list[str] = []
    monkeypatch.setattr(
        "advanced_trading_agent.web.console.require_llm_api_key",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._is_scan_cache_cold",
        lambda td: False,
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._reclassify_open_with_llm",
        lambda q, td, intent, llm: console._make_intent(
            "market_hotspot", reason="测试"
        ),
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._scan_market_hotspots",
        lambda td: scan_calls.append(td) or (None, {"items": []}),
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._stream_build_cache_progress",
        lambda td: iter(()),
    )

    class _FakePrep:
        def prepare(self, q, trade_date, domains, semantic):
            return SimpleNamespace(
                coverage_score=80,
                status="ready",
                gaps=[],
                degraded=False,
                summary="ok",
                model_dump=lambda: {},
            )

    monkeypatch.setattr(
        "advanced_trading_agent.agents.data_prep_agent.DataPrepReactAgent",
        lambda: _FakePrep(),
    )

    evs = list(console.run_roundtable("今天大盘怎么样"))

    assert scan_calls, "含量化关键词的问题应正常扫描"
    assert not any(
        e["type"] == "verdict" and "暂不回答" in str(e.get("text", "")) for e in evs
    )


def test_client_ip_from_headers_ignores_untrusted_x_forwarded_for():
    """Regression: spoofed XFF must not bypass per-IP rate limiting by default."""

    request = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.10"),
        headers={"x-forwarded-for": "198.51.100.99"},
    )

    assert client_ip_from_headers(request) == "203.0.113.10"


def test_client_ip_from_headers_honors_xff_only_for_trusted_proxy():
    """Trusted proxy deployments may opt in to XFF with explicit CIDR allowlists."""

    request = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-forwarded-for": "198.51.100.99, 127.0.0.1"},
    )

    assert client_ip_from_headers(request, trusted_proxies=["127.0.0.0/8"]) == (
        "198.51.100.99"
    )


def test_dated_market_hotspot_question_still_stays_market_wide():
    meta = _classify_roundtable_intent(
        "分析 2026-07-15 市场热点为什么启动完整多智能体分析: 000001.SZ",
        "2026-07-15",
    )

    assert meta["intent"] == "market_hotspot"
    assert meta["data_scope"] == "market_wide"
    assert meta["ticker"] == "000001.SZ"
    assert meta["route"] == "MarketScanner.scan_and_collect"


def test_bare_etf_code_question_routes_to_exact_etf():
    """用户常写裸 6 位 ETF 代码；应补交易所后缀并优先走单 ETF，不被板块词抢路由。"""
    intent = _classify_roundtable_intent("512480 半导体ETF 技术面如何", "2026-07-30")
    assert intent["ticker"] == "512480.SH"
    assert console._etf_code_from_intent(intent) == "512480.SH"
    assert intent["intent"] == "sector"


def test_etf_code_from_intent():
    etf_intent = _classify_roundtable_intent("512480.SH 现在能买吗", "2026-08-05")
    assert console._etf_code_from_intent(etf_intent) == "512480.SH"
    stock_intent = _classify_roundtable_intent("600519.SH 怎么样", "2026-08-05")
    assert console._etf_code_from_intent(stock_intent) is None
    open_intent = _classify_roundtable_intent("今天大盘怎么样", "2026-08-05")
    assert console._etf_code_from_intent(open_intent) is None


def test_etf_code_question_routes_to_etf_eval(monkeypatch):
    seen = []

    def fake_etf_eval(etf_code, question, trade_date, **kw):
        seen.append(etf_code)
        assert etf_code == "512480.SH"
        yield {"type": "data_start", "data_scope": "etf_eval", "ticker": etf_code}
        yield {"type": "verdict", "text": "ok", "metadata": {"mode": "etf_eval"}}

    monkeypatch.setattr(console, "require_llm_api_key", lambda provider: None)
    monkeypatch.setattr(console, "_run_single_etf_evaluation", fake_etf_eval)
    events = list(run_roundtable("512480.SH", trade_date="2026-08-05"))
    assert seen == ["512480.SH"]
    ds = [e for e in events if e["type"] == "data_start"]
    assert ds and ds[0]["data_scope"] == "etf_eval"


def test_open_question_falls_back_to_recommendation(monkeypatch, mock_data_prep_agent):
    monkeypatch.setattr(console, "require_llm_api_key", lambda provider: None)
    monkeypatch.setattr(console, "_is_scan_cache_cold", lambda td: False)
    monkeypatch.setattr(console, "_stream_build_cache_progress", lambda td: iter(()))
    monkeypatch.setattr(console, "_reclassify_open_with_llm", lambda q, td, i, llm: i)
    monkeypatch.setattr(console, "_scan_market_hotspots", lambda td: (None, {}))
    monkeypatch.setattr(
        console,
        "_run_market_hotspot_roundtable",
        lambda question, **kw: iter(
            [
                {"type": "data_start", "data_scope": "market_wide"},
                {
                    "type": "verdict",
                    "text": "ok",
                    "metadata": {"mode": "market_hotspot"},
                },
            ]
        ),
    )
    events = _run_market_hotspot_two_phase("今天大盘怎么样", "2026-08-05")
    ds = [
        e
        for e in events
        if e["type"] == "data_source" and e.get("data_scope") == "market_wide"
    ]
    assert ds
    assert any(e["type"] == "verdict" for e in events)


def test_agent_stance_event_propagates(monkeypatch, mock_data_prep_agent):
    monkeypatch.setattr(console, "require_llm_api_key", lambda provider: None)
    monkeypatch.setattr(console, "_is_scan_cache_cold", lambda td: False)
    monkeypatch.setattr(console, "_stream_build_cache_progress", lambda td: iter(()))
    monkeypatch.setattr(console, "_scan_market_hotspots", lambda td: (None, {}))
    monkeypatch.setattr(
        console,
        "_run_market_hotspot_roundtable",
        lambda question, **kw: iter(
            [
                {
                    "type": "agent_stance",
                    "items": [{"agent": "Risk", "stance": "block", "summary": "x"}],
                },
                {"type": "verdict", "text": "ok", "metadata": {}},
            ]
        ),
    )
    events = _run_market_hotspot_two_phase("今天有哪些热点板块", "2026-08-05")
    stances = [e for e in events if e["type"] == "agent_stance"]
    assert stances
    assert stances[0]["items"][0]["stance"] == "block"


def test_market_hotspot_query_stays_market_wide(monkeypatch, mock_data_prep_agent):
    cache_ensures = []
    monkeypatch.setattr(console, "_stream_build_cache_progress", lambda td: iter(()))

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
        "advanced_trading_agent.data_agent.data_coordinator.DataCoordinator.resolve",
        lambda self, needs, trade_date=None, **kwargs: (
            cache_ensures.append(trade_date)
            or SimpleNamespace(refresh_actions=[], background_refresh_started=False)
        ),
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console.require_llm_api_key",
        lambda provider: ("test-key", "TEST_API_KEY"),
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._run_market_hotspot_roundtable",
        lambda *args, **kwargs: iter(
            [
                {
                    "type": "agent_speak",
                    "agent": "Market Analyst",
                    "text": "市场热点扫描显示新能源与半导体靠前。",
                    "phase": "discussion",
                    "role": "market",
                    "seat_id": "market",
                    "status": "speaking",
                },
                {
                    "type": "agent_done",
                    "agent": "Market Analyst",
                    "phase": "discussion",
                    "seat_id": "market",
                },
                {
                    "type": "agent_speak",
                    "agent": "Market Risk Analyst",
                    "text": "风险侧维持中性观察。",
                    "phase": "risk",
                    "role": "risk",
                    "seat_id": "risk",
                    "status": "speaking",
                },
                {
                    "type": "agent_done",
                    "agent": "Market Risk Analyst",
                    "phase": "risk",
                    "seat_id": "risk",
                },
                {"type": "verdict", "text": "热点候选: 300750.SZ / 688012.SH"},
            ]
        ),
    )

    events = _run_market_hotspot_two_phase(
        "分析市场热点为什么启动完整多智能体分析: 000001.SZ", "2026-07-15"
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
    assert cache_ensures.count("2026-07-15") >= 1  # 冷检测 + 准备段各 resolve 一次
    assert FakeScanner.calls
    assert FakeScanner.calls[0]["data_mode"] == "live_fallback"
    assert (
        FakeScanner.calls[0]["live_news_fallback"] is False
    )  # 历史日期关闭 live news；行情/资金流仍允许 vendor fallback
    assert FakeScanner.scan_calls
    # scan_and_collect 只被调用一次 (不再因不存在的参数触发 TypeError 重试),
    # live_news 对历史日期关闭 (不尝试刷新外部 API)。
    assert len(FakeScanner.scan_calls) == 1
    assert FakeScanner.scan_calls[0]["live_news"] is False  # 历史日期关闭 live_news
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
    assert not any(
        item["title"] == "处理供应商错误或限流" for item in snapshot["remediation"]
    )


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

    audit = _format_data_quality_audit(
        bundle, {"hot_sectors": [{"sector_name": "新能源"}]}
    )

    assert "候选采集策略" in audit
    assert "全市场排名池 12 只" in audit
    assert "入围 2 只" in audit
    assert "本轮返回 2 只" in audit
    assert "入围候选是否全采集：是" in audit
    assert "采集层：daily, capital_flow, news" in audit


def test_market_data_quality_audit_no_false_missing_when_stages_tagged():
    """Regression: 生产 trace 行带 stage 后, 审计不应再全量误报缺失.

    旧 bug: vendor_router 写出的 trace 行没有 ``stage`` 字段, 审计按
    discovery/shared/ticker 分组全部落空, 导致已采集的方法也被报成缺失,
    覆盖评分被低估 (如 9/16≈56%) 且误报"热点链路方法未完全覆盖".
    """
    from advanced_trading_agent.data_agent.scanner import MarketScanner

    def fake_route(method, **kwargs):
        if method == "get_sector":
            return [{"sector_name": "新能源", "strength_score": 3.0, "change_pct": 2.0}]
        if method == "get_sector_constituents":
            return [{"code": "300750.SZ", "name": "宁德时代"}]
        if method == "get_limit_up_tiers":
            return {
                "first_board": 1,
                "stocks": [{"code": "300750.SZ", "board_count": 1}],
            }
        if method == "get_northbound_top10":
            return [{"code": "300750.SZ", "net_buy": 1e8}]
        if method == "get_dragon_tiger":
            return [{"代码": "300750.SZ"}]
        if method == "get_daily":
            return [{"trade_date": "2026-07-10", "close": 10.0}]
        if method == "get_market_breadth":
            return {"advance_count": 10}
        return []

    scanner = MarketScanner(top_sectors=3, top_n=5, route_fn=fake_route)
    bundle = scanner.scan_and_collect("2026-07-10", top_n=3)
    assert bundle.route_trace

    snapshot = _market_data_quality_snapshot(bundle, {})
    audit = _format_data_quality_audit(bundle, {})

    assert snapshot["coverage_score"] >= 80
    assert snapshot["stage_method_gaps"].get("discovery") is None
    assert "热点链路方法未完全覆盖" not in audit
    assert "缺失方法" not in audit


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


def test_roundtable_preview_rejects_oversized_question():
    q = "x" * (console._MAX_QUESTION_CHARS + 1)
    client = TestClient(app, headers={"Origin": "http://testserver"})
    response = client.get(
        "/api/v1/roundtable/preview",
        params={"q": q, "trade_date": "2026-07-15"},
    )

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["message"] == (
        f"q must be at most {console._MAX_QUESTION_CHARS} characters."
    )
    assert error["details"]["error"] == "question_too_long"


def test_sector_etf_live_events_keep_etf_data_scope(tmp_path, monkeypatch):
    from advanced_trading_agent.agents.memory_agent import MemoryStore
    from advanced_trading_agent.config import config

    old_path = config.get("memory_path")
    config.update({"memory_path": str(tmp_path / "memory.jsonl")})
    monkeypatch.setattr(
        console,
        "_runtime_context_status",
        lambda: {"memory": {"entries": 0}},
    )
    analyze_calls = []

    # 2026-08-08: sector 分支接入圆桌 — mock 板块→ETF 注入与圆桌执行
    monkeypatch.setattr(
        console,
        "_sector_etf_override",
        lambda sector, td: {
            "code": "512480.SH",
            "name": "半导体ETF",
            "sector": sector,
            "score": 6.5,
            "evidence": {
                "sector": sector,
                "verdict": "可关注",
                "reasons": ["ETF映射有效"],
                "risks": [],
                "primary_etf": {"code": "512480.SH", "name": "半导体ETF"},
            },
        },
    )

    def fake_roundtable(question, **kwargs):
        analyze_calls.append(
            {
                "question": question,
                "trade_date": kwargs.get("trade_date"),
                "etf_override": kwargs.get("etf_override"),
            }
        )
        yield {
            "type": "agent_speak",
            "agent": "Market_Agent",
            "text": "板块证据显示可关注。",
            "role": "Market_Agent",
            "phase": "discussion",
            "ts": "2026-07-24T00:00:00Z",
        }
        yield {
            "type": "etf_recommendation",
            "items": [{"code": "512480.SH", "name": "半导体ETF"}],
            "disclaimer": "不构成交易建议。",
            "fallback": False,
            "warnings": [],
        }
        yield {
            "type": "verdict",
            "text": "## 板块分析\n半导体可关注。",
            "metadata": {"final_decision": "RECOMMEND", "pressure": "upgrade"},
        }

    monkeypatch.setattr(console, "_run_market_hotspot_roundtable", fake_roundtable)

    try:
        events = list(
            run_roundtable(
                "半导体板块为什么不好？",
                trade_date="2026-07-24",
                conversation_id="conv-sector",
            )
        )
        entries = MemoryStore().get_conversation("conv-sector")
    finally:
        config.update({"memory_path": old_path})
    data_events = [event for event in events if event["type"] == "data_source"]
    joined = json.dumps(data_events, ensure_ascii=False)

    assert data_events
    assert all(event.get("data_scope") == "sector_etf" for event in data_events)
    assert not any(
        str(event.get("event_id", "")).startswith("data:ticker:") for event in events
    )
    assert "ETF日线" in joined
    assert "个股日线" not in joined
    assert "候选逐票" not in joined
    # 圆桌链路被调用, 且注入了板块 ETF 上下文
    assert analyze_calls, "sector 分支应调用圆桌"
    assert analyze_calls[0]["etf_override"]["code"] == "512480.SH"
    verdicts = [e for e in events if e["type"] == "verdict"]
    assert verdicts and verdicts[0]["metadata"]["mode"] == "sector_etf"
    assert len(entries) == 1
    assert entries[0]["question"] == "半导体板块为什么不好？"


def test_market_hotspot_verdict_persists_to_conversation_history(
    tmp_path, monkeypatch, mock_data_prep_agent
):
    from advanced_trading_agent.agents.memory_agent import MemoryStore
    from advanced_trading_agent.config import config

    old_path = config.get("memory_path")
    config.update({"memory_path": str(tmp_path / "memory.jsonl")})
    monkeypatch.setattr(console, "require_llm_api_key", lambda provider: None)
    monkeypatch.setattr(console, "_is_scan_cache_cold", lambda td: False)
    monkeypatch.setattr(console, "_stream_build_cache_progress", lambda td: iter(()))
    monkeypatch.setattr(console, "_knowledge_snippets", lambda question: [])
    monkeypatch.setattr(console, "_collect_data", lambda question, td: ("ctx", []))
    monkeypatch.setattr(
        console,
        "_run_market_hotspot_roundtable",
        lambda *args, **kwargs: iter(
            [
                {
                    "type": "verdict",
                    "text": "## 市场热点\n\n半导体和机器人进入观察池。",
                    "metadata": {"mode": "market_hotspot_roundtable"},
                }
            ]
        ),
    )

    try:
        events = _run_market_hotspot_two_phase(
            "今天市场热点", "2026-07-15", conversation_id="conv-ui-history"
        )
        entries = MemoryStore().get_conversation("conv-ui-history")
    finally:
        config.update({"memory_path": old_path})

    assert any(event["type"] == "verdict" for event in events)
    assert len(entries) == 1
    assert entries[0]["question"] == "今天市场热点"
    assert "半导体和机器人进入观察池" in entries[0]["answer"]
    assert entries[0]["trade_date"] == "2026-07-15"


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
    monkeypatch.setattr(console, "_stream_build_cache_progress", lambda td: iter(()))

    client = TestClient(
        app,
        headers={
            "Origin": "http://testserver",
        },
    )
    endpoint = "/api/v1/roundtable/audit"
    get_response = client.get(endpoint, params={"trade_date": "2026-07-15"})
    # Without live_confirmed, audit is locked
    locked_response = client.post(
        endpoint,
        json={"trade_date": "2026-07-15", "live_confirmed": False},
    )
    assert console._LIVE_RUN_LOCK.acquire(blocking=False)
    try:
        busy_response = client.post(
            endpoint,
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
        endpoint,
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


def test_data_audit_rejects_invalid_trade_date_before_scan(monkeypatch):
    """Invalid audit dates must fail before live hotspot scanning starts."""

    scan_calls = []

    def fail_scan_market_hotspots(td):
        scan_calls.append(td)
        raise AssertionError(
            "market hotspot scan should not run for invalid trade_date"
        )

    monkeypatch.setattr(console, "_scan_market_hotspots", fail_scan_market_hotspots)
    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    try:
        for trade_date in ("not-a-date", "2026-99-99", "x" * 5000):
            response = client.post(
                "/api/v1/roundtable/audit",
                json={"trade_date": trade_date, "live_confirmed": True},
            )
            assert response.status_code == 400
            error = response.json()["error"]
            assert error["message"] == "trade_date must be a valid YYYY-MM-DD date."
            assert error["details"]["error"] == "invalid_trade_date"
        assert scan_calls == []
    finally:
        console._RATE_LIMITER.reset()


def test_roundtable_run_rejects_invalid_trade_date_before_costly_work(monkeypatch):
    """Invalid run dates must fail before the roundtable worker starts."""

    run_calls = []

    def fail_run_roundtable(q, **kwargs):
        run_calls.append(kwargs.get("trade_date"))
        raise AssertionError("roundtable should not run for invalid trade_date")

    monkeypatch.setattr(console, "run_roundtable", fail_run_roundtable)
    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    try:
        for trade_date in ("not-a-date", "2026-99-99", "x" * 5000):
            response = client.post(
                "/api/v1/roundtable/run",
                json={
                    "q": "分析市场热点",
                    "trade_date": trade_date,
                    "live_confirmed": True,
                },
            )
            assert response.status_code == 400
            error = response.json()["error"]
            assert error["details"]["error"] == "invalid_trade_date"
        assert run_calls == []
    finally:
        console._RATE_LIMITER.reset()


def test_roundtable_preview_rejects_invalid_trade_date():
    """Invalid preview dates must fail with 400 instead of flowing to intent."""

    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    try:
        response = client.get(
            "/api/v1/roundtable/preview",
            params={"q": "分析市场热点", "trade_date": "2026-99-99"},
        )
        assert response.status_code == 400
        error = response.json()["error"]
        assert error["details"]["error"] == "invalid_trade_date"
    finally:
        console._RATE_LIMITER.reset()


def test_roundtable_run_accepts_then_streams(monkeypatch):
    """chat-first: POST /run 排队返回 JSON, GET /stream 流式出事件."""
    calls = []

    def fake_run_roundtable(*args, **kwargs):
        calls.append((args, kwargs))
        return iter([{"type": "verdict", "text": "ok"}])

    monkeypatch.setattr(console, "run_roundtable", fake_run_roundtable)
    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    try:
        # POST 必须返回 JSON accepted (不再直接吐 SSE, 不再要求 live_confirmed)
        run_response = client.post(
            "/api/v1/roundtable/run",
            json={
                "message": "分析市场热点",
                "trade_date": "2026-07-15",
                "conversation_id": "conv_test",
            },
        )
        assert run_response.status_code == 200
        body = run_response.json()
        assert body["ok"] is True
        assert body["data"]["conversation_id"] == "conv_test"

        # 随后 GET /stream 消费 pending 并翻译成前端事件词汇
        stream_response = client.get(
            "/api/v1/roundtable/stream", params={"conversation_id": "conv_test"}
        )
        assert stream_response.status_code == 200
        assert "conversation_started" in stream_response.text
        assert '"type": "verdict"' in stream_response.text
        assert "final_reply" in stream_response.text
        assert calls == [
            (
                ("分析市场热点",),
                {
                    "trade_date": "2026-07-15",
                    "conversation_id": "conv_test",
                    "provider": None,
                    "model": None,
                    "api_key": None,
                    "session_token": None,
                    "data_provider": None,
                    "data_model": None,
                },
            )
        ]
    finally:
        console._RATE_LIMITER.reset()



def test_live_roundtable_endpoint_rejects_oversized_question(monkeypatch):
    def fail_run_roundtable(*args, **kwargs):
        raise AssertionError("run_roundtable should not run for oversized q")

    monkeypatch.setattr(console, "run_roundtable", fail_run_roundtable)
    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    try:
        response = client.post(
            "/api/v1/roundtable/run",
            json={
                "q": "x" * (console._MAX_QUESTION_CHARS + 1),
                "trade_date": "2026-07-15",
                "live_confirmed": True,
            },
        )
    finally:
        console._RATE_LIMITER.reset()

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["message"] == (
        f"q must be at most {console._MAX_QUESTION_CHARS} characters."
    )
    assert error["details"]["error"] == "question_too_long"


def test_run_roundtable_rejects_oversized_question_before_costly_work(monkeypatch):
    monkeypatch.setattr(
        console,
        "_classify_roundtable_intent",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("intent classification should not run for oversized q")
        ),
    )

    events = list(run_roundtable("x" * (console._MAX_QUESTION_CHARS + 1)))

    assert events == [
        {
            "type": "error",
            "message": f"q must be at most {console._MAX_QUESTION_CHARS} characters.",
            "error": "question_too_long",
        }
    ]


def test_v1_roundtable_run_uses_rt_rate_limit(monkeypatch):
    """Regression: v1 roundtable endpoint must use the expensive rt limiter."""

    monkeypatch.setattr(console, "run_roundtable", lambda *args, **kwargs: iter([]))
    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    rt_cap = _family_max_requests("rt")
    try:
        responses = [
            client.post(
                "/api/v1/roundtable/run",
                json={"q": "分析市场热点", "live_confirmed": False},
            )
            for _ in range(rt_cap + 1)
        ]
        assert all(r.status_code != 429 for r in responses[:rt_cap])
        assert responses[rt_cap].status_code == 429
        retry_after = int(responses[rt_cap].headers["Retry-After"])
        assert 0 < retry_after <= 60
    finally:
        console._RATE_LIMITER.reset()


def test_cache_refresh_uses_data_rate_limit(monkeypatch):
    """Regression: data refresh must be limited like other expensive endpoints."""

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.build_cache.build",
        lambda *args, **kwargs: "data/local_cache",
    )
    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    data_cap = _family_max_requests("data")
    try:
        responses = [
            client.post(
                "/api/v1/data/cache/refresh",
                json={"trade_date": "2026-07-15", "live_confirmed": True},
            )
            for _ in range(data_cap + 1)
        ]
        assert all(r.status_code != 429 for r in responses[:data_cap])
        assert responses[data_cap].status_code == 429
        assert "data" in responses[data_cap].text
    finally:
        console._RATE_LIMITER.reset()


def test_cache_refresh_rejects_non_integer_cache_days(monkeypatch):
    """Invalid cache_days must fail before the expensive cache builder runs."""

    def fail_build(*args, **kwargs):
        raise AssertionError("build_cache.build should not run for invalid cache_days")

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.build_cache.build", fail_build
    )
    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    try:
        response = client.post(
            "/api/v1/data/cache/refresh",
            json={
                "trade_date": "2026-07-15",
                "live_confirmed": True,
                "cache_days": "not-an-integer",
            },
        )
    finally:
        console._RATE_LIMITER.reset()

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["message"] == "cache_days must be an integer between 1 and 365."
    assert error["details"]["error"] == "invalid_cache_days"


def test_cache_refresh_rejects_out_of_range_cache_days(monkeypatch):
    """cache_days must stay bounded to avoid accidental oversized refreshes."""

    def fail_build(*args, **kwargs):
        raise AssertionError("build_cache.build should not run for invalid cache_days")

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.build_cache.build", fail_build
    )
    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    try:
        for cache_days in (0, -1, 366):
            response = client.post(
                "/api/v1/data/cache/refresh",
                json={
                    "trade_date": "2026-07-15",
                    "live_confirmed": True,
                    "cache_days": cache_days,
                },
            )
            assert response.status_code == 400
            error = response.json()["error"]
            assert (
                error["message"] == "cache_days must be an integer between 1 and 365."
            )
            assert error["details"]["error"] == "invalid_cache_days"
    finally:
        console._RATE_LIMITER.reset()


def test_cache_refresh_rejects_invalid_trade_date_before_cache_build(monkeypatch):
    """Invalid cache refresh dates should fail before trading-calendar/cache work."""

    def fail_build(*args, **kwargs):
        raise AssertionError("build_cache.build should not run for invalid trade_date")

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.build_cache.build", fail_build
    )
    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    try:
        for trade_date in ("not-a-date", "2026-99-99", "x" * 5000):
            response = client.post(
                "/api/v1/data/cache/refresh",
                json={"trade_date": trade_date, "live_confirmed": True},
            )
            assert response.status_code == 400
            error = response.json()["error"]
            assert error["message"] == "trade_date must be a valid YYYY-MM-DD date."
            assert error["details"]["error"] == "invalid_trade_date"
    finally:
        console._RATE_LIMITER.reset()


def test_legacy_cache_refresh_redirect_uses_data_rate_limit():
    """Regression: legacy cache refresh entrypoint must share the data limiter."""

    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    data_cap = _family_max_requests("data")
    try:
        responses = [
            client.post(
                "/api/cache/refresh",
                json={"trade_date": "2026-07-15", "live_confirmed": True},
                follow_redirects=False,
            )
            for _ in range(data_cap + 1)
        ]
        assert all(r.status_code != 429 for r in responses[:data_cap])
        assert responses[data_cap].status_code == 429
        assert "data" in responses[data_cap].text
    finally:
        console._RATE_LIMITER.reset()


def test_scan_stream_uses_data_rate_limit(monkeypatch):
    """Regression: scan stream triggers live scans/vendor calls and must be limited."""

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.trading_calendar.session_state",
        lambda trade_date: {
            "date": "2026-07-15",
            "is_session": False,
            "reason": "weekend",
            "previous_session": "2026-07-11",
            "next_session": "2026-07-16",
        },
    )
    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    data_cap = _family_max_requests("data")
    try:
        responses = [client.get("/api/v1/scan/stream") for _ in range(data_cap + 1)]
        assert all(r.status_code != 429 for r in responses[:data_cap])
        assert responses[data_cap].status_code == 429
        assert "data" in responses[data_cap].text
    finally:
        console._RATE_LIMITER.reset()


def test_data_health_uses_data_rate_limit(monkeypatch):
    """Regression: data health probes upstream vendors and must be limited."""

    async def _fake_async_health(trade_date=None):
        return {"overall_status": "ok", "coverage": {}}

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.data_health._run_data_source_health_async",
        _fake_async_health,
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.trading_calendar.session_state",
        lambda trade_date: {
            "date": "2026-07-15",
            "is_session": True,
            "reason": "",
            "previous_session": "2026-07-14",
            "next_session": "2026-07-16",
        },
    )
    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    data_cap = _family_max_requests("data")
    try:
        responses = [client.get("/api/v1/data/health") for _ in range(data_cap + 1)]
        assert all(r.status_code != 429 for r in responses[:data_cap])
        assert responses[data_cap].status_code == 429
        assert "data" in responses[data_cap].text
    finally:
        console._RATE_LIMITER.reset()


def test_dynamic_conversation_delete_is_write_limited():
    """Dynamic destructive routes should be classified without limiting GET."""

    limiter = console._RATE_LIMITER
    legacy_path = "/api/conversations/security-test-id"
    v1_path = "/api/v1/roundtable/conversations/security-test-id"

    assert limiter.is_limited_path(legacy_path, "DELETE")
    assert limiter._family_for(legacy_path) == "write"
    assert not limiter.is_limited_path(legacy_path, "GET")
    assert limiter.is_limited_path(v1_path, "DELETE")
    assert limiter._family_for(v1_path) == "write"
    assert not limiter.is_limited_path(v1_path, "GET")


def test_trusted_host_rejects_unknown_host():
    """TrustedHostMiddleware must stay enabled for Host-header hardening."""

    response = TestClient(app).get("/healthz", headers={"Host": "evil.example.com"})
    assert response.status_code == 400


def test_body_size_limit_rejects_oversized_content_length():
    """Application-level body limit must reject oversized Content-Length."""

    client = TestClient(app, headers={"Origin": "http://testserver"})
    response = client.get(
        "/api/v1/system/status",
        headers={"Content-Length": str(1_048_577)},
    )
    assert response.status_code == 413


def test_safe_error_message_redacts_common_secret_values():
    if not _SAFE_ERROR_MESSAGE_AVAILABLE:
        pytest.skip("safe_error_message 不在 web.security (25cf71e 移除)")
    fake_api_key = "sk-" + "test-secret-should-not-echo"
    message = safe_error_message(
        RuntimeError(
            f"provider failed OPENAI_API_KEY={fake_api_key} "
            "Authorization: Bearer abcdefghijklmnop"
        )
    )

    assert fake_api_key not in message
    assert "abcdefghijklmnop" not in message
    assert "<redacted-secret>" in message


def test_roundtable_stream_error_redacts_exception_secrets(monkeypatch):
    """SSE error events must not echo secret-looking exception text."""

    fake_api_key = "sk-" + "test-secret-should-not-echo"
    fake_header_key = "sk-" + "request-header-should-not-echo"

    def fail_roundtable(*args, **kwargs):
        raise RuntimeError(f"boom {fake_api_key}")

    monkeypatch.setattr(console, "run_roundtable", fail_roundtable)
    console._RATE_LIMITER.reset()
    client = TestClient(app, headers={"Origin": "http://testserver"})
    try:
        run_response = client.post(
            "/api/v1/roundtable/run",
            json={"message": "分析市场热点", "conversation_id": "conv-redact"},
            headers={"X-LLM-API-Key": fake_header_key},
        )
        assert run_response.status_code == 200
        response = client.get(
            "/api/v1/roundtable/stream", params={"conversation_id": "conv-redact"}
        )
    finally:
        console._RATE_LIMITER.reset()

    assert response.status_code == 200
    assert fake_api_key not in response.text
    assert fake_header_key not in response.text
    assert "<redacted-secret>" in response.text


def test_cache_refresh_error_redacts_exception_secrets(monkeypatch):
    """JSON error payloads must also redact f-string exception text."""

    fake_api_key = "sk-" + "test-secret-should-not-echo"

    def fail_build(*args, **kwargs):
        raise RuntimeError(f"cache failed {fake_api_key}")

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.build_cache.build", fail_build
    )
    client = TestClient(app, headers={"Origin": "http://testserver"})
    response = client.post(
        "/api/v1/data/cache/refresh",
        json={"trade_date": "2026-07-15", "live_confirmed": True},
    )

    assert response.status_code == 500
    assert fake_api_key not in response.text
    assert "<redacted-secret>" in response.text


def test_cache_refresh_error_logs_redact_exception_secrets(monkeypatch, caplog):
    """Web handler logs must not leak secret-like exception text."""

    fake_api_key = "sk-" + "web-console-secret-should-not-log"
    fake_bearer = "Bearer " + "web-console-token-should-not-log"

    def fail_build(*args, **kwargs):
        raise RuntimeError(f"cache failed {fake_api_key}; Authorization: {fake_bearer}")

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.build_cache.build", fail_build
    )
    client = TestClient(app, headers={"Origin": "http://testserver"})
    with caplog.at_level(logging.ERROR, logger=console.logger.name):
        response = client.post(
            "/api/v1/data/cache/refresh",
            json={"trade_date": "2026-07-15", "live_confirmed": True},
        )

    assert response.status_code == 500
    assert fake_api_key not in response.text
    assert fake_bearer not in response.text
    assert fake_api_key not in caplog.text
    assert fake_bearer not in caplog.text
    assert "<redacted-secret>" in response.text
    assert "<redacted-secret>" in caplog.text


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

    assert any(
        event["type"] == "error" and "no apikey" in event["message"] for event in events
    )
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


def test_market_hotspot_yields_agent_speaking_sse(monkeypatch):
    """The market-hotspot SSE stream must surface an ``agent_speaking``
    marker (per-agent "正在发言" pulse) BEFORE the corresponding
    ``agent_speak`` text event arrives. This is what lets the dashboard
    show the user the system is alive while the LLM is still generating.
    """

    # Build a fake roundtable whose async stream yields the same shape
    # BaseRoundtableEngine.run_stream() emits.
    class _FakeRoundtable:
        def __init__(self):
            self.run_stream_called = False

        def run_stream(self, **_kwargs):
            self.run_stream_called = True

            async def _gen():
                yield ("speaking", {"agent": "Market_Agent"})
                yield ("speaking", {"agent": "Analysis_Agent"})
                yield (
                    "speak",
                    {
                        "agent": "Market_Agent",
                        "text": "半导体动量强。",
                        "call_id": "call-1",
                        "model": "deepseek-chat",
                        "token_usage": {},
                        "ts": "2026-07-15T10:00:00Z",
                    },
                )
                yield (
                    "speak",
                    {
                        "agent": "Analysis_Agent",
                        "text": "动量因子支持。",
                        "call_id": "call-2",
                        "model": "deepseek-chat",
                        "token_usage": {},
                        "ts": "2026-07-15T10:00:01Z",
                    },
                )
                yield ("status", {"status": "completed"})
                # Result that the web console will pick up.
                yield (
                    "result",
                    SimpleNamespace(
                        etf_recommendations=[],
                        verdict="最终保留半导体。",
                        summary="半导体轮动。",
                        disclaimer="不构成交易建议。",
                        warnings=[],
                        llm_provider="deepseek",
                        model="deepseek-chat",
                        mode="market_hotspot_roundtable",
                        status=RoundtableStatus.COMPLETED,
                        raw_messages=[],
                        # MarketHotspotRoundtableResult 契约字段
                        agent_outputs=[],
                        error_code="",
                        termination_reason="converged",
                        risk_veto_alternatives=[],
                        final_decision="RECOMMEND",
                        pressure="upgrade",
                    ),
                )

            return _gen()

    fake_rt = _FakeRoundtable()
    monkeypatch.setattr(
        "advanced_trading_agent.roundtable.market_hotspot."
        "MarketHotspotRoundtable",
        lambda: fake_rt,
    )

    events = list(
        console._run_market_hotspot_roundtable(
            "市场热点",
            trade_date="2026-07-15",
            data_context="ctx",
            data_items=[],
        )
    )

    assert fake_rt.run_stream_called, "stream variant should be used"
    speaking_events = [e for e in events if e["type"] == "agent_speaking"]
    assert len(speaking_events) == 2
    assert speaking_events[0]["agent"] == "Market Agent"
    assert speaking_events[1]["agent"] == "Analysis Agent"
    # The speaking marker for an agent arrives before its speak marker.
    agent_first_speaking = {
        e["agent"]: next(
            i
            for i, ev in enumerate(events)
            if ev["type"] == "agent_speaking" and ev["agent"] == e["agent"]
        )
        for e in speaking_events
    }
    agent_first_speak = {
        e["agent"]: next(
            i
            for i, ev in enumerate(events)
            if ev["type"] == "agent_speak" and ev["agent"] == e["agent"]
        )
        for e in events
        if e["type"] == "agent_speak"
    }
    for agent in agent_first_speaking:
        assert agent_first_speaking[agent] < agent_first_speak[agent], (
            f"{agent}: speaking must arrive before speak"
        )
    assert {e.get("call_id") for e in events if e["type"] == "agent_speak"} == {
        "call-1",
        "call-2",
    }
    # Final etf_recommendation + verdict still arrive.
    assert any(e["type"] == "etf_recommendation" for e in events)
    assert any(e["type"] == "verdict" for e in events)


def test_market_hotspot_hard_risk_vetoes_blocked_picks(monkeypatch):
    """硬风控兜底: risk_lists 中退市/ST 的 ETF 从推荐剔除并标记 warnings.

    AGENTS.md §3.1 — 代码层硬风控不可覆盖。圆桌推荐后 web 层再执行
    hard_risk.check_all, HARD_VETO 的 pick 不得出现在 etf_recommendation。
    """
    from advanced_trading_agent.roundtable.market_hotspot import (
        ETFRecommendation,
    )

    blocked_code = "588000.SH"

    class _FakeRoundtable:
        def run_stream(self, **_kwargs):
            async def _gen():
                yield ("status", {"status": "completed"})
                yield (
                    "result",
                    SimpleNamespace(
                        etf_recommendations=[
                            ETFRecommendation(
                                code=blocked_code,
                                name="科创芯片",
                                sector="半导体",
                                rank=1,
                            ),
                            ETFRecommendation(
                                code="159915.SZ",
                                name="创业ETF",
                                sector="创业板",
                                rank=2,
                            ),
                        ],
                        verdict="两只候选。",
                        summary="两只候选。",
                        disclaimer="不构成交易建议。",
                        warnings=[],
                        llm_provider="deepseek",
                        model="deepseek-chat",
                        mode="market_hotspot_roundtable",
                        status=RoundtableStatus.COMPLETED,
                        raw_messages=[],
                        agent_outputs=[],
                        error_code="",
                        termination_reason="converged",
                        risk_veto_alternatives=[],
                        final_decision="RECOMMEND",
                        pressure="upgrade",
                    ),
                )

            return _gen()

    monkeypatch.setattr(
        "advanced_trading_agent.roundtable.market_hotspot."
        "MarketHotspotRoundtable",
        lambda: _FakeRoundtable(),
    )
    # 冻结数据准备: 返回含退市列表的 risk_lists
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._collect_market_hotspot_data",
        lambda td, **kwargs: (
            [],
            [],
            [{"code": blocked_code, "name": "科创芯片", "sector": "半导体"}],
            {
                "st_status": [],
                "suspended": [],
                "delisting": [blocked_code],
            },
        ),
    )

    events = list(
        console._run_market_hotspot_roundtable(
            "市场热点",
            trade_date="2026-07-15",
            data_context="ctx",
            data_items=[],
        )
    )

    rec_events = [e for e in events if e["type"] == "etf_recommendation"]
    assert rec_events, "etf_recommendation 必须产出"
    codes = [item["code"] for item in rec_events[0]["items"]]
    assert blocked_code not in codes, (
        f"退市 ETF {blocked_code} 不应出现在推荐里, got {codes}"
    )
    assert "159915.SZ" in codes
    assert rec_events[0]["risk_veto"] is True
    assert any(
        "hard_risk_veto" in w and blocked_code in w for w in rec_events[0]["warnings"]
    )
    # verdict 卡也应带 veto 标记
    verdict_events = [e for e in events if e["type"] == "verdict"]
    assert verdict_events
    assert verdict_events[0]["metadata"]["risk_veto"] is True


def test_console_security_defaults_and_removed_destructive_routes_continued(
    monkeypatch,
):
    client = TestClient(
        app,
        headers={
            "Origin": "http://testserver",
        },
    )

    assert client.get("/api/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200
    assert client.post("/api/memory/clear").status_code == 404
    assert client.get("/api/rt/demo", params={"q": "分析市场热点"}).status_code == 404


def test_csrf_allows_same_origin_with_port_and_rejects_cross_origin(monkeypatch):
    client = TestClient(app)

    same_origin = client.post(
        "/api/v1/roundtable/run",
        json={"q": "分析市场热点", "live_confirmed": False},
        headers={
            "Host": "testserver:8000",
            "Origin": "http://testserver:8000",
        },
    )
    cross_origin = client.post(
        "/api/v1/roundtable/run",
        json={"q": "分析市场热点", "live_confirmed": False},
        headers={
            "Host": "testserver:8000",
            "Origin": "http://evil.example",
        },
    )

    assert same_origin.status_code == 200
    # chat-first: live gate 已移除, POST 返回 accepted JSON (不再 locked)
    assert "conversation_id" in same_origin.text
    assert cross_origin.status_code == 403


@pytest.mark.xfail(
    strict=False,
    reason="legacy v6.5 console.js 快照 — chat-first v6.6 已拆为 ES 模块 (main.js/chat.js/...), base.html 不再引用 console.js; 新契约由 test_frontend_backend_contract.py 覆盖",
)
def test_roundtable_template_keeps_only_real_agent_speech_and_uses_pages():
    """v6.5: chat-first rewrite — 圆桌过程折叠到「深度思考」里, 总结由 SystemAgent 给."""
    template = TEMPLATES.get_template("base.html").render()
    assert 'rel="icon"' in template
    # v6.5.10+: cache buster ?v=X 强制 reload, 避免浏览器缓存旧版本
    assert 'src="/static/console.js?v=6.5.11" defer' in template
    assert "\n  <script>\n" not in template
    template += "\n" + (console.static_dir / "console.js").read_text(encoding="utf-8")

    # 圆桌事件 → turn 渲染链路
    assert "addAgentCard(ev)" in template
    assert "if (_cleanText.trim())" in template
    assert "addAgentCard(_ev2)" in template
    assert "if (!text.trim()) return;" in template
    assert "正在读取数据源、交叉核对上下文并形成观点" not in template
    assert (
        "setPhase(ev.phase || fallbackAgentPhase(ev.agent, ev.label), 'active')"
        in template
    )
    assert "agentLooksLikeRisk" not in template
    assert "eventSlug(ev)" in template
    # 兼容: 旧 DOM 容器还在, 但走 .v6-legacy-block 隐藏
    assert "v6-legacy-block" in template
    assert "speakerGrid" in template  # 兼容 (旧 JS 引用)
    assert "turnCounter" in template
    assert "appendSystemTurn" in template
    assert "addLogTurn" in template
    assert "runLog" in template
    assert "logCounter" in template
    # v6.5: 深度思考折叠 + SystemAgent 总结 + welcome 居中对话框
    assert "深度思考" in template  # base.html hint 或 console.js 都行
    assert "addRoundHeader" in template
    assert "deep-think" in template
    assert "summary-report" in template
    assert "appendChatSummary" in template
    assert "appendUserBubble" in template
    assert "hideWelcome" in template
    assert "showWelcome" in template
    assert "initColCollapse" in template
    assert "initWelcome" in template
    assert "chatWelcome" in template
    assert "welcome-composer" in template
    assert "collapseLeftBtn" in template
    assert "collapseRightBtn" in template
    assert "recallLeftBtn" in template
    assert "recallRightBtn" in template
    # 路线判定 + 阶段指示
    assert "phase-track-mini" in template
    assert "stageTitle" in template
    assert "sessionSummary" in template
    assert "activeSpeaker" in template  # 兼容 (旧 JS 引用)
    # 旧 v6.2 时代快照 — 不再是主 UI 元素, 不再断言
    # (每轮发言 / 圆桌讨论 / 等待开会 / 运行日志 等 v6.5 都不展示)
    # v6.2: audit / logs drawer 已下线 (hint-only, 入口已迁到三栏);
    # memory / settings drawer 仍保留 (右栏历史对话全部→ + 顶栏设置 icon).
    assert 'data-drawer="memory"' in template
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
    # v6.2: 圆桌席位用 .round-seat-summary (短总结) + .round-seat-stance (立场 chip),
    # 不再在席位上展示全文. .seat-quote 仍保留给 speaker-grid (兼容老 selector)
    assert "round-seat-summary" in template
    assert "round-seat-stance" in template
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
    assert (
        "updateCollectionStepsFromItems(ev.items || [], ev.status || 'ok', ev.data_scope || '')"
        in template
    )
    assert "dataScope === 'sector_etf'" in template
    assert "progress-row" in template
    assert "新对话" in template
    # v3.x: 复盘 tab + 抽屉都有「清空记忆」按钮 + 二次确认 dialog
    assert "清空记忆" in template
    assert "/api/v1/memory/clear" in template
    assert "clearMemoryConfirm" in template
    assert "conversation_id" in template
    assert "/api/v1/roundtable/preview" in template
    assert "/api/v1/roundtable/run" in template
    assert "/api/v1/roundtable/audit" in template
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
    assert "const s = classToken(it.stance || 'caution')" in template
    assert "const decCls = classToken(a.decision || 'unknown')" in template
    assert "const actCls = classToken(a.action || 'unknown')" in template
    assert (
        "['local_cache', 'akshare', 'eastmoney', 'mootdx'].includes(vendorId)"
        in template
    )
    assert 'class="kpi is-${status}"' not in template
    assert 'class="risk-row is-${status}"' not in template
    assert 'class="data-source-row-v5 is-${status}"' not in template
    assert "正式发送后采集" in template
    assert "成本护栏" in template
    assert "默认只预检，正式分析需解锁" in template
    assert "记忆预检" in template
    assert "当前对话没有可召回记忆" in template
    assert "本地缓存就绪度" in template
    assert "readinessStatusLabel" in template


@pytest.mark.xfail(
    strict=False,
    reason="legacy v6.5 console.js 快照 — chat-first v6.6 已拆为 ES 模块, console.js 物理删除; 新契约见 test_frontend_backend_contract.py",
)
def test_console_rendering_supports_neutral_gray_state():
    """Round 2 UI must render NEUTRAL separately from WATCH."""
    js = (console.static_dir / "console.js").read_text(encoding="utf-8")
    css = (console.static_dir / "app.css").read_text(encoding="utf-8")

    assert "industry_quality: ['industry_quality', 'Industry Quality'" in js
    assert "etf_microstructure: ['etf_microstructure', 'ETF Microstructure'" in js
    assert "dec === '中性' || dec === 'NEUTRAL'" in js
    assert "? 'is-neutral'" in js
    assert ".round-seat.is-neutral" in css
    assert ".v5-decision-badge.is-neutral" in css
    assert "#6c757d" in css


# ═══════════════════════════════════════════════════════════════
#  Conversation history API (/api/conversations)
# ═══════════════════════════════════════════════════════════════


@pytest.fixture
def conversation_client(monkeypatch):
    """A FastAPI test client with same-origin headers (CSRF middleware is
    permissive on the loopback test host) and a private memory.jsonl so we
    don't perturb other tests.
    """
    return TestClient(
        app,
        headers={
            "Origin": "http://testserver",
        },
    )


def _api_payload(response):
    body = response.json()
    return body.get("data", body)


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
    response = conversation_client.get("/api/v1/roundtable/conversations")
    assert response.status_code == 200
    payload = _api_payload(response)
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
    response = conversation_client.get("/api/v1/roundtable/conversations/conv-A")
    assert response.status_code == 200
    items = _api_payload(response)["items"]
    # Two entries, oldest first
    assert [it["question"] for it in items] == ["A1", "A2"]
    for it in items:
        assert set(it.keys()) == {"ts", "role", "question", "answer", "trade_date"}
        assert it["answer"].startswith("answer for ")
        assert it["trade_date"] == "2026-07-15"
        assert it["ts"]


def test_api_delete_removes_conversation(conversation_client, seed_conversations):
    # Sanity: A is currently there
    list_resp = conversation_client.get("/api/v1/roundtable/conversations")
    assert "conv-A" in {it["id"] for it in _api_payload(list_resp)["items"]}

    response = conversation_client.delete("/api/v1/roundtable/conversations/conv-A")
    assert response.status_code == 204
    assert response.text == ""

    # Now A is gone, B remains
    list_resp = conversation_client.get("/api/v1/roundtable/conversations")
    remaining = {it["id"] for it in _api_payload(list_resp)["items"]}
    assert "conv-A" not in remaining
    assert "conv-B" in remaining


def test_api_delete_unknown_id_returns_404(conversation_client, seed_conversations):
    response = conversation_client.delete(
        "/api/v1/roundtable/conversations/does-not-exist"
    )
    assert response.status_code == 404
    body = response.json()
    message = body.get("error", {}).get("message") or body.get("detail", "")
    assert "not found" in message.lower()


def test_api_get_unknown_id_returns_empty(conversation_client, seed_conversations):
    response = conversation_client.get("/api/v1/roundtable/conversations/no-such-conv")
    assert response.status_code == 200
    assert _api_payload(response) == {"items": []}


def test_api_list_isolates_conversations(conversation_client, seed_conversations):
    """Regression guard: A and B must not leak entries into each other."""
    a = _api_payload(
        conversation_client.get("/api/v1/roundtable/conversations/conv-A")
    )["items"]
    b = _api_payload(
        conversation_client.get("/api/v1/roundtable/conversations/conv-B")
    )["items"]
    assert [it["question"] for it in a] == ["A1", "A2"]
    assert [it["question"] for it in b] == ["B1", "B2", "B3"]
    assert not any("B" in it["question"] for it in a)
    assert not any("A" in it["question"] for it in b)


# ═══════════════════════════════════════════════════════════════
# SSE contract — 前后端事件字段一致性 (v1.2 audit fix 2026-08-04)
# 这些测试锁定 ``run_roundtable`` 发给前端的 SSE 事件形状, 防止"前端
# 显示'未知路线' / agent 发言全被过滤 / cost 估算永远 fallback"这类
# 后端少字段的契约漂移再次溜过 code review。
# ═══════════════════════════════════════════════════════════════


@pytest.fixture
def ticker_roundtable_runtime(monkeypatch):
    """Reuse the FakeWorkflow/FakeTradingSystem harness so we can assert on
    the live ``run_roundtable`` events emitted for the ticker intent.
    """
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._classify_roundtable_intent",
        lambda q, td: {
            "intent": "ticker",
            "label": "单票分析",
            "ticker": "000001.SZ",
            "sector": None,
            "data_scope": "ticker",
            "route": "DataAgent.run",
            "data_plan": ["日线行情", "资金流", "新闻事件", "因子", "风控"],
            "reason": "测试 mock: 强制 ticker intent",
        },
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._runtime_context_status",
        lambda: {"memory": {}, "knowledge_base": {}},
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._knowledge_snippets",
        lambda question: [],
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console.require_llm_api_key",
        lambda provider: ("test-key", "TEST_API_KEY"),
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._collect_data",
        lambda question, td: (
            "标的数据 000001.SZ",
            [{"name": "标的数据 000001.SZ", "status": "ok", "count": 1}],
        ),
    )
    monkeypatch.setattr(
        "advanced_trading_agent.web.console._persist_conversation_history",
        lambda *args, **kwargs: None,
    )

    class _FakeWorkflow:
        def stream(self, state):
            yield {"System Init": {}}
            yield {
                "Market Agent": {
                    "market_report": "市场代理认为数据可以进入观察，但仍要看成交额和事件持续性。",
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
                "system_rubric": {
                    "total_score": 6,
                    "recommendation_floor": "观察",
                },
                "round2_state": {},
            }

    class _FakeTradingSystem:
        def __init__(self, *args, **kwargs):
            self.workflow = _FakeWorkflow()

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

    fake_module = ModuleType("advanced_trading_agent.graph.workflow")
    fake_module.TradingSystem = _FakeTradingSystem
    monkeypatch.setitem(
        sys.modules,
        "advanced_trading_agent.graph.workflow",
        fake_module,
    )
    return _FakeTradingSystem


def test_roundtable_intent_meta_event_carries_full_shape(ticker_roundtable_runtime):
    """``renderIntentMeta`` / ``renderProgressPlan`` consume ``label``,
    ``reason``, ``data_plan``, ``target`` and ``trade_date``. Without them
    the front-end shows the static "未知路线 / 等待路线判定" placeholders.
    """
    events = list(run_roundtable("分析 000001.SZ", trade_date="2026-07-15"))
    intent_events = [e for e in events if e["type"] == "intent_meta"]
    assert intent_events
    intent = intent_events[0]
    assert intent["label"] == "单票分析"
    assert intent["reason"]
    assert intent["data_plan"] == [
        "日线行情",
        "资金流",
        "新闻事件",
        "因子",
        "风控",
    ]
    assert intent["target"] == "000001.SZ"  # sector None, ticker present
    assert intent["trade_date"] == "2026-07-15"
    # route / intent / data_scope kept for backwards compat with the old shape
    assert intent["route"] == "DataAgent.run"
    assert intent["data_scope"] == "ticker"


def test_roundtable_session_meta_event_carries_memory_summary(
    ticker_roundtable_runtime, monkeypatch
):
    """``renderSessionMeta`` writes ``ev.memory.conversation_entries`` into
    the top-bar memory pill. Empty memory must be ``0`` (not undefined)
    so the pill renders a number, not the static dash.
    """
    events = list(run_roundtable("分析 000001.SZ", trade_date="2026-07-15"))
    session_events = [e for e in events if e["type"] == "session_meta"]
    assert session_events
    session = session_events[0]
    assert "memory" in session
    assert isinstance(session["memory"], dict)
    assert "conversation_entries" in session["memory"]
    assert isinstance(session["memory"]["conversation_entries"], int)
    assert session["memory"]["conversation_entries"] >= 0


# ── 数据层性能优化 · 批次 1: 消除重复扫描 ──────────────────────
# 目标: 同一 market_hotspot 请求内 scanner.scan 只跑 1 次;
# _etf_trend_quality 缓存优先, 单 ETF 评估路径不再二次拉 ETF 日线。


def test_collect_market_hotspot_data_reuses_scan_results(monkeypatch):
    """传入 scan_results/scan_context/risk_lists 时不再创建 scanner 全量扫描."""
    import advanced_trading_agent.data_agent.scanner as _scanner_mod
    import advanced_trading_agent.data_agent.sector_etf as _sector_etf_mod

    scan_calls: list[str] = []

    class _FrozenScanner:
        def __init__(self, *args, **kwargs):
            pass

        def scan(self, trade_date):
            scan_calls.append(trade_date)
            raise AssertionError(
                "scanner.scan must be skipped with reused scan_results"
            )

        def collect_shared_data(self, trade_date):
            raise AssertionError(
                "collect_shared_data must be skipped with provided risk_lists"
            )

    select_calls: list[tuple] = []

    class _FakeSelector:
        def __init__(self, *args, **kwargs):
            pass

        def select(self, trade_date, **kwargs):
            select_calls.append((trade_date, kwargs))
            return []

    monkeypatch.setattr(_scanner_mod, "MarketScanner", _FrozenScanner)
    monkeypatch.setattr(_sector_etf_mod, "SectorETFSelector", _FakeSelector)

    scan_results = [
        ScanResult(
            "688001.SH",
            "芯片A",
            "hot_sector",
            "半导体",
            9.0,
            "热板",
            extra={"all_sectors": ["半导体"]},
        ),
    ]
    scan_context = {"hot_sectors": [{"sector_name": "半导体", "change_pct": 3.2}]}
    risk_lists = {"st_status": [], "suspended": [], "delisting": []}

    top_sectors, gainers, etf_pool, out_risk = console._collect_market_hotspot_data(
        "2026-07-15",
        scan_results=scan_results,
        scan_context=scan_context,
        risk_lists=risk_lists,
    )

    assert scan_calls == []
    assert out_risk == risk_lists
    assert select_calls[0][0] == "2026-07-15"
    assert select_calls[0][1]["scan_results"] is scan_results
    assert select_calls[0][1]["scan_context"] == scan_context
    # 聚合仍基于复用的 scan_results (同一份扫描结果), 不重新扫描
    assert top_sectors[0]["sector"] == "半导体"
    assert top_sectors[0]["change_pct"] == 3.2


def test_collect_market_hotspot_data_scans_when_no_reuse(monkeypatch):
    """不传 scan_results → 保持旧行为: 自建 scanner 全量扫描 (向后兼容)."""
    import advanced_trading_agent.data_agent.scanner as _scanner_mod
    import advanced_trading_agent.data_agent.sector_etf as _sector_etf_mod

    scan_calls: list[str] = []

    class _FakeScanner:
        def __init__(self, *args, **kwargs):
            self._last_scan_context = {
                "hot_sectors": [{"sector_name": "半导体", "change_pct": 1.0}]
            }

        def scan(self, trade_date):
            scan_calls.append(trade_date)
            return [
                ScanResult(
                    "688001.SH",
                    "芯片A",
                    "hot_sector",
                    "半导体",
                    9.0,
                    "热板",
                    extra={"all_sectors": ["半导体"]},
                )
            ]

        def collect_shared_data(self, trade_date):
            return {"risk": {"st_status": [], "suspended": [], "delisting": []}}

    class _FakeSelector:
        def __init__(self, *args, **kwargs):
            pass

        def select(self, trade_date, **kwargs):
            return []

    monkeypatch.setattr(_scanner_mod, "MarketScanner", _FakeScanner)
    monkeypatch.setattr(_sector_etf_mod, "SectorETFSelector", _FakeSelector)

    top_sectors, gainers, etf_pool, risk_lists = console._collect_market_hotspot_data(
        "2026-07-15"
    )

    assert scan_calls == ["2026-07-15"]
    assert risk_lists == {"st_status": [], "suspended": [], "delisting": []}
    assert top_sectors[0]["sector"] == "半导体"


def test_run_market_hotspot_with_events_forwards_scan_inputs(monkeypatch):
    """with_events 入口把 scan_bundle / scan_context 透传给 _run_market_hotspot_roundtable."""
    calls: list[tuple] = []

    def fake_rt(q, **kwargs):
        calls.append((q, kwargs))
        yield {"type": "agent_done", "agent": "Market_Agent", "phase": "discussion"}

    monkeypatch.setattr(console, "_run_market_hotspot_roundtable", fake_rt)

    bundle = object()
    scan_context = {"hot_sectors": [{"sector_name": "半导体"}]}
    events = list(
        console._run_market_hotspot_roundtable_with_events(
            "q",
            "2026-07-15",
            "ctx",
            [],
            "conv-1",
            None,
            None,
            None,
            scan_bundle=bundle,
            scan_context=scan_context,
        )
    )
    assert events, "fake roundtable events should flow through"
    assert calls[0][0] == "q"
    assert calls[0][1]["scan_bundle"] is bundle
    assert calls[0][1]["scan_context"] == scan_context


def test_run_market_hotspot_roundtable_forwards_scan_inputs(monkeypatch):
    """_run_market_hotspot_roundtable 把 scan_bundle 拆成 scan_results/risk_lists 传给 collector."""

    class _FakeRoundtable:
        def run_stream(self, **_kwargs):
            async def _gen():
                yield ("status", {"status": "completed"})
                yield (
                    "result",
                    SimpleNamespace(
                        etf_recommendations=[],
                        verdict="ok",
                        summary="ok",
                        disclaimer="d",
                        warnings=[],
                        llm_provider="p",
                        model="m",
                        mode="market_hotspot_roundtable",
                        status=RoundtableStatus.COMPLETED,
                        raw_messages=[],
                        agent_outputs=[],
                        error_code="",
                        termination_reason="converged",
                        risk_veto_alternatives=[],
                        final_decision="RECOMMEND",
                        pressure="upgrade",
                    ),
                )

            return _gen()

    monkeypatch.setattr(
        "advanced_trading_agent.roundtable.market_hotspot."
        "MarketHotspotRoundtable",
        lambda: _FakeRoundtable(),
    )

    collected: dict = {}

    def fake_collect(td, **kwargs):
        collected["td"] = td
        collected.update(kwargs)
        return [], [], [], {"st_status": [], "suspended": [], "delisting": []}

    monkeypatch.setattr(console, "_collect_market_hotspot_data", fake_collect)

    bundle = SimpleNamespace(
        results=[
            ScanResult(
                "688001.SH",
                "芯片A",
                "hot_sector",
                "半导体",
                9.0,
                "热板",
                extra={"all_sectors": ["半导体"]},
            )
        ],
        shared_raw={
            "risk": {"st_status": [], "suspended": [], "delisting": ["588000.SH"]}
        },
    )
    scan_context = {"hot_sectors": [{"sector_name": "半导体", "change_pct": 3.2}]}

    events = list(
        console._run_market_hotspot_roundtable(
            "市场热点",
            trade_date="2026-07-15",
            data_context="ctx",
            data_items=[],
            scan_bundle=bundle,
            scan_context=scan_context,
        )
    )

    assert collected["td"] == "2026-07-15"
    assert collected["scan_results"] == bundle.results
    assert collected["scan_context"] == scan_context
    assert collected["risk_lists"] == bundle.shared_raw["risk"]
    assert any(e["type"] == "verdict" for e in events)


def test_run_single_etf_evaluation_reuses_daily_rows_for_trend(monkeypatch):
    """单 ETF 评估: 已拉取的 ETF 日线直接传给 _etf_trend_quality, 不再二次 vendor 调用."""
    import advanced_trading_agent.data_agent.vendor_router as _vr

    from advanced_trading_agent.data_agent.sector_etf import SectorETFSelector

    n = 40
    daily_rows = [
        {
            "trade_date": f"2026-06-{i % 28 + 1:02d}",
            "open": 1.0 + i * 0.1,
            "high": 1.05 + i * 0.1,
            "low": 0.95 + i * 0.1,
            "close": 1.0 + i * 0.1,
            "amount": 100_000_000.0 + i,
        }
        for i in range(n)
    ]

    def fake_route(method, **kwargs):
        if method == "get_etf_daily":
            return daily_rows
        if method in ("get_etf_spot", "get_etf_info"):
            return []
        raise AssertionError(method)

    monkeypatch.setattr(_vr, "route_to_vendor", fake_route)

    trend_calls: list[dict] = []

    def fake_trend(code, daily_rows=None):
        trend_calls.append({"code": code, "daily_rows": daily_rows})
        return 0.9

    monkeypatch.setattr(SectorETFSelector, "_etf_trend_quality", fake_trend)

    roundtable_calls: list[dict] = []

    def fake_roundtable(q, **kwargs):
        roundtable_calls.append(kwargs)
        yield {"type": "verdict", "text": "评估完成", "metadata": {}}

    monkeypatch.setattr(console, "_run_market_hotspot_roundtable", fake_roundtable)

    events = list(
        console._run_single_etf_evaluation("512480.SH", "评估 512480.SH", "2026-07-15")
    )

    assert trend_calls == [{"code": "512480.SH", "daily_rows": daily_rows}]
    assert roundtable_calls[0]["etf_override"]["evidence"]["trend_score"] == 0.9
    assert any(e["type"] == "verdict" for e in events)
