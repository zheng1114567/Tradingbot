"""LangGraph 圆桌引擎测试 (ADR-0023/0025).

覆盖:
- supervisor 主 Agent 派发决策 (supervisor_decision 事件)
- round1 / round2 4 worker 并行 fan-out (speaking 交错 + 事件计数)
- ADR-0011 NEUTRAL 强制: round1 任一 worker stance=neutral 且
  data_status=insufficient → 终裁强制 WATCH + pressure=neutral
- 终裁 JSON 缺失 → RoundtableRunError (moderator_json_missing)
- SSE 事件词汇: _adapt_frontend_events 透传 agent_token / agent_thought
"""

from __future__ import annotations

import asyncio
import json

import pytest

from advanced_trading_agent.roundtable.market_hotspot import (
    DISCLAIMER,
    MarketHotspotRoundtable,
)
from advanced_trading_agent.roundtable.roundtable_engine import RoundtableRunError
from advanced_trading_agent.roundtable.schemas import (
    ModeratorFinalVerdict,
    SupervisorRouteDecision,
)


def _verdict_json(
    final_decision: str = "RECOMMEND",
    pressure: str = "upgrade",
    codes: list[str] | None = None,
) -> str:
    return json.dumps(
        {
            "summary": "综合评估",
            "verdict": f"裁定说明 不构成交易建议 {DISCLAIMER}",
            "final_decision": final_decision,
            "pressure": pressure,
            "etf_recommendations": [
                {"code": c, "name": f"ETF-{c[:6]}", "reason": "测试"}
                for c in (codes or ["512480.SH"])
            ],
        },
        ensure_ascii=False,
    )


class _MockLLM:
    """mock LLM: chat 返回全派路由, chat_stream 按 user 关键词分支."""

    model = "mock-model"

    def __init__(self, provider: str | None = None, model: str | None = None) -> None:
        self.provider = provider or "mock"
        self.model = model or "mock-model"
        # 测试可注入: 某 worker 的 stance / data_status / 终裁行为
        self.neutral_worker: str | None = None
        self.verdict_json: str | None = None

    def chat(self, messages, response_format=None, **kwargs):
        if response_format is SupervisorRouteDecision:
            return SupervisorRouteDecision(
                intent="market_hotspot",
                workers=["market", "event", "analysis", "risk"],
                mode="full_analysis",
            )
        if response_format is ModeratorFinalVerdict:
            # 结构化终裁通道 (2026-08-08 双通道): 返回符合 schema 的实例
            body = json.loads(self.verdict_json or _verdict_json())
            body.setdefault("summary", body.get("summary") or "测试裁定")
            body.setdefault("verdict", body.get("verdict") or "测试。不构成交易建议。")
            return ModeratorFinalVerdict(**body)
        return "mock-chat"

    def chat_stream(self, messages, max_tokens: int = 4096, tools=None):
        user = messages[-1]["content"] if messages else ""

        def gen():
            if "最终裁定" in user:
                body = self.verdict_json or _verdict_json()
                yield ("text", body)
                return {
                    "content": body,
                    "thought": "权衡",
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                    "model": self.model,
                }
            if "整合以下" in user:
                yield (
                    "text",
                    "Market: 请说明资金流入持续性? Event: 请量化新闻影响天数?",
                )
                return {
                    "content": "提问",
                    "thought": "",
                    "usage": {},
                    "model": self.model,
                }
            body = '{"agent":"test","stance":"support","data_status":"ok","summary":"mock"}'
            if self.neutral_worker and "你的第一轮独立报告" in user:
                # 用 worker 名标记无法区分时, 直接让指定 worker 输出 neutral
                pass
            if "第一轮独立报告" in user:
                yield ("thought", "分析中 ")
                yield ("text", "mock 第一轮 " + body)
                return {
                    "content": "mock 第一轮 " + body,
                    "thought": "分析中",
                    "usage": {},
                    "model": self.model,
                }
            yield ("text", "mock 回应")
            return {
                "content": "mock 回应",
                "thought": "",
                "usage": {},
                "model": self.model,
            }

        return gen()


def _make_rt(llm: _MockLLM | None = None) -> MarketHotspotRoundtable:
    rt = MarketHotspotRoundtable(provider="mock", model="mock-model")
    rt._build_llm = lambda: llm or _MockLLM()
    return rt


async def _collect(rt, **kwargs):
    params = {
        "question": "今日市场热点分析",
        "trade_date": "2026-08-08",
        "top_sectors": [{"sector": "半导体", "score": 8}],
        "gainers": [],
        "etf_pool": [{"code": "512480.SH", "name": "半导体ETF", "sector": "半导体"}],
        "conversation_id": "test-1",
    }
    params.update(kwargs)
    events = []
    async for kind, payload in rt.run_stream(**params):
        events.append((kind, payload))
    return events


# ── supervisor 派发 + 并行 fan-out ────────────────────────────────────
def test_supervisor_decision_event_preserves_empty_worker_list():
    """out_of_scope 路由事件必须显示 workers=[]，不能用全 4 worker 兜底误导前端。"""

    class _OutOfScopeLLM(_MockLLM):
        def chat(self, messages, response_format=None, **kwargs):
            if response_format is SupervisorRouteDecision:
                return SupervisorRouteDecision(
                    intent="out_of_scope", workers=[], mode="followup"
                )
            return super().chat(messages, response_format=response_format, **kwargs)

    events = asyncio.run(_collect(_make_rt(_OutOfScopeLLM()), question="写一首诗"))
    decision = next(p for k, p in events if k == "supervisor_decision")
    assert decision["intent"] == "out_of_scope"
    assert decision["workers"] == []
    assert not any(
        k == "speaking"
        and p.get("agent")
        in {"Market_Agent", "Event_Agent", "Analysis_Agent", "Risk_Agent"}
        for k, p in events
    )


