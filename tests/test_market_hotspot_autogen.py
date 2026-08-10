"""Smoke test for MarketHotspotRoundtable.

This test mocks ``_build_llm`` (ADR-0023/0025 LangGraph 引擎) so it does not
require a real LLM API. It validates the parse + ETF-recommendation flow
end-to-end.
"""

from __future__ import annotations

import json
import sys

import pytest

sys.path.insert(0, "src")

from advanced_trading_agent.roundtable.market_hotspot import (  # noqa: E402
    DISCLAIMER,
    MarketHotspotRoundtable,
    MarketHotspotRoundtableResult,
    _is_valid_etf_code,
)
from advanced_trading_agent.roundtable.roundtable_engine import (  # noqa: E402
    RoundtableRunError,
)


class _MockLLM:
    """Fake LLMClient (ADR-0023/0025 mock contract).

    - ``chat(..., response_format=SupervisorRouteDecision)`` → 全派 4 worker。
    - ``chat_stream(messages, max_tokens=4096)`` → 普通 generator, 按
      user message 关键词分派发言内容:
        - 含"最终裁定" → 终裁 JSON (``finalize_text`` 覆盖时用于失败路径)
        - 含"整合以下" → Moderator 提问
        - 含"第一轮独立报告" → 第一轮报告 + stance JSON 块
        - 其他 (第二轮回应) → 简短回应
      yield ("thought", ...) / ("text", ...) 增量, 最后 ``return``
      StopIteration.value dict (content/thought/usage/model)。
    """

    def __init__(self, finalize_text: str | None = None):
        self.model = "mock-llm"
        self._finalize_text = finalize_text

    def chat(self, messages, response_format=None, **kwargs):
        if response_format is not None:
            from advanced_trading_agent.roundtable.schemas import (
                ModeratorFinalVerdict,
                SupervisorRouteDecision,
            )

            if response_format is SupervisorRouteDecision:
                return SupervisorRouteDecision(
                    intent="full_analysis",
                    workers=["market", "event", "analysis", "risk"],
                    mode="full_analysis",
                )
            if self._finalize_text is not None:
                # Markdown 散文裁定 (finalize_text) → 结构化通道失败 → 终裁 JSON 缺失
                raise RuntimeError("markdown verdict (mock)")
            # 2026-08-13: 引擎结构化终裁通道 (ModeratorFinalVerdict) — mock 返回 schema 对象
            return ModeratorFinalVerdict(
                summary="半导体强势, 风险可控",
                verdict="半导体动量和资金面较强, 可列入观察池。本结论不构成交易建议。",
                final_decision="RECOMMEND",
                pressure="upgrade",
                etf_recommendations=[
                    {
                        "code": "512480.SH",
                        "name": "国联安半导体ETF",
                        "reason": "半导体动量最强, 资金面确认",
                    }
                ],
            )
        return "ok"

    def chat_stream(self, messages, max_tokens=4096, tools=None):
        user = "".join(
            str(m.get("content") or "") for m in messages if m.get("role") == "user"
        )
        if "最终裁定" in user:
            if self._finalize_text is not None:
                content = self._finalize_text
            else:
                content = json.dumps(
                    {
                        "summary": "半导体强势, 风险可控",
                        "verdict": "半导体动量和资金面较强, 可列入观察池。本结论不构成交易建议。",
                        "final_decision": "RECOMMEND",
                        "pressure": "upgrade",
                        "etf_recommendations": [
                            {
                                "code": "512480.SH",
                                "name": "国联安半导体ETF",
                                "reason": "半导体动量最强, 资金面确认",
                            },
                            {
                                "code": "159915.SZ",
                                "name": "易方达创业板ETF",
                                "reason": "AI/算力成分占比高",
                            },
                        ],
                    },
                    ensure_ascii=False,
                )
        elif "整合以下" in user:
            content = (
                "整合完成。请各 agent 回应: 1) 半导体动量持续性如何? 2) 主要风险点?"
            )
        elif "第一轮独立报告" in user:
            content = (
                "板块层面: 半导体 / 新能源 / AI 资金流入靠前。\n"
                '{"agent": "Market", "stance": "support", '
                '"data_status": "ok", "summary": "半导体资金面强"}'
            )
        else:
            content = (
                "回应: 半导体动量短期延续, 风险可控。\n"
                '{"agent": "Analysis", "stance": "support", '
                '"data_status": "ok", "summary": "延续"}'
            )
        yield ("thought", "思考中")
        mid = max(len(content) // 2, 1)
        yield ("text", content[:mid])
        yield ("text", content[mid:])
        return {
            "content": content,
            "thought": "思考中",
            "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
            "model": self.model,
        }


def test_is_valid_etf_code():
    assert _is_valid_etf_code("510300.SH") is True
    assert _is_valid_etf_code("159915.SZ") is True
    assert _is_valid_etf_code("510500.SH") is True
    assert _is_valid_etf_code("000001.SZ") is False
    assert _is_valid_etf_code("") is False
    assert _is_valid_etf_code("688981.SH") is False  # STAR market, not ETF


def test_worker_specs_inject_scene_forced_tool_workflow():
    """ADR-0027 接线: include_tool_workflow=True → 4 个分析角色 system prompt
    注入 skill.tool_workflow (场景强制, when→what→how→fallback);
    moderator 不注入 (不调工具, 白名单为空)."""
    rt = MarketHotspotRoundtable()
    specs = rt._worker_specs(
        question="半导体板块怎么样",
        trade_date="2026-08-08",
        top_sectors=[{"sector": "半导体", "score": 8}],
        gainers=[],
        etf_pool=[{"code": "512480.SH", "name": "半导体ETF", "sector": "半导体"}],
    )
    for key in ("market", "event", "analysis", "risk"):
        # 2026-08-12: skill tool_workflow 从"场景强制"演进到"强制前置" (event v1.5.0)
        assert ("场景强制" in specs[key]["sys"]) or ("强制前置" in specs[key]["sys"]), (
            f"{key} system prompt 应注入 ADR-0027 强制 tool_workflow"
        )
        assert "## 工作范式" in specs[key]["sys"], (
            f"{key} system prompt 应含工作范式段落"
        )
    # moderator 不调工具 → include_tool_workflow=False, 注入占位文案
    assert "场景强制" not in specs["moderator"]["sys"]
    assert "无工具约束" in specs["moderator"]["sys"]


def test_roundtable_with_mocked_stream(monkeypatch):
    """用 mock ``_build_llm`` 驱动 LangGraph 圆桌 (ADR-0023/0025),
    验证 parse + ETF 推荐流程端到端。"""
    etf_pool = [
        {
            "code": "512480.SH",
            "name": "国联安半导体ETF",
            "sector": "半导体",
            "score": 8.5,
        },
        {"code": "159915.SZ", "name": "易方达创业板ETF", "sector": "AI", "score": 8.2},
        {
            "code": "510300.SH",
            "name": "华泰柏瑞沪深300ETF",
            "sector": "宽基",
            "score": 5.0,
        },
    ]
    top_sectors = [
        {"sector": "半导体", "score": 8.5, "change_pct": 3.2},
        {"sector": "AI", "score": 8.2, "change_pct": 2.8},
    ]
    gainers = [
        {
            "code": "688981.SH",
            "name": "中芯国际",
            "sector": "半导体",
            "change_pct": 5.5,
        },
        {
            "code": "300750.SZ",
            "name": "宁德时代",
            "sector": "新能源",
            "change_pct": 4.2,
        },
    ]

    rt = MarketHotspotRoundtable(max_turns=8)
    rt._build_llm = lambda: _MockLLM()
    # 无本地缓存时 K线上下文返回空, 不触发网络 (纯离线确定性测试)
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_daily",
        lambda *args, **kwargs: [],
    )

    result = rt.run(
        question="市场热点",
        trade_date="2026-07-30",
        top_sectors=top_sectors,
        gainers=gainers,
        etf_pool=etf_pool,
    )

    assert isinstance(result, MarketHotspotRoundtableResult), f"got {type(result)}"
    assert result.mode == "market_hotspot_roundtable"
    # 5 agents each spoke at least once (2026-07-31 加 Event_Agent)
    sources = {m.get("source") for m in result.raw_messages}
    assert sources >= {
        "Market_Agent",
        "Analysis_Agent",
        "Event_Agent",
        "Auditor_Agent",
        "Risk_Agent",
    }, sources
    # ETF recommendations parsed
    assert len(result.etf_recommendations) >= 1, result.etf_recommendations
    for rec in result.etf_recommendations:
        assert _is_valid_etf_code(rec.code), f"invalid code: {rec.code}"
        assert rec.name
        assert rec.reason
    # Disclaimer present
    assert "不构成交易建议" in result.verdict
    assert DISCLAIMER == result.disclaimer
    # ADR-0018: 终裁 JSON 的机器可读字段透传
    assert result.final_decision == "RECOMMEND"
    assert result.pressure == "upgrade"
    assert result.status.value == "completed"
    # Dialogue records segmented by round
    assert len(result.dialogue_records) >= 4
    print(
        "OK: 5 agents, ETF recs:",
        [(r.code, r.name) for r in result.etf_recommendations],
    )


def test_auditor_json_missing_fails_fast_without_pool_recommendations():
    """ADR-0019: 终裁 JSON 缺失 → ``_parse_output`` 直接抛
    :class:`RoundtableRunError` (moderator_json_missing), 绝不用候选池
    fallback 合成推荐。"""
    rt = MarketHotspotRoundtable(max_turns=8)
    msgs = [
        {"type": "TextMessage", "source": "Market_Agent", "content": "M 发言"},
        {"type": "TextMessage", "source": "Analysis_Agent", "content": "A 发言"},
        {"type": "TextMessage", "source": "Event_Agent", "content": "E 发言"},
        {
            "type": "TextMessage",
            "source": "Auditor_Agent",
            "content": "Auditor free text only, no JSON",
        },
        {"type": "TextMessage", "source": "Risk_Agent", "content": "R 发言"},
    ]
    with pytest.raises(RoundtableRunError) as exc_info:
        rt._parse_output(
            msgs,
            question="市场热点",
            trade_date="2026-07-30",
            top_sectors=[{"sector": "半导体", "score": 8.5}],
            gainers=[],
            etf_pool=[
                {
                    "code": "512480.SH",
                    "name": "国联安半导体ETF",
                    "sector": "半导体",
                    "score": 8.5,
                },
                {
                    "code": "159915.SZ",
                    "name": "易方达创业板ETF",
                    "sector": "AI",
                    "score": 8.2,
                },
            ],
        )

    assert exc_info.value.error_code == "moderator_json_missing"
    assert "Auditor" in exc_info.value.reason