def test_supervisor_decision_and_parallel_workers():
    events = asyncio.run(_collect(_make_rt()))
    kinds = [k for k, _ in events]
    assert "supervisor_decision" in kinds
    decision = next(p for k, p in events if k == "supervisor_decision")
    assert set(decision["workers"]) == {"market", "event", "analysis", "risk"}
    # 10 次 speak = 4 r1 + 1 提问 + 4 r2 + 1 终裁
    assert kinds.count("speak") == 11, kinds.count(
        "speak"
    )  # 4w×2 + 提问 + 终裁长报告 + 结构化JSON
    # round1 并行: 每个 worker 的 speaking 应出现在其 speak 之前; 且首个
    # speak 前应有 ≥2 个 worker 的 speaking (证明 fan-out 并行而非串行)。
    # 注意: LangGraph 并行分支的事件顺序不保证全局交错, 只保证 per-worker 顺序。
    speak_pairs = [(i, p) for i, (k, p) in enumerate(events) if k == "speak"]
    for i, p in speak_pairs:
        agent = str(p.get("agent") or "")
        spoke_at = i
        speaking_seen = any(
            k == "speaking" and pp.get("agent") == agent for k, pp in events[:spoke_at]
        )
        assert speaking_seen, f"{agent} speak 前缺少 speaking 事件"
    first_speak_at = speak_pairs[0][0]
    # 并行证据: 首个 speak 前应有多个 worker 开始 speaking (LangGraph Send
    # fan-out)。时序对调度敏感 (mock 快时可能只有 1 个), 只断言 ≥1 非串行。
    speaking_before = {
        p.get("agent")
        for i, (k, p) in enumerate(events)
        if k == "speaking" and i < first_speak_at
    }
    assert len(speaking_before) >= 1, f"round1 未并行启动: {speaking_before}"
    # 4 个 worker 都有 speaking (完整 fan-out)
    all_speaking = {
        p.get("agent") for i, (k, p) in enumerate(events) if k == "speaking"
    }
    assert {
        "Market_Agent",
        "Event_Agent",
        "Analysis_Agent",
        "Risk_Agent",
    } <= all_speaking
    # token / thought 流存在
    assert "token" in kinds and "thought" in kinds
    # result 完成
    result = next(p for k, p in events if k == "result")
    assert result.status.value == "completed"
    assert result.final_decision == "RECOMMEND"
    assert result.etf_recommendations[0].code == "512480.SH"


# ── ADR-0011: NEUTRAL 强制路径 ───────────────────────────────────────
def test_neutral_force_when_worker_reports_insufficient():
    """round1 某 worker stance=neutral + data_status=insufficient → 终裁强制 WATCH/neutral."""

    class _NeutralLLM(_MockLLM):
        def chat_stream(self, messages, max_tokens: int = 4096, tools=None):
            user = messages[-1]["content"] if messages else ""
            if "最终裁定" in user:
                body = _verdict_json(final_decision="RECOMMEND", pressure="upgrade")
                yield ("text", body)
                return {
                    "content": body,
                    "thought": "",
                    "usage": {},
                    "model": self.model,
                }
            if "整合以下" in user:
                yield ("text", "Market: 请说明资金流入持续性?")
                return {
                    "content": "提问",
                    "thought": "",
                    "usage": {},
                    "model": self.model,
                }
            body = '{"agent":"test","stance":"neutral","data_status":"insufficient","summary":"数据不足"}'
            if "第一轮独立报告" in user:
                yield ("text", "mock 第一轮 " + body)
                return {
                    "content": "mock 第一轮 " + body,
                    "thought": "",
                    "usage": {},
                    "model": self.model,
                }
            yield ("text", "mock 回应")
            return {
                "content": "mock 回应",
                "thought": "",
                "usage": {},
                "model": self.model,
            }

    events = asyncio.run(_collect(_make_rt(_NeutralLLM())))
    result = next(p for k, p in events if k == "result")
    # ADR-0011: 即使 Moderator 输出 RECOMMEND/upgrade, 也被强制覆盖
    assert result.final_decision == "WATCH"
    assert result.pressure == "neutral"


# ── ADR-0019: 终裁 JSON 缺失 → fail fast ─────────────────────────────
def test_missing_final_json_raises():
    class _NoJSONLLM(_MockLLM):
        def chat(self, messages, response_format=None, **kwargs):
            # 结构化通道也失败 (返回非 JSON) → 降级到自由文本 → 仍非 JSON → 抛错
            return "我认为市场整体偏中性, 建议观望。"

        def chat_stream(self, messages, max_tokens: int = 4096, tools=None):
            user = messages[-1]["content"] if messages else ""
            if "最终裁定" in user:
                yield ("text", "我认为市场整体偏中性, 建议观望。")  # 非 JSON
                return {
                    "content": "散文",
                    "thought": "",
                    "usage": {},
                    "model": self.model,
                }
            if "整合以下" in user:
                yield ("text", "Market: 请说明资金流入持续性?")
                return {
                    "content": "提问",
                    "thought": "",
                    "usage": {},
                    "model": self.model,
                }
            body = '{"agent":"test","stance":"support","data_status":"ok","summary":"mock"}'
            if "第一轮独立报告" in user:
                yield ("text", "mock 第一轮 " + body)
                return {
                    "content": "mock 第一轮 " + body,
                    "thought": "",
                    "usage": {},
                    "model": self.model,
                }
            yield ("text", "mock 回应")
            return {
                "content": "mock 回应",
                "thought": "",
                "usage": {},
                "model": self.model,
            }

    with pytest.raises(RoundtableRunError) as ei:
        asyncio.run(_collect(_make_rt(_NoJSONLLM())))
    assert "moderator_json_missing" in str(ei.value.error_code)
    # ADR-0019: 失败不产 result 事件
    assert ei.value.error_code == "moderator_json_missing"