def test_auditor_with_thinking_prose_prelude():
    """Auditor emits thinking + JSON. The extractor should pick the trailing JSON."""
    thinking_prose = """Here's a thinking process:

1. Analyze input: role is Auditor Agent.
2. Constraint 1: select 1-3 ETFs.
3. Constraint 2: must come from pool, else empty array.

Let me reason about {"etf_recommendations": []} as a draft.

Final decision: output the JSON below.

{
  "etf_recommendations": [
    {"code": "510300.SH", "name": "沪深300ETF", "reason": "宽基首选"},
    {"code": "512480.SH", "name": "半导体ETF", "reason": "板块热度靠前"}
  ],
  "verdict": "本结论仅为研究输出, 不构成交易建议。"
}"""

    payload = MarketHotspotRoundtable._extract_auditor_payload(
        [
            {"type": "TextMessage", "source": "Market_Agent", "content": "M"},
            {"type": "TextMessage", "source": "Analysis_Agent", "content": "A"},
            {
                "type": "TextMessage",
                "source": "Auditor_Agent",
                "content": thinking_prose,
            },
            {"type": "TextMessage", "source": "Risk_Agent", "content": "R"},
        ]
    )
    assert "etf_recommendations" in payload, payload
    assert len(payload["etf_recommendations"]) == 2, payload
    codes = [r["code"] for r in payload["etf_recommendations"]]
    assert codes == ["510300.SH", "512480.SH"], codes
    print("OK thinking-prose prelude: payload =", payload)


def test_auditor_with_short_json_general_knowledge():
    """When auditor output is a short JSON (no preamble) it should still parse."""
    short_msg = (
        "经交叉核对, 全渠道数据为空, 仍按通用 A 股 ETF 知识推荐 1 只宽基作为占位输出。\n"
        '{"etf_recommendations": [{"code": "510300.SH", "name": "沪深300ETF", '
        '"reason": "宽基首选作为占位"}], "verdict": "不构成交易建议。"}'
    )
    payload = MarketHotspotRoundtable._extract_auditor_payload(
        [
            {"type": "TextMessage", "source": "Auditor_Agent", "content": short_msg},
        ]
    )
    assert "etf_recommendations" in payload, payload
    assert len(payload["etf_recommendations"]) == 1, payload
    assert payload["etf_recommendations"][0]["code"] == "510300.SH", payload
    print("OK short JSON: payload =", payload)