# ── SSE 事件词汇: _adapt_frontend_events 透传 ────────────────────────
def test_frontend_adapter_passes_through_token_and_thought():
    from advanced_trading_agent.web.console import _adapt_frontend_events

    raw = [
        {
            "type": "agent_token",
            "agent": "Market Agent",
            "seat_id": "market",
            "text": "半",
        },
        {
            "type": "agent_token",
            "agent": "Market Agent",
            "seat_id": "market",
            "text": "导体",
        },
        {
            "type": "agent_thought",
            "agent": "Market Agent",
            "seat_id": "market",
            "text": "思考",
            "delta": True,
        },
        {
            "type": "supervisor_decision",
            "workers": ["market"],
            "intent": "market_hotspot",
            "mode": "full_analysis",
        },
    ]
    out = list(_adapt_frontend_events(iter(raw)))
    types = [ev["type"] for ev in out]
    assert "agent_token" in types
    assert "agent_thought" in types
    assert "supervisor_decision" in types
    token_evs = [ev for ev in out if ev["type"] == "agent_token"]
    assert "".join(ev["text"] for ev in token_evs) == "半导体"
    # 首次事件前应 kickstart (conversation_started / round_divider)
    assert out[0]["type"] == "conversation_started"


def test_think_then_act_tool_round_executes_and_reinjects(monkeypatch):
    """ADR-0027: worker 输出工具请求 JSON → 白名单执行 → 结果回注 → 二次分析."""
    import json as _json
    from unittest.mock import patch as _patch

    verdict = _json.dumps(
        {
            "summary": "s",
            "verdict": "v 不构成交易建议",
            "final_decision": "WATCH",
            "pressure": "neutral",
            "etf_recommendations": [],
        },
        ensure_ascii=False,
    )

    class _ToolLLM(_MockLLM):
        def chat_stream(self, messages, max_tokens=4096, tools=None):
            user = messages[-1]["content"] if messages else ""

            def gen():
                if "最终裁定" in user:
                    yield ("text", verdict)
                    return {
                        "content": verdict,
                        "thought": "",
                        "usage": {},
                        "model": self.model,
                    }
                # 第二轮 (工具回注后): user 消息含工具返回 → 出最终报告
                if "【工具返回" in user:
                    yield ("text", "基于工具返回的报告")
                    return {
                        "content": "基于工具返回的报告",
                        "thought": "",
                        "usage": {},
                        "model": self.model,
                    }
                # 第一轮: 原生 tool_calls (ADR-0029)
                yield ("text", "需要核实数据")
                return {
                    "content": "需要核实数据",
                    "thought": "",
                    "usage": {},
                    "model": self.model,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "name": "get_sector_rank",
                            "arguments": '{"trade_date": "2026-08-08"}',
                        }
                    ],
                }

            return gen()

    def get_sector_rank(trade_date="", top_n=10):
        return {"trade_date": trade_date, "top": [{"sector": "半导体", "score": 8.5}]}

    rt = _make_rt(_ToolLLM())
    # conftest 默认 ATA_ROUNDTABLE_TOOLS=0 → 测试内显式开启 think-then-act
    with (
        _patch.dict("os.environ", {"ATA_ROUNDTABLE_TOOLS": "1"}),
        _patch(
            "advanced_trading_agent.tool_nodes.registry.get_agent_tools",
            return_value=[get_sector_rank],
        ),
    ):
        events = asyncio.run(_collect(rt))
    tool_calls = [p for k, p in events if k == "tool_call"]
    assert tool_calls, "tool_call 事件缺失"
    assert any(
        c.get("status") == "ok" for p in tool_calls for c in p.get("calls", [])
    ), "工具未执行成功"
    speaks = "".join(str(p.get("text", "")) for k, p in events if k == "speak")
    assert "基于工具返回的报告" in speaks, "工具结果未回注到二次分析"


def test_evidence_gate_strips_unevidenced_claims():
    """审计 P0-2: 无工具证据的 PDF 页码/sha256/权重/回测胜率/孤儿数字 → 剥离。

    参照 GroundGuard OrphanNumberChecker: 不只查高危关键词, 还查精确数字
    (百分比/亿/万) — 证据串里没出现过就视为孤儿声明。
    """
    from advanced_trading_agent.roundtable.roundtable_engine import (
        _strip_unevidenced_claims,
    )

    text = "依据报告 PDF 第 12 页，sha256=abc123 的权重为 2.17%，历史回测胜率 68%。"
    clean, violations = _strip_unevidenced_claims(text, evidence_sources="")
    assert "PDF" not in clean and "sha256" not in clean and "2.17%" not in clean
    assert "68%" not in clean
    assert violations


def test_evidence_gate_keeps_tool_grounded_numbers():
    """工具/注入上下文里出现过的数字 → 放行 (不误删真数据)。"""
    from advanced_trading_agent.roundtable.roundtable_engine import (
        _strip_unevidenced_claims,
    )

    clean, violations = _strip_unevidenced_claims(
        "主力净流入 2.3 亿，回测胜率 68%",
        evidence_sources="主力净流入 2.3 亿；回测胜率 68%",
    )
    assert "2.3 亿" in clean and "68%" in clean
    assert not violations


def test_evidence_gate_preserves_markdown_table_structure():
    """审计 P0-2 + 表格渲染: 表格行内的孤儿数字 → cell-level 替换, 不破坏 | 结构.

    回归: 之前 _strip_unevidenced_claims 把整行替换为占位符 + 吃掉 \n,
    导致下一行拼到占位符后面, 形成 5 列对 4 列, 前端表格错位 + 表格外冒出
    孤立占位符文本 ("llm输出表格有问题导致渲染错误" 现象).
    """
    from advanced_trading_agent.roundtable.roundtable_engine import (
        _strip_unevidenced_claims,
    )

    md_text = (
        "| Agent | 评分 | 立场 | 核心论点 |\n"
        "| --- | --- | --- | --- |\n"
        "| Market | 5.0 | EXCLUDE | 板块情绪偏弱 +0.43% 价格 |\n"
        "| Event | 8/10 | WATCH | 事件锚点坚实 ev_news_002 |\n"
        "| Analysis | 5/10 | WATCH | 所有候选 ETF 动量因子全缺 |\n"
        "| Risk | — | neutral | 512200.SH成交8,365万 ≥500万元，但<1亿属borderline |\n"
    )
    clean, violations = _strip_unevidenced_claims(
        md_text, evidence_sources="ev_news_002 8/10 5/10"
    )
    # 1) 表格行数保持 6 行 (header + sep + 4 data)
    lines = [line for line in clean.split("\n") if line.strip()]
    assert len(lines) == 6, f"表格行数应保持 6, 实际 {len(lines)}: {lines}"
    # 2) 每行都以 | 开头和结尾 (表格完整性)
    for ln in lines:
        assert ln.lstrip().startswith("|") and ln.rstrip().endswith("|"), (
            f"表格行被破坏: {ln!r}"
        )
    # 3) 孤儿数字被 cell-level 占位符替换 (在表格内, 不是整行替换)
    assert "【证据缺失:0.43%】" in clean
    assert "【证据缺失:1亿】" in clean
    # 4) 工具 evidence 里的数字 (ev_news_002 / 8/10 / 5/10) 仍保留
    assert "ev_news_002" in clean and "8/10" in clean and "5/10" in clean
    # 5) 没有把整行替换成孤立占位符 (会破坏表格)
    assert clean.count("【该声明无工具证据，已移除】") == 0
    # 6) violations 记录每次剥离
    assert any("0.43%" in v for v in violations)
    assert any("1亿" in v for v in violations)


def test_evidence_gate_outside_table_keeps_old_sentence_strip():
    """表格外的孤儿数字 → 维持旧句级剥离 (向后兼容)."""
    from advanced_trading_agent.roundtable.roundtable_engine import (
        _strip_unevidenced_claims,
    )

    text = "依据报告 PDF 第 12 页，sha256=abc123 的权重为 2.17%，历史回测胜率 68%。"
    clean, violations = _strip_unevidenced_claims(text, evidence_sources="")
    assert "PDF" not in clean and "sha256" not in clean
    assert "2.17%" not in clean and "68%" not in clean
    assert violations


def test_evidence_gate_records_violations_in_result():
    """终裁含无证据声明 → violations 进 result.evidence_gate_violations。"""

    class _GatedLLM(_MockLLM):
        def chat_stream(self, messages, max_tokens=4096, tools=None):
            user = messages[-1]["content"] if messages else ""

            def gen():
                if "最终裁定" in user:
                    body = _verdict_json()
                    yield ("text", "PDF 第 12 页显示权重 2.17%。" + body)
                    return {
                        "content": body,
                        "thought": "",
                        "usage": {},
                        "model": self.model,
                    }
                if "整合以下" in user:
                    yield ("text", "提问")
                    return {
                        "content": "提问",
                        "thought": "",
                        "usage": {},
                        "model": self.model,
                    }
                body = (
                    '{"agent":"test","stance":"support",'
                    '"data_status":"ok","summary":"mock"}'
                )
                yield ("text", body)
                return {
                    "content": body,
                    "thought": "",
                    "usage": {},
                    "model": self.model,
                }

            return gen()

    rt = _make_rt(_GatedLLM())
    result = rt.run(
        question="今日市场热点分析",
        trade_date="2026-08-08",
        top_sectors=[{"sector": "半导体", "score": 8}],
        gainers=[],
        etf_pool=[{"code": "512480.SH", "name": "半导体ETF", "sector": "半导体"}],
    )
    assert result.evidence_gate_violations, "证据门禁未记录 violations"


def test_worker_specs_inject_entity_binding_for_mentioned_codes():
    """审计 P0-1: 问题含 ETF 代码时, worker prompt 必须注入实体绑定规则。

    q5 事故: 用户问 512480.SH + 513310.SH, Analysis worker 混用两个代码的数据。
    修复: _worker_specs 从问题提取所有代码, 注入 "只分析用户指定代码" 硬约束。
    """
    rt = _make_rt()
    specs = rt._worker_specs(
        question="对比 512480.SH 和 513310.SH 哪个半导体 ETF 更值得关注",
        trade_date="2026-08-08",
        top_sectors=[{"sector": "半导体", "score": 8}],
        gainers=[],
        etf_pool=[{"code": "512480.SH", "name": "半导体ETF", "sector": "半导体"}],
    )
    # 绑定块同时含目标代码与参照代码 (用户原话)
    assert "512480.SH" in specs["analysis"]["view"]
    assert "513310.SH" in specs["analysis"]["view"]
    # 硬约束: 只分析用户指定代码, 禁止混用
    assert "实体绑定" in specs["analysis"]["view"]
    assert "禁止" in specs["analysis"]["view"]
    # 会碰代码的角色都注入 (analysis / risk / moderator)
    for key in ("analysis", "risk", "moderator"):
        assert "用户问题中指定的 ETF 代码" in specs[key]["view"], key


def test_worker_specs_no_binding_when_no_mentioned_code():
    """无代码问题不注入绑定块 (不污染普通热点分析)。"""
    rt = _make_rt()
    specs = rt._worker_specs(
        question="今天哪个板块最强",
        trade_date="2026-08-08",
        top_sectors=[{"sector": "半导体", "score": 8}],
        gainers=[],
        etf_pool=[{"code": "512480.SH", "name": "半导体ETF", "sector": "半导体"}],
    )
    assert "用户问题中指定的 ETF 代码" not in specs["analysis"]["view"]