if __name__ == "__main__":
    test_is_valid_etf_code()
    test_auditor_json_missing_fails_fast_without_pool_recommendations()
    test_auditor_with_thinking_prose_prelude()
    test_auditor_with_short_json_general_knowledge()
    print("\nAll tests passed.")


def test_coerce_etf_recommendations_drops_non_pool_codes():
    """LLM 编造格式合法但不在候选池的 ETF 代码 → 丢弃 (W5c)."""
    from advanced_trading_agent.roundtable.market_hotspot import (
        _coerce_etf_recommendations,
    )

    pool = [
        {"code": "512480.SH", "name": "国联安半导体ETF", "sector": "半导体"},
        {"code": "159915.SZ", "name": "易方达创业板ETF", "sector": "AI"},
    ]
    raw = [
        {"code": "512480.SH", "name": "在池内", "reason": "ok"},
        {"code": "600999.SH", "name": "编造的格式合法代码", "reason": "不在池内"},
        {"code": "159915.SZ", "name": "在池内", "reason": "ok"},
    ]
    recs, is_fallback = _coerce_etf_recommendations(raw, fallback_pool=pool)
    codes = [r.code for r in recs]
    assert codes == ["512480.SH", "159915.SZ"]
    assert "600999.SH" not in codes
    assert is_fallback is False  # 有合法 recs → 走主路径, 不算 fallback


# ── 2026-08-08 ADR-0019: 无有效终裁不得 fallback 造推荐 ───────────────


def test_coerce_etf_recommendations_drops_invalid_recs_without_fallback_pool():
    """raw 全无效 → 返回空列表, 不再用 fallback_pool 造推荐。"""
    from advanced_trading_agent.roundtable.market_hotspot import (
        _coerce_etf_recommendations,
    )

    pool = [
        {
            "code": "512480.SH",
            "name": "国联安半导体ETF",
            "sector": "半导体",
            "score": 8.5,
        },
        {"code": "159915.SZ", "name": "易方达创业板ETF", "sector": "AI", "score": 8.2},
    ]
    recs, is_fallback = _coerce_etf_recommendations(
        [
            {"code": "600999.SH", "name": "编造 1"},
            {"code": "688999.SH", "name": "编造 2"},
        ],
        fallback_pool=pool,
    )
    assert is_fallback is False
    codes = [r.code for r in recs]
    assert codes == []


def test_auditor_markdown_decision_without_json_fails_fast(monkeypatch):
    """ADR-0023/0025: 终裁节点 ``_node_moderator_finalize`` 只接受结构化
    JSON; Markdown 散文裁定 → ``_parse_final_decision`` 抛
    :class:`RoundtableRunError` (moderator_json_missing), 引擎直接失败。"""
    from advanced_trading_agent.roundtable.market_hotspot import (
        MarketHotspotRoundtable,
    )

    rt = MarketHotspotRoundtable(max_turns=8)
    rt._build_llm = lambda: _MockLLM(
        finalize_text="最终决策: WATCH\npressure: neutral\n但没有结构化 JSON"
    )
    # 无本地缓存时 K线上下文返回空, 不触发网络 (纯离线确定性测试)
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_daily",
        lambda *args, **kwargs: [],
    )

    with pytest.raises(RoundtableRunError) as exc_info:
        rt.run(
            question="市场热点",
            trade_date="2026-08-05",
            top_sectors=[{"sector": "半导体", "score": 8.5}],
            gainers=[],
            etf_pool=[
                {
                    "code": "512480.SH",
                    "name": "半导体ETF",
                    "sector": "半导体",
                    "score": 8.5,
                },
                {
                    "code": "159915.SZ",
                    "name": "创业板ETF",
                    "sector": "AI",
                    "score": 8.2,
                },
            ],
        )

    # 终裁节点严格 JSON: 非结构化裁定 → 直接报错, 不降级
    assert exc_info.value.error_code == "moderator_json_missing"