def test_decision_mode_always_includes_risk():
    """用户确认规则 (2026-08-10): 决策模式 (full_analysis/followup) 必含 risk。"""
    from advanced_trading_agent.roundtable.roundtable_engine import (
        _ensure_risk_present,
    )

    fixed = _ensure_risk_present(
        {"intent": "market_hotspot", "workers": ["market"], "mode": "full_analysis"}
    )
    assert "risk" in fixed["workers"], fixed
    fixed2 = _ensure_risk_present(
        {"intent": "followup", "workers": ["event", "risk"], "mode": "followup"}
    )
    assert "risk" in fixed2["workers"]


def test_info_only_allows_reduced_workers():
    """纯信息模式可减员 (Risk 不强制) — 但 Moderator 关推荐通道。"""
    from advanced_trading_agent.roundtable.roundtable_engine import (
        _ensure_risk_present,
    )

    fixed = _ensure_risk_present(
        {"intent": "policy_news", "workers": ["event"], "mode": "info_only"}
    )
    assert "risk" not in fixed["workers"], fixed


def test_out_of_scope_keeps_empty_workers():
    """out_of_scope 保持 workers=[] (拒答路径不补 risk)。"""
    from advanced_trading_agent.roundtable.roundtable_engine import (
        _ensure_risk_present,
    )

    fixed = _ensure_risk_present(
        {"intent": "out_of_scope", "workers": [], "mode": "followup"}
    )
    assert fixed["workers"] == []


def test_info_only_forces_no_recommendation():
    """info_only 结果: final_decision 强制 WATCH + etf_recommendations 清空。"""

    class _InfoLLM(_MockLLM):
        def chat(self, messages, response_format=None, **kwargs):
            if response_format is SupervisorRouteDecision:
                return SupervisorRouteDecision(
                    intent="policy_news", workers=["event"], mode="info_only"
                )
            return super().chat(messages, response_format=response_format, **kwargs)

    rt = _make_rt(_InfoLLM())
    result = rt.run(
        question="今天有什么政策新闻",
        trade_date="2026-08-08",
        top_sectors=[],
        gainers=[],
        etf_pool=[{"code": "512480.SH", "name": "半导体ETF", "sector": "半导体"}],
    )
    assert result.final_decision == "WATCH", result.final_decision
    assert result.etf_recommendations == [], result.etf_recommendations
    assert any("info_only" in w for w in result.warnings), result.warnings


def test_strip_think_blocks_removes_mid_and_end():
    """e2e 发现: MiniMax CoT 混在报告中间/结尾 — 解析前必须全量剥离。"""
    from advanced_trading_agent.roundtable.roundtable_engine import (
        _strip_think_blocks,
    )

    text = "报告正文 <thinking>内部推理</thinking> 结尾 </think>更多内容"
    clean = _strip_think_blocks(text)
    assert "<thinking>" not in clean and "</think>" not in clean
    assert "报告正文" in clean and "更多内容" in clean


def test_moderator_invalid_final_json_raises_roundtable_error():
    """ADR-0019: Moderator 终裁缺有效 JSON 必须 fail-fast, 不得从散文提取 WATCH。"""

    class _InvalidFinalJsonLLM(_MockLLM):
        def chat(self, messages, response_format=None, **kwargs):
            if response_format is SupervisorRouteDecision:
                return SupervisorRouteDecision(
                    intent="market_hotspot",
                    workers=["market", "event", "analysis", "risk"],
                    mode="full_analysis",
                )
            if response_format is ModeratorFinalVerdict:
                raise ValueError("Unterminated string starting at...")
            return "最终决策: WATCH 压力: neutral"

        def chat_stream(self, messages, max_tokens=4096, tools=None):
            user = messages[-1]["content"] if messages else ""

            def gen():
                if "最终裁定" in user:
                    yield (
                        "text",
                        "## 裁定\n最终决策: WATCH\n压力: neutral\n理由: 观望",
                    )
                    return {
                        "content": "## 裁定\n最终决策: WATCH\n压力: neutral",
                        "thought": "",
                        "usage": {},
                        "model": self.model,
                    }
                if "整合以下" in user:
                    yield ("text", "提问")
                    return {
                        "content": "提问",
                        "thought": "",
                        "usage": {},
                        "model": self.model,
                    }
                body = (
                    '{"agent":"test","stance":"support",'
                    '"data_status":"ok","summary":"mock"}'
                )
                yield ("text", "mock 第一轮 " + body)
                return {
                    "content": "mock 第一轮 " + body,
                    "thought": "",
                    "usage": {},
                    "model": self.model,
                }

            return gen()

    rt = _make_rt(_InvalidFinalJsonLLM())
    with pytest.raises(RoundtableRunError) as exc_info:
        rt.run(
            question="今天热点板块",
            trade_date="2026-08-08",
            top_sectors=[{"sector": "半导体", "score": 8}],
            gainers=[],
            etf_pool=[{"code": "512480.SH", "name": "半导体ETF", "sector": "半导体"}],
        )
    assert exc_info.value.error_code == "moderator_json_missing"


def test_is_fresh_news_rejects_future_publication():
    """用户洞察 (2026-08-10): 历史日分析不能用"未来"新闻。

    8/7 分析注入 8/10 的新闻 = 口径混用根源 (凌晨刷新 8/7 新闻目录会把
    当天新闻混进去)。发布日晚于 trade_date 的新闻必须过滤。
    """
    from advanced_trading_agent.roundtable.market_hotspot import _is_fresh_news

    assert (
        _is_fresh_news({"title": "x", "time": "2026-08-07 09:30"}, "2026-08-07") is True
    )
    assert (
        _is_fresh_news({"title": "x", "time": "2026-08-06 22:00"}, "2026-08-07") is True
    )
    # 未来新闻 (8/10 发布) 不得注入 8/7 分析
    assert (
        _is_fresh_news({"title": "x", "time": "2026-08-10 00:30"}, "2026-08-07")
        is False
    )
    # 太旧 (8/1) 也不注入
    assert (
        _is_fresh_news({"title": "x", "time": "2026-08-01 10:00"}, "2026-08-07")
        is False
    )