def test_parse_output_auditor_markdown_decision_without_json_raises():
    """直接解析路径也必须 fail-fast: Auditor 散文裁定不能被当成终裁 JSON。"""
    rt = MarketHotspotRoundtable(max_turns=8)
    msgs = [
        {"type": "TextMessage", "source": "Market_Agent", "content": "M 发言"},
        {
            "type": "TextMessage",
            "source": "Auditor_Agent",
            "content": "最终决策: WATCH\npressure: neutral\n没有 JSON 结构",
        },
    ]

    with pytest.raises(RoundtableRunError) as exc_info:
        rt._parse_output(
            msgs,
            question="市场热点",
            trade_date="2026-08-05",
            top_sectors=[],
            gainers=[],
            etf_pool=[
                {
                    "code": "512480.SH",
                    "name": "半导体ETF",
                    "sector": "半导体",
                    "score": 8.5,
                }
            ],
        )
    assert exc_info.value.error_code == "moderator_json_missing"


def test_normal_path_has_is_fallback_false():
    """正常路径: moderator 给了合法 JSON → is_fallback_recommendation=False
    且 status=COMPLETED。"""
    from advanced_trading_agent.roundtable.roundtable_engine import (
        RoundtableStatus,
    )

    rt = MarketHotspotRoundtable(max_turns=8)
    msgs = [
        {"type": "TextMessage", "source": "Market_Agent", "content": "M 发言"},
        {
            "type": "TextMessage",
            "source": "Auditor_Agent",
            "content": json.dumps(
                {
                    "summary": "半导体观察",
                    "verdict": "板块热度靠前。本结论不构成交易建议。",
                    "final_decision": "RECOMMEND",
                    "pressure": "upgrade",
                    "etf_recommendations": [
                        {
                            "code": "512480.SH",
                            "name": "半导体ETF",
                            "reason": "板块热度靠前",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
        },
    ]
    result = rt._parse_output(
        msgs,
        question="市场热点",
        trade_date="2026-08-05",
        top_sectors=[],
        gainers=[],
        etf_pool=[
            {
                "code": "512480.SH",
                "name": "半导体ETF",
                "sector": "半导体",
                "score": 8.5,
            }
        ],
    )

    assert result.is_fallback_recommendation is False
    assert result.status == RoundtableStatus.COMPLETED
    assert result.to_summary_dict()["is_fallback_recommendation"] is False


def test_build_etf_kline_context(monkeypatch):
    from advanced_trading_agent.roundtable.market_hotspot import (
        _build_etf_kline_context,
    )

    rows = [
        {
            "trade_date": "2026-07-08",
            "open": 10.0,
            "high": 10.5,
            "low": 9.8,
            "close": 10.4,
        },
        {
            "trade_date": "2026-07-09",
            "open": 10.4,
            "high": 10.6,
            "low": 10.2,
            "close": 10.4,
        },
        {
            "trade_date": "2026-07-10",
            "open": 10.4,
            "high": 10.9,
            "low": 10.0,
            "close": 10.8,
        },
    ]
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_daily",
        lambda code, start_date=None, end_date=None, allow_online_repair=True: rows,
    )
    pool = [
        {"code": "512480.SH", "name": "半导体ETF", "sector": "半导体", "score": 8.5}
    ]
    ctx = _build_etf_kline_context(pool, "2026-07-10")
    assert "512480.SH" in ctx
    assert "MACD" in ctx


def test_build_etf_kline_context_empty(monkeypatch):
    from advanced_trading_agent.roundtable.market_hotspot import (
        _build_etf_kline_context,
    )

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_daily",
        lambda code, start_date=None, end_date=None, allow_online_repair=True: [],
    )
    assert "(无K线数据)" in _build_etf_kline_context(
        [{"code": "512480.SH"}], "2026-07-10"
    )


# ── ADR-0027 注入层补数据: tier1/tier2 context helpers ──────────────
# 诊断: worker 按 skill input_contract 找 tier1.sentiment / tier1.capital /
# tier2 字段, 但视图没喂 → 误报缺失 → ADR-0011 NEUTRAL 空推。
# 这两个 helper 从缓存注入真实数据; 空/缺 → 显式缺失标记, 绝不编造。


def test_build_market_tier1_context_missing_data(monkeypatch):
    """缓存为空 → 输出明确缺失标记, 不编造数字."""
    from advanced_trading_agent.roundtable.market_hotspot import (
        _build_market_tier1_context,
    )

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_limit_up",
        lambda trade_date=None: {},
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_market_breadth",
        lambda trade_date=None: {},
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_northbound_top10",
        lambda trade_date=None: [],
    )
    ctx = _build_market_tier1_context("2026-08-08")
    assert "## tier1.sentiment" in ctx
    assert "## tier1.capital" in ctx
    assert "数据缺失" in ctx
    assert "82" not in ctx  # 不编造


def test_build_market_tier1_context_with_data(monkeypatch):
    """缓存有数据 → 渲染真实数字, 字段名对齐 skill input_contract."""
    from advanced_trading_agent.roundtable.market_hotspot import (
        _build_market_tier1_context,
    )

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_limit_up",
        lambda trade_date=None: {
            "first_board": 82,
            "second_board": 10,
            "third_plus": 0,
            "stocks": [{"code": "002115", "name": "三维通信"}],
            "data_source": "akshare",
        },
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_market_breadth",
        lambda trade_date=None: {
            "advance_count": 3100,
            "decline_count": 1700,
            "flat_count": 120,
            "sample_size": 4920,
        },
    )
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_northbound_top10",
        lambda trade_date=None: [
            {"code": "512480.SH", "name": "半导体ETF", "net_buy": 123456789.0}
        ],
    )
    ctx = _build_market_tier1_context("2026-08-08")
    assert "## tier1.sentiment" in ctx
    assert "首板 82 家" in ctx
    assert "二板 10 家" in ctx
    assert "三板+ 0 家" in ctx
    assert "涨 3100" in ctx and "跌 1700" in ctx
    assert "## tier1.capital" in ctx
    assert "512480.SH" in ctx