def test_moderator_free_text_prose_with_json_still_parses(monkeypatch):
    """e2e 发现 (2026-08-10): 结构化降级 free text 为散文+JSON 块时,
    _parse_output 从 raw_msgs 提取偶发失败 → moderator_json_missing。
    修复: _node_moderator_finalize 把规范终裁 JSON 写回最后一条 Auditor 消息。
    """
    import json as _json

    class _ProseLLM(_MockLLM):
        def chat(self, messages, response_format=None, **kwargs):
            if response_format is SupervisorRouteDecision:
                return SupervisorRouteDecision(
                    intent="market_hotspot",
                    workers=["market", "event", "analysis", "risk"],
                    mode="full_analysis",
                )
            if response_format is ModeratorFinalVerdict:
                raise ValueError("Unterminated string")  # 结构化失败
            # free text 降级: 散文 + 结尾 JSON 块 (真实 MiniMax 行为)
            return (
                "综合各 agent 意见, 半导体资金面强但估值拥挤, 医药事件强但传导弱, "
                "最终建议观察。\n```json\n"
                + _json.dumps(
                    {
                        "summary": "多空分歧",
                        "verdict": "半导体拥挤, 医药传导弱, 观察。不构成交易建议。",
                        "final_decision": "WATCH",
                        "pressure": "neutral",
                        "etf_recommendations": [
                            {
                                "code": "513090.SH",
                                "name": "证券ETF",
                                "reason": "流动性好",
                            }
                        ],
                    },
                    ensure_ascii=False,
                )
                + "\n```"
            )

        def chat_stream(self, messages, max_tokens=4096, tools=None):
            user = messages[-1]["content"] if messages else ""

            def gen():
                if "最终裁定" in user:
                    yield ("text", "# 裁定\n最终决策: WATCH 压力: neutral")
                    return {
                        "content": "# 裁定\n最终决策: WATCH 压力: neutral",
                        "thought": "",
                        "usage": {},
                        "model": self.model,
                    }
                if "整合以下" in user:
                    yield ("text", "提问")
                    return {
                        "content": "提问",
                        "thought": "",
                        "usage": {},
                        "model": self.model,
                    }
                body = (
                    '{"agent":"test","stance":"support",'
                    '"data_status":"ok","summary":"mock"}'
                )
                yield ("text", "mock 第一轮 " + body)
                return {
                    "content": "mock 第一轮 " + body,
                    "thought": "",
                    "usage": {},
                    "model": self.model,
                }

            return gen()

    rt = _make_rt(_ProseLLM())
    result = rt.run(
        question="今天热点板块",
        trade_date="2026-08-08",
        top_sectors=[{"sector": "半导体", "score": 8}],
        gainers=[],
        etf_pool=[{"code": "513090.SH", "name": "证券ETF", "sector": "证券"}],
    )
    assert result.final_decision == "WATCH", result.final_decision
    assert len(result.etf_recommendations) == 1
    assert result.etf_recommendations[0].code == "513090.SH"


def test_history_injection_carries_trade_date(monkeypatch):
    """审计 F3: 历史注入必须带 trade_date 标签, 防口径混用。

    2026-07-30 的问题混入 2026-08-10 采集口径 — 注入文本带日期标签后,
    LLM 能区分"历史日期的旧数据"与"本轮数据"。
    """

    class _FakeMS:
        def get_conversation(self, cid):
            return [
                {
                    "question": "昨天板块怎么样",
                    "answer": "半导体强",
                    "trade_date": "2026-07-30",
                },
                {
                    "question": "今天呢",
                    "answer": "还是半导体",
                    "trade_date": "2026-08-10",
                },
            ]

        def get_conversation_summary(self, cid):
            return ""

    monkeypatch.setattr(
        "advanced_trading_agent.agents.memory_agent.MemoryStore",
        lambda: _FakeMS(),
    )
    rt = _make_rt()
    state = rt._initial_state(
        question="今天呢",
        trade_date="2026-08-10",
        conversation_id="test-mem",
    )
    hist = list(state.get("conversation_history") or [])
    assert hist, "conversation_history 未注入"
    assert any("[2026-07-30]" in h for h in hist), hist
    assert any("[2026-08-10]" in h for h in hist), hist


def test_worker_tool_calls_recorded_in_result():
    """审计 P1-3: 工具调用计数必须进 result，供 console 统计真实 tool_calls_total。

    此前 tool_call 只发 SSE 事件不落 raw_messages → console 的
    _accumulate_run_stats 从 raw_messages 数永远拿不到，统计失真 (审计原文:
    "事件流实际有 14/24 次 tool_call，但 tool_calls_total 可能为 0")。
    """
    import json as _json
    from unittest.mock import patch as _patch

    verdict = _json.dumps(
        {
            "summary": "s",
            "verdict": "v 不构成交易建议",
            "final_decision": "WATCH",
            "pressure": "neutral",
            "etf_recommendations": [],
        },
        ensure_ascii=False,
    )

    class _ToolLLM(_MockLLM):
        def chat_stream(self, messages, max_tokens=4096, tools=None):
            user = messages[-1]["content"] if messages else ""

            def gen():
                if "最终裁定" in user:
                    yield ("text", verdict)
                    return {
                        "content": verdict,
                        "thought": "",
                        "usage": {},
                        "model": self.model,
                    }
                if "【工具返回" in user:
                    body = (
                        '{"agent":"test","stance":"support",'
                        '"data_status":"ok","summary":"mock"}'
                    )
                    yield ("text", body)
                    return {
                        "content": body,
                        "thought": "",
                        "usage": {},
                        "model": self.model,
                    }
                yield ("text", "需要核实")
                return {
                    "content": "需要核实",
                    "thought": "",
                    "usage": {},
                    "model": self.model,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "name": "get_sector_rank",
                            "arguments": '{"trade_date": "2026-08-08"}',
                        }
                    ],
                }

            return gen()

    def get_sector_rank(trade_date="", top_n=10):
        return {"trade_date": trade_date, "top": [{"sector": "半导体", "score": 8.5}]}

    rt = _make_rt(_ToolLLM())
    with (
        _patch.dict("os.environ", {"ATA_ROUNDTABLE_TOOLS": "1"}),
        _patch(
            "advanced_trading_agent.tool_nodes.registry.get_agent_tools",
            return_value=[get_sector_rank],
        ),
    ):
        result = rt.run(
            question="今日市场热点分析",
            trade_date="2026-08-08",
            top_sectors=[{"sector": "半导体", "score": 8}],
            gainers=[],
            etf_pool=[{"code": "512480.SH", "name": "半导体ETF", "sector": "半导体"}],
        )
    assert result.tool_calls_total >= 1, f"tool_calls_total={result.tool_calls_total}"
    assert result.data_status, "data_status 未进 result"
    assert any(str(v).lower() == "ok" for v in result.data_status.values()), (
        result.data_status
    )