def test_build_analysis_tier2_context(monkeypatch):
    """候选 ETF 日线 → 渲染 ## tier2 动量 (ret_5d / ret_20d + 波动)."""
    from advanced_trading_agent.roundtable.market_hotspot import (
        _build_analysis_tier2_context,
    )

    closes = [100.0 + i * 0.5 for i in range(30)]  # 30 个交易日, 稳步上涨
    rows = [
        {"trade_date": f"2026-06-{i + 1:02d}", "close": c} for i, c in enumerate(closes)
    ]
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_etf_daily",
        lambda etf_code, start_date=None, end_date=None: rows,
    )
    pool = [{"code": "512480.SH", "name": "半导体ETF", "sector": "半导体"}]
    ctx = _build_analysis_tier2_context(pool, "2026-08-08")
    assert "## tier2 动量" in ctx
    assert "512480.SH" in ctx
    assert "ret_5d" in ctx and "ret_20d" in ctx


def test_build_analysis_tier2_context_missing_daily(monkeypatch):
    """日线缺失 → 标 (日线缺失), 不编造."""
    from advanced_trading_agent.roundtable.market_hotspot import (
        _build_analysis_tier2_context,
    )

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_etf_daily",
        lambda etf_code, start_date=None, end_date=None: [],
    )
    pool = [{"code": "512480.SH", "name": "半导体ETF", "sector": "半导体"}]
    ctx = _build_analysis_tier2_context(pool, "2026-08-08")
    assert "## tier2 动量" in ctx
    assert "日线缺失" in ctx
    assert "512480.SH" in ctx


# ── Risk veto filter regression tests (2026-08-04 incident) ──────────────
# 复盘 2026-08-04 22:55 圆桌: Risk 全员 block 但 UI 仍推 2 只 ETF.
# 根因: _collect_risk_blocked_etfs 用 \d{6} 抓 6 位数, 但 pool_codes
# 存的是 "513190.SH" 带后缀 → 永远不在集合里 → 过滤层不生效.