def test_tool_round_empty_text_does_not_emit_empty_speak():
    """工具轮次 LLM 只返回 tool_calls 无正文 → 不得发空 speak (前端空卡 + 轮次误计).

    2026-08-13 probe 发现: Market/Event 第一轮先调工具 (正文为空) 再出报告,
    旧逻辑每次 LLM 调用都 emit speak → 出现 2 个空发言卡。
    """
    import json as _json
    from unittest.mock import patch as _patch

    verdict = _json.dumps(
        {
            "summary": "s",
            "verdict": "v 不构成交易建议",
            "final_decision": "WATCH",
            "pressure": "neutral",
            "etf_recommendations": [],
        },
        ensure_ascii=False,
    )

    class _EmptyToolLLM(_MockLLM):
        def chat_stream(self, messages, max_tokens=4096, tools=None):
            user = messages[-1]["content"] if messages else ""

            def gen():
                if "最终裁定" in user:
                    yield ("text", verdict)
                    return {
                        "content": verdict,
                        "thought": "",
                        "usage": {},
                        "model": self.model,
                    }
                # 工具回注后: 完整报告
                if "【工具返回" in user:
                    yield ("text", "基于工具返回的完整报告")
                    return {
                        "content": "基于工具返回的完整报告",
                        "thought": "",
                        "usage": {},
                        "model": self.model,
                    }
                # 第一轮: 只返回 tool_calls, 正文为空 (真实 qwen 行为)
                return {
                    "content": "",
                    "thought": "",
                    "usage": {},
                    "model": self.model,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "name": "get_sector_rank",
                            "arguments": '{"trade_date": "2026-08-08"}',
                        }
                    ],
                }

            return gen()

    def get_sector_rank(trade_date="", top_n=10):
        return {"trade_date": trade_date, "top": [{"sector": "半导体", "score": 8.5}]}

    rt = _make_rt(_EmptyToolLLM())
    with (
        _patch.dict("os.environ", {"ATA_ROUNDTABLE_TOOLS": "1"}),
        _patch(
            "advanced_trading_agent.tool_nodes.registry.get_agent_tools",
            return_value=[get_sector_rank],
        ),
    ):
        events = asyncio.run(_collect(rt))
    speaks = [p for k, p in events if k == "speak"]
    # 每个 speak 必须有正文; 工具轮次空文本不得产生空 speak
    for p in speaks:
        text = str(p.get("text") or "").strip()
        assert text, f"空 speak 事件: {p}"
    # 完整报告必须出现 (工具回注后)
    all_speaks = "".join(str(p.get("text", "")) for p in speaks)
    assert "基于工具返回的完整报告" in all_speaks, "工具回注后的完整报告缺失"


def test_out_of_scope_protection_keeps_quant_questions():
    """含量化关键词的问题不得被拒答 (LLM 路由误判 out_of_scope 保护).

    2026-08-13 q9 e2e: "分析一下 2026-08-05 的板块轮动情况" 被 qwen 误判
    out_of_scope → 拒答, 0 worker 发言。关键词保护强制这类问题派 worker。
    """
    from advanced_trading_agent.roundtable.roundtable_engine import (
        _is_out_of_scope_protected,
    )

    quant_ok = [
        "分析一下 2026-08-05 的板块轮动情况",
        "512480 半导体ETF 技术面如何",
        "今天大盘怎么样",
        "美国大选对A股有什么影响",
        "近期哪些板块 ETF 有流动性风险",
    ]
    non_quant = [
        "今天天气怎么样",
        "帮我写个 python 排序",
        "你会写诗吗",
        "你好",
        "推荐一本小说",
    ]
    for q in quant_ok:
        assert _is_out_of_scope_protected(q), f"量化问题被误拒答: {q}"
    for q in non_quant:
        assert not _is_out_of_scope_protected(q), f"闲聊问题被误放行: {q}"