def test_risk_block_filter_drops_picks_bare_code_format():
    """Risk 发言只写 6 位数代码, 也必须能从候选池里匹配到。"""
    rt = MarketHotspotRoundtable(max_turns=8)
    pool = [
        {"code": "513190.SH", "name": "港股通金融ETF华夏", "sector": "J66"},
        {"code": "159851.SZ", "name": "金融科技ETF华宝", "sector": "J66"},
    ]
    msgs = [
        {
            "type": "TextMessage",
            "source": "Risk_Agent",
            "content": (
                "Risk 补充发言: 两只均不满足推荐条件, 建议空仓。\n"
                '{"agent": "Risk", "stance": "block", '
                '"reasons": ["无事件驱动", "513190 折溢价偏高", '
                '"159851 流动性不足"]}\n'
                "免责声明: 不构成交易建议。"
            ),
        }
    ]
    blocked = rt._collect_risk_blocked_etfs(msgs, pool)
    assert sorted(blocked) == ["159851.SZ", "513190.SH"], (
        f"Risk 显式 block 必须全部命中; 实际: {blocked}"
    )

    # 端到端: parse_output 应用过滤, etf_recommendations 应为空
    parsed = rt._parse_output(
        [
            {
                "type": "TextMessage",
                "source": "Auditor_Agent",
                "content": json.dumps(
                    {
                        "summary": "Risk 全部否决",
                        "final_decision": "REJECT",
                        "pressure": "downgrade",
                        "etf_recommendations": [
                            {
                                "code": "513190.SH",
                                "name": "港股通金融ETF华夏",
                                "reason": "流动性占优",
                            },
                            {
                                "code": "159851.SZ",
                                "name": "金融科技ETF华宝",
                                "reason": "弹性高",
                            },
                        ],
                        "verdict": "不构成交易建议。",
                    },
                    ensure_ascii=False,
                ),
            },
            *msgs,
        ],
        question="市场热点",
        trade_date="2026-08-04",
        top_sectors=[{"sector": "J66", "score": 0.2, "change_pct": 0.0}],
        gainers=[],
        etf_pool=pool,
    )
    assert parsed.etf_recommendations == [], (
        f"被 Risk veto 的 ETF 不应进入推荐; 实际: "
        f"{[r.code for r in parsed.etf_recommendations]}"
    )
    assert parsed.status == "degraded"
    assert parsed.error_code == "all_candidates_risk_blocked"
    assert any("risk_veto" in w for w in parsed.warnings)


def test_risk_block_filter_accepts_full_code_format():
    """Risk 发言带 .SH/.SZ 后缀时, 也要能识别。"""
    rt = MarketHotspotRoundtable(max_turns=8)
    pool = [
        {"code": "513190.SH", "name": "x", "sector": "J66"},
        {"code": "159851.SZ", "name": "y", "sector": "J66"},
    ]
    msgs = [
        {
            "type": "TextMessage",
            "source": "Risk_Agent",
            "content": (
                '{"agent": "Risk", "stance": "block", '
                '"reasons": ["513190.SH 流动性不够", "159851.SZ 折溢价异常"]}'
            ),
        }
    ]
    assert sorted(rt._collect_risk_blocked_etfs(msgs, pool)) == [
        "159851.SZ",
        "513190.SH",
    ]


def test_risk_block_filter_ignores_non_block_stance():
    """stance != block 时, 6 位数被提及也不应当成 veto。"""
    rt = MarketHotspotRoundtable(max_turns=8)
    pool = [
        {"code": "513190.SH", "name": "x", "sector": "J66"},
        {"code": "159851.SZ", "name": "y", "sector": "J66"},
    ]
    msgs = [
        {
            "type": "TextMessage",
            "source": "Risk_Agent",
            "content": (
                '{"agent": "Risk", "stance": "caution", '
                '"reasons": ["513190 折溢价偏高"]}'
            ),
        }
    ]
    assert rt._collect_risk_blocked_etfs(msgs, pool) == []


def test_risk_block_filter_ignores_codes_not_in_pool():
    """不在候选池里的 6 位数 (例如个股), 不应被误判为 ETF veto。"""
    rt = MarketHotspotRoundtable(max_turns=8)
    pool = [{"code": "513190.SH", "name": "x", "sector": "J66"}]
    msgs = [
        {
            "type": "TextMessage",
            "source": "Risk_Agent",
            "content": (
                '{"agent": "Risk", "stance": "block", '
                '"reasons": ["600519 估值偏高", "000001 大盘风险"]}'
            ),
        }
    ]
    assert rt._collect_risk_blocked_etfs(msgs, pool) == []


if __name__ == "__main__":
    # fixture 依赖 (monkeypatch) 的用例在 pytest 下运行; 这里只跑纯函数用例
    test_is_valid_etf_code()
    test_auditor_json_missing_fails_fast_without_pool_recommendations()
    test_auditor_with_thinking_prose_prelude()
    test_auditor_with_short_json_general_knowledge()
    test_coerce_etf_recommendations_drops_non_pool_codes()
    test_risk_block_filter_drops_picks_bare_code_format()
    test_risk_block_filter_accepts_full_code_format()
    test_risk_block_filter_ignores_non_block_stance()
    test_risk_block_filter_ignores_codes_not_in_pool()
    print("\nAll tests passed.")