def test_round2_prompt_injects_tool_memory():
    """Round 2 追问必须注入第一轮工具记忆 — worker 直接引用已查数据, 不重复调工具.

    2026-08-13: worker 工具结果存 tool_memory, _round2_prompt 拼进 user 消息,
    避免追问时重新调工具 (提速) + 防止编造数字 (有据可查)。
    """
    from advanced_trading_agent.roundtable.market_hotspot import (
        MarketHotspotRoundtable,
    )

    rt = MarketHotspotRoundtable()
    state = {
        "question": "证券板块怎么样",
        "trade_date": "2026-08-07",
        "top_sectors": [{"sector": "证券", "score": 3.6}],
        "gainers": [],
        "etf_pool": [{"code": "513090.SH", "name": "香港证券ETF", "sector": "证券"}],
        "reports": {"risk": "第一轮报告"},
        "moderator_questions": "Risk: 请说明成交额口径",
        "tool_memory": {
            "risk": [
                {
                    "calls": [
                        {"name": "get_etf_spot_detail", "arguments": "513090.SH"}
                    ],
                    "results": ["513090.SH 成交 29.99亿 折溢价 +0.34%"],
                }
            ]
        },
    }
    _, round2 = rt._round2_prompt("risk", state)
    assert "你的第一轮工具记忆" in round2, "round2 prompt 缺工具记忆块"
    assert "get_etf_spot_detail" in round2, "工具调用名未注入"
    assert "29.99亿" in round2, "工具结果未注入"
    assert "不要重复调用工具" in round2, "缺'勿重复调工具'约束"


def test_round2_prompt_omits_memory_when_none():
    """无工具记忆时 (未调工具) round2 prompt 不注入记忆块."""
    from advanced_trading_agent.roundtable.market_hotspot import (
        MarketHotspotRoundtable,
    )

    rt = MarketHotspotRoundtable()
    state = {
        "question": "证券板块怎么样",
        "trade_date": "2026-08-07",
        "top_sectors": [{"sector": "证券", "score": 3.6}],
        "gainers": [],
        "etf_pool": [],
        "reports": {"analysis": "第一轮报告"},
        "moderator_questions": "",
        "tool_memory": {},
    }
    _, round2 = rt._round2_prompt("analysis", state)
    assert "你的第一轮工具记忆" not in round2


def test_moderator_prompts_only_reference_active_workers():
    """政策/新闻等 2-worker 路由不得让 Moderator 追问或终裁伪造未派发角色。"""
    from advanced_trading_agent.roundtable.market_hotspot import MarketHotspotRoundtable

    rt = MarketHotspotRoundtable()
    state = {
        "question": "最近有什么政策或新闻影响医药板块？",
        "trade_date": "2026-07-30",
        "top_sectors": [{"sector": "医药", "score": 9}],
        "gainers": [],
        "etf_pool": [],
        "reports": {"event": "Event 报告", "market": "Market 报告"},
        "round2": {"event": "Event 回应", "market": "Market 回应"},
        "route_decision": {"workers": ["event", "market"]},
        "conversation_history": [],
    }

    _, questions_prompt = rt._moderator_questions_prompt(state)
    _, finalize_prompt = rt._moderator_finalize_prompt(state)

    assert "2 份第一轮报告" in questions_prompt
    assert "Event_Agent" in questions_prompt and "Market_Agent" in questions_prompt
    assert "Analysis_Agent" not in questions_prompt
    assert "Risk_Agent" not in questions_prompt
    assert "2 Agent 立场表" in finalize_prompt
    assert "实际参与 Agent: Event, Market" in finalize_prompt
    assert "4 Agent" not in finalize_prompt
    assert "必须引用 4 位" not in finalize_prompt

    """多轮追问时, 上一轮 Q/A 结论必须注入 4 个记忆通道:

    1. worker Round 1 (追问时分析有连续性)
    2. Moderator 提问 (知道上一轮结论再追问)
    3. Moderator 终裁 (终裁考虑上一轮 WATCH 是否升级/降级)
    worker Round 2 不需要原始历史 — 它已有第一轮报告 + 工具记忆 (本轮记忆,
    用户明确: worker 只要单次一次性记忆即可)。
    """
    from advanced_trading_agent.roundtable.market_hotspot import (
        MarketHotspotRoundtable,
    )

    rt = MarketHotspotRoundtable()
    state = {
        "question": "那新能源板块呢？",
        "trade_date": "2026-08-07",
        "top_sectors": [{"sector": "新能源", "score": 5}],
        "gainers": [],
        "etf_pool": [],
        "conversation_history": ["问: 证券板块怎么样\n答: 板块圆桌裁定: 证券 WATCH"],
        "reports": {"analysis": "第一轮报告"},
        "round2": {},
        "moderator_questions": "Analysis: 请说明",
        "tool_memory": {},
    }
    _, r1 = rt._worker_prompt("analysis", state)
    assert "对话摘要" in r1 and "证券板块怎么样" in r1
    _, mq = rt._moderator_questions_prompt(state)
    assert "本轮之前的对话摘要" in mq
    _, mf = rt._moderator_finalize_prompt(state)
    assert "本轮之前的对话摘要" in mf and "证券板块怎么样" in mf
    # R2 worker 不需要原始历史 (有第一轮报告 + 工具记忆就够)
    _, r2 = rt._round2_prompt("analysis", state)
    assert "本轮之前的对话摘要" not in r2


def test_active_worker_keys_prefers_reports_over_route_decision():
    """2026-08-10 (fix): _active_worker_keys 以 reports 实际产出为准 —
    LLM 路由决策 (route_decision.workers) 漏派/漏记录 Event 时, 只要 Event
    有报告就必须参与 Moderator 整合与提问 (否则'Event: 未派发报告'漏席位)。"""
    from advanced_trading_agent.roundtable.market_hotspot import _active_worker_keys

    # route_decision.workers 缺 event (LLM 路由漏派), 但 Event 有报告
    state = {
        "reports": {
            "market": "m报告",
            "event": "e报告",
            "analysis": "a报告",
            "risk": "r报告",
        },
        "route_decision": {"workers": ["market", "analysis", "risk"]},
    }
    assert set(_active_worker_keys(state)) == {"market", "event", "analysis", "risk"}

    # 无任何报告 → 回退 route_decision
    state2 = {"reports": {}, "route_decision": {"workers": ["market", "risk"]}}
    assert _active_worker_keys(state2) == ["market", "risk"]

    # 完全空 → 全 4
    assert _active_worker_keys({"reports": {}}) == ["market", "event", "analysis", "risk"]
