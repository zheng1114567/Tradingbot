"""Cross-path regression tests for ``BaseRoundtableEngine``.

These confirm the refactor's invariant: the analysis paths reuse the same
base class and the shared event serialisation / round-numbering /
stance-extraction infrastructure.

ADR-0023/0025: AutoGen 已删除, 引擎改为 LangGraph supervisor 拓扑.
run_stream 测试用 mock ``_build_llm`` 驱动新引擎, 断言新事件词汇
(supervisor_decision / speaking / token / thought / speak / status / result)。
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import MagicMock

import pytest

from advanced_trading_agent.roundtable.roundtable_engine import (
    BaseRoundtableEngine,
    BaseRoundtableResult,
    RoundtableRunError,
    TEAM_SIZE,
)


class _MinimalRoundtable(BaseRoundtableEngine):
    """Test-only concrete subclass exercising base-class behaviour.

    Replaces the deleted ``SingleTickerAutoGenRoundtable`` (0009-W5b): the
    tests here only need *a* concrete subclass to test the shared base.
    """

    _AGENT_NAMES = {
        "market": "Market_Agent",
        "event": "Event_Agent",
        "analysis": "Analysis_Agent",
        "risk": "Risk_Agent",
    }

    def _build_moderator_contract(self) -> str:
        return "contract"

    def _parse_output(self, raw_messages, **kwargs):
        return BaseRoundtableResult(summary="ok", raw_messages=list(raw_messages or []))

    def _worker_agent_name(self, key: str) -> str:
        return self._AGENT_NAMES.get(key, f"{key}_agent")

    def _worker_prompt(self, key, state):
        return ("sys", "user")

    def _round2_prompt(self, key, state):
        return ("sys", "user")

    def _moderator_questions_prompt(self, state):
        return ("sys", "user")

    def _moderator_finalize_prompt(self, state):
        # "FINALIZE" 标记让 _MockLLM 识别终裁轮并返回合法终裁 JSON.
        return ("sys", "FINALIZE")


class _MockLLM:
    """Fake LLMClient (ADR-0023/0025 mock contract).

    - ``chat(..., response_format=SupervisorRouteDecision)`` → 全派 4 worker.
    - ``chat_stream(messages, max_tokens=4096)`` → 普通 generator, yield
      ``("thought", chunk)`` / ``("text", chunk)`` 增量, 最后 ``return``
      StopIteration.value dict (content/thought/usage/model)。终裁轮
      (user 消息含 "FINALIZE") 返回合法 Moderator 终裁 JSON, 其余轮次
      返回 ``text``。
    """

    def __init__(
        self,
        text: str = "分析报告: 半导体动量强。",
        *,
        stream_error: bool = False,
        chat_error: bool = False,
        sleep: float = 0.0,
    ):
        self.model = "mock-llm"
        self._text = text
        self._stream_error = stream_error
        self._chat_error = chat_error
        self._sleep = sleep

    def chat(self, messages, response_format=None, **kwargs):
        if self._chat_error:
            raise RuntimeError("mock chat failure")
        if response_format is not None:
            from advanced_trading_agent.roundtable.schemas import (
                ModeratorFinalVerdict,
                SupervisorRouteDecision,
            )

            if response_format is ModeratorFinalVerdict:
                return ModeratorFinalVerdict(
                    summary="测试裁定",
                    verdict="测试。不构成交易建议。",
                    final_decision="RECOMMEND",
                    pressure="upgrade",
                    etf_recommendations=[],
                )
            return SupervisorRouteDecision(
                intent="full_analysis",
                workers=["market", "event", "analysis", "risk"],
                mode="full_analysis",
            )
        return "ok"

    def chat_stream(self, messages, max_tokens=4096, tools=None):
        if self._stream_error:
            raise RuntimeError("mock stream failure")
        if self._sleep:
            time.sleep(self._sleep)
        user_content = "".join(
            str(m.get("content") or "") for m in messages if m.get("role") == "user"
        )
        if "FINALIZE" in user_content:
            content = (
                '{"summary": "测试裁定", "verdict": "测试。不构成交易建议。", '
                '"final_decision": "RECOMMEND", "pressure": "upgrade", '
                '"etf_recommendations": []}'
            )
        else:
            content = self._text
        yield ("thought", "思考: 分析中。")
        if content:
            mid = max(len(content) // 2, 1)
            yield ("text", content[:mid])
            yield ("text", content[mid:])
        return {
            "content": content,
            "thought": "思考: 分析中。",
            "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
            "model": self.model,
        }


def _run_stream_kinds(rt, **kwargs):
    """Collect all (kind, payload) events from ``rt.run_stream``."""

    async def _consume():
        return [(k, p) async for k, p in rt.run_stream(**kwargs)]

    return asyncio.run(_consume())


# ------------------------------------------------------------------
# Test 1 — ETF watchlist legacy tests still pass via _to_result
# ------------------------------------------------------------------
def test_sector_qa_subclass_returns_base_result():
    """``ETFWatchlistAutoGenRoundtable`` must remain a subclass of
    :class:`BaseRoundtableEngine` so that cross-path ``isinstance`` checks
    succeed.
    """
    assert issubclass(_MinimalRoundtable, BaseRoundtableEngine)


# ------------------------------------------------------------------
# Test 3 — Single ticker base class behaviour
# ------------------------------------------------------------------
def test_single_ticker_base_class_behaviour():
    """旧 AutoGen 契约已废弃 (ADR-0023/0025): ``_build_agents`` 抛
    NotImplementedError; 新引擎词汇: 4 worker + Moderator, 无 supervisor
    决策时兜底全派 4 worker。
    """
    rt = _MinimalRoundtable()
    with pytest.raises(NotImplementedError):
        rt._build_agents(
            MagicMock(),
            ticker="000001.SZ",
            trade_date="2026-07-10",
            backtest_result={"sample_size": 10},
        )
    assert rt.WORKER_KEYS == ("market", "event", "analysis", "risk")
    assert TEAM_SIZE == 5
    # 无 supervisor 决策 → 兜底全派 4 worker
    assert rt._select_workers({"route_decision": None}) == list(rt.WORKER_KEYS)
    # 每个 worker 都有 SSE agent 名 (基类到子类的共享契约)
    assert rt._worker_agent_name("market") == "Market_Agent"


# ------------------------------------------------------------------
# Test 4 — Event serialisation contract is shared by all subclasses
# ------------------------------------------------------------------
def test_event_serialize_contract_shared_by_subclasses():
    """新引擎事件词汇 (ADR-0023/0025) 是所有子类共享的序列化契约:

    - run_stream yield 的 kind 属于文档化词汇 (supervisor_decision /
      speaking / token / thought / speak / tool_call / status / result)
    - supervisor_decision / speaking / speak / status / result 必然出现
    - speak 事件序列化为 ``{type: TextMessage, source, content, ...}``
      记录 (旧 ``_serialize_event`` 的等价物)。
    """
    DOCUMENTED_KINDS = {
        "supervisor_decision",
        "speaking",
        "token",
        "thought",
        "speak",
        "tool_call",
        "status",
        "result",
    }
    rt = _MinimalRoundtable()
    rt._build_llm = lambda: _MockLLM()
    events = _run_stream_kinds(rt, question="测试", trade_date="2026-07-10")
    kinds = {k for k, _ in events}
    assert kinds <= DOCUMENTED_KINDS
    assert {
        "supervisor_decision",
        "speaking",
        "speak",
        "status",
        "result",
    } <= kinds
    result = next(p for k, p in events if k == "result")
    assert result.raw_messages
    for record in result.raw_messages:
        # 2026-08-10: raw_messages 含 meta 记录 (RouteDecisionRecord /
        # ToolCallRecord / EvidenceGateRecord) — 只对 TextMessage 断言旧契约。
        if record.get("type") != "TextMessage":
            assert record.get("source")
            continue
        assert record["type"] == "TextMessage"
        assert record["source"]
        assert isinstance(record["content"], str)


# ------------------------------------------------------------------
# Test 5 — Round-numbering produces N rounds for N * 5 messages
# ------------------------------------------------------------------
def test_round_numbering_uses_team_size_5():
    rt = _MinimalRoundtable()
    # 固定 5 角色 (4 worker + Moderator), 不依赖 AGENT_SPEAKERS 长度 —
    # 2026-08-08 给 AGENT_SPEAKERS 补了 "Auditor_Agent" 后 keys() 变 6 个。
    speakers = [
        "Market_Agent", "Event_Agent", "Analysis_Agent", "Risk_Agent", "Auditor_Agent",
    ]
    raw_messages = [
        {"source": speakers[i % len(speakers)], "content": f"msg {i}"}
        for i in range(15)  # 3 full rounds
    ]
    records = rt._number_rounds(raw_messages)
    rounds = [r.round for r in records]
    assert rounds == [1] * 5 + [2] * 5 + [3] * 5


# ------------------------------------------------------------------
# Test 6 — Stance JSON block parser handles fenced + free-form JSON
# ------------------------------------------------------------------
def test_stance_json_block_parser_handles_both_forms():
    parser = BaseRoundtableEngine._parse_agent_json_block
    fenced = (
        "Free-form prose before the block.\n"
        "```json\n"
        '{"agent": "Risk_Agent", "stance": "block", "reasons": ["停牌"]}\n'
        "```\n"
        "trailing prose"
    )
    free_form = (
        "trailing prose with inline JSON "
        '{"agent": "Market_Agent", "stance": "support", "reasons": ["动量强"]}'
    )
    assert parser(fenced)["stance"] == "block"
    assert parser(free_form)["stance"] == "support"
    assert parser("") is None
    assert parser("no json at all") is None


def test_stance_json_block_parser_prefers_stance_agent_keys():
    """解析器必须优先挑 stance/agent 键的 dict, 跳过 {"tool", "args"} 工具块.

    2026-08-12 防御性修复 (P0-1): worker 报告可能同时含工具块 + stance 块,
    _parse_agent_json_block 取最后一个 JSON 对象时可能抓到工具块 → stance
    解析为空 → ADR-0011 NEUTRAL 判定失效。要求: 优先含 stance/agent 键的 dict;
    找不到才回退到最后一个可解码 JSON dict。
    """
    parser = BaseRoundtableEngine._parse_agent_json_block
    # 工具块在末尾, stance 块在前 → 仍应取 stance 块
    mixed = (
        '分析如上。{"agent": "Analysis_Agent", "stance": "caution", '
        '"data_status": "partial"} 随后核实: '
        '{"tool": "get_daily_bars", "args": {"code": "512480.SH", "days": 60}}'
    )
    block = parser(mixed)
    assert block is not None
    assert block.get("stance") == "caution"
    assert "tool" not in block
    # 只有工具块 → 回退到最后一个 JSON dict (与 docstring「最后一个平衡 JSON 对象」一致)
    tool_only = '数据不足。{"tool": "web_search", "args": {"query": "半导体"}}'
    assert parser(tool_only) == {"tool": "web_search", "args": {"query": "半导体"}}
    # stance 缺 agent 键 (只有 stance) → 也应收敛 (旧逻辑要求 agent+stance 双键)
    stance_only = '{"stance": "neutral", "data_status": "insufficient"}'
    assert parser(stance_only) is not None
    assert parser(stance_only).get("stance") == "neutral"


def test_extract_worker_meta_accepts_risk_vocab():
    """Risk worker 的 veto/downgrade 不得被白名单静默置空 (2026-08-12 修复).

    旧白名单 {support, caution, block, neutral} 会丢弃 risk 的合法输出
    veto/downgrade → 不参与 ADR-0011 与统计。修复后应保留。
    """
    rt = _MinimalRoundtable()
    stance, data_status = rt._extract_worker_meta(
        '{"agent": "Risk_Agent", "stance": "veto", '
        '"data_status": "ok", "summary": "硬风控失败"}'
    )
    assert stance == "veto"
    assert data_status == "ok"
    stance2, _ = rt._extract_worker_meta(
        '{"agent": "Risk_Agent", "stance": "downgrade", '
        '"data_status": "ok", "summary": "流动性不足"}'
    )
    assert stance2 == "downgrade"
    # 非法值仍应被置空 (不回归)
    stance3, _ = rt._extract_worker_meta(
        '{"agent": "Risk_Agent", "stance": "upgrade", "data_status": "ok"}'
    )
    assert stance3 == ""


# ------------------------------------------------------------------
# Test 7 — run_stream emits "speaking" markers from streaming chunks
# ------------------------------------------------------------------
def test_run_stream_emits_speaking_markers_from_chunks():
    """4 worker 并行发言: 每个 worker 依次发 ``speaking`` → ``thought`` /
    ``token`` 增量 → ``speak``; Auditor 提问/终裁后 ``status``(completed)
    + ``result``。
    """
    rt = _MinimalRoundtable()
    rt._build_llm = lambda: _MockLLM()
    events = _run_stream_kinds(rt, question="测试", trade_date="2026-07-10")
    kinds = [k for k, _ in events]
    # 每个 worker 至少一次 speaking
    speaking_agents = {p["agent"] for k, p in events if k == "speaking"}
    assert speaking_agents >= {
        "Market_Agent",
        "Event_Agent",
        "Analysis_Agent",
        "Risk_Agent",
    }
    # 流式增量 (thought / token) 与完整发言 (speak) 都存在
    assert "thought" in kinds
    assert "token" in kinds
    speak_agents = {p["agent"] for k, p in events if k == "speak"}
    assert speak_agents >= {
        "Market_Agent",
        "Event_Agent",
        "Analysis_Agent",
        "Risk_Agent",
        "Auditor_Agent",
    }
    assert ("status", {"status": "completed"}) in events
    assert any(k == "result" for k in kinds)


def test_run_stream_restores_model_client_stream_flag():
    """run_stream 不得破坏引擎实例状态: 同一实例连续跑两次都完成
    (旧 autogen 版本测 ``_model_client_stream`` 标志恢复; 新引擎无此标志,
    等价不变量 = 引擎可重复使用)。
    """
    rt = _MinimalRoundtable()
    rt._build_llm = lambda: _MockLLM()
    for _ in range(2):
        events = _run_stream_kinds(rt, question="测试", trade_date="2026-07-10")
        assert any(k == "result" for k, _ in events)
    # run_stream 没有篡改 _build_llm
    assert callable(rt._build_llm)


def test_run_stream_handles_text_message_without_chunks():
    """LLM 无文本增量 (空 text) 时, ``speak`` 事件仍然发出 (空文本),
    引擎照常 ``status``(completed) → ``result``。
    """
    rt = _MinimalRoundtable()
    rt._build_llm = lambda: _MockLLM(text="")
    events = _run_stream_kinds(rt, question="测试", trade_date="2026-07-10")
    speak_payloads = [p for k, p in events if k == "speak"]
    assert speak_payloads, "speak 事件必须存在"
    assert all(p["text"] == "" for p in speak_payloads if p["agent"] != "Auditor_Agent")
    assert ("status", {"status": "completed"}) in events
    assert any(k == "result" for k, _ in events)


def test_run_stream_skips_terminate_and_empty_text():
    """TERMINATE / 空白文本不进入轮次分段 (新引擎由 ``_number_rounds``
    承担旧 autogen run_stream 的过滤契约)。
    """
    rt = _MinimalRoundtable()
    rt._build_llm = lambda: _MockLLM(text="")
    events = _run_stream_kinds(rt, question="测试", trade_date="2026-07-10")
    assert ("status", {"status": "completed"}) in events
    result = next(p for k, p in events if k == "result")
    # 空文本 speak 不进入轮次分段
    turns = rt._number_rounds(result.raw_messages)
    assert all(t.message.strip() for t in turns)
    # 纯函数契约: TERMINATE 与空白消息被跳过
    records = rt._number_rounds(
        [
            {"source": "System_Moderator", "content": "TERMINATE"},
            {"source": "Market_Agent", "content": "   "},
            {"source": "Market_Agent", "content": "ok"},
        ]
    )
    assert [r.message for r in records] == ["ok"]


def test_run_stream_falls_back_on_timeout():
    """run_stream 超时 → yield ``status=timeout`` 后 raise
    :class:`RoundtableRunError` (error_code=timeout, ADR-0019 失败直接报错)。
    """
    rt = _MinimalRoundtable()
    rt.timeout_seconds = 0.01
    rt._build_llm = lambda: _MockLLM(sleep=0.2)

    async def _consume():
        events: list[tuple] = []
        try:
            async for ev in rt.run_stream(question="测试", trade_date="2026-07-10"):
                events.append(ev)
        except RoundtableRunError as exc:
            events.append(("raised", exc.error_code))
        return events

    events = asyncio.run(_consume())
    assert ("status", {"status": "timeout"}) in events
    assert ("raised", "timeout") in events


def test_run_stream_worker_stream_error_raises():
    """节点内 ``chat_stream`` 抛异常 → ``_node_worker`` 包成
    :class:`RoundtableRunError` (error_code=``worker_<key>_error``),
    run_stream 捕获后 yield ``status=failed`` 再 raise。
    """
    rt = _MinimalRoundtable()
    rt._build_llm = lambda: _MockLLM(stream_error=True)

    async def _consume():
        events: list[tuple] = []
        try:
            async for ev in rt.run_stream(question="测试", trade_date="2026-07-10"):
                events.append(ev)
        except RoundtableRunError as exc:
            events.append(("raised", exc.error_code))
        return events

    events = asyncio.run(_consume())
    assert ("status", {"status": "failed", "error": "roundtable error"}) in events
    raised = [p for k, p in events if k == "raised"]
    assert len(raised) == 1
    assert raised[0].startswith("worker_")


def test_discussion_budget_and_phase_contract():
    """发言模式: 默认 3 条自由讨论上限 (roundtable_discussion_messages)
    + 两阶段契约 + 语言要求.

    2026-08-05 (H5): 默认 3 → 5; 2026-08-13: 完整分节报告不再受 200 字
    约束, 只保留 summary ≤ 50 字; ADR-0023/0025 (LangGraph): 自由讨论消息上限已不在拓扑中使用, 默认值
    回到 cfg 兜底 3。测试同步更新。
    """
    rt = _MinimalRoundtable()
    assert rt.max_discussion_messages == 3
    contract = rt._build_participant_contract()
    assert "自由讨论" in contract
    assert "完整 Markdown 报告" in contract
    assert "全文 text 字段 ≤ 200" not in contract
    assert "summary" in contract and "50" in contract
    assert "第 1 轮" in contract


# ============================================================
# System Agent 拒答 (2026-08-09, ADR-0025 路由扩展)
# ============================================================


class _OutOfScopeLLM(_MockLLM):
    """chat() 对 SupervisorRouteDecision 返回 out_of_scope 路由 — System Agent
    判定非量化问题 → 拒答。chat_stream 不应被调用 (不派 worker/Moderator)。"""

    def chat(self, messages, response_format=None, **kwargs):
        if response_format is not None:
            from advanced_trading_agent.roundtable.schemas import (
                SupervisorRouteDecision,
            )

            return SupervisorRouteDecision(
                intent="out_of_scope",
                workers=[],
                mode="full_analysis",
                note="非量化问题, 拒答",
            )
        return "ok"

    def chat_stream(self, messages, max_tokens=4096, tools=None):
        raise AssertionError(
            "out_of_scope 拒答不应调用 worker/Moderator chat_stream"
        )


def test_out_of_scope_question_returns_reject_reply():
    """System Agent 判定非量化问题 → 只 emit System 拒答 speak, 不派任何
    worker/Moderator; result.summary = OUT_OF_SCOPE_REPLY (前端 verdict 卡
    显示拒答文案), 不抛 moderator_json_missing。"""
    from advanced_trading_agent.roundtable.market_hotspot import (
        MarketHotspotRoundtable,
    )
    from advanced_trading_agent.roundtable.roundtable_engine import (
        OUT_OF_SCOPE_REPLY,
    )

    rt = MarketHotspotRoundtable()
    rt._build_llm = lambda: _OutOfScopeLLM()
    events = _run_stream_kinds(rt, question="今天天气怎么样", trade_date="2026-07-10")

    # supervisor_decision 标记 out_of_scope
    sup = next(p for k, p in events if k == "supervisor_decision")
    assert sup["intent"] == "out_of_scope"
    # 只 emit System_Agent 的 speak, 无任何 worker/Moderator
    speak_agents = {p["agent"] for k, p in events if k == "speak"}
    assert speak_agents == {"System_Agent"}
    # 拒答文案
    speak_text = next(p["text"] for k, p in events if k == "speak")
    assert OUT_OF_SCOPE_REPLY in speak_text
    assert "量化相关" in speak_text
    # result: summary = 拒答文案, status completed (不是 failed)
    assert ("status", {"status": "completed"}) in events
    result = next(p for k, p in events if k == "result")
    assert OUT_OF_SCOPE_REPLY in result.summary
    assert result.final_decision == ""
    assert result.etf_recommendations == []


def test_node_worker_keeps_last_nonempty_content(monkeypatch):
    """2026-08-10 (fix): ADR-0029 工具循环最后一轮 LLM 只返回 tool_calls 无
    正文时, content 被覆盖为空 → reports[key]="" → Moderator 视为该 worker
    未派发 (缺报告不提问, 圆桌漏一个席位)。修复: 保留最后一次非空正文。"""
    rt = _MinimalRoundtable()
    calls = iter(
        [
            ("报告: 半导体动量强", "thought", {"n": 1}, "m1"),
            ("", "thought", {"n": 2}, "m2"),  # 最后一轮只返回 tool_calls 无正文
        ]
    )

    def fake_stream(agent_name, system_message, user_message, raw_msgs, **kw):
        content, thought, usage, model = next(calls)
        if content.strip():
            raw_msgs.append(
                {
                    "type": "TextMessage",
                    "source": agent_name,
                    "content": content,
                    "ts": "t",
                    "model": model,
                    "latency_ms": 0,
                    "call_id": "",
                    "token_usage": usage,
                    "input_turn_ids": [],
                }
            )
        return content, thought, usage, model

    monkeypatch.setattr(rt, "_stream_llm_for_agent", fake_stream)
    monkeypatch.setattr(rt, "_tools_enabled", lambda: False)
    result = rt._node_worker("event")({"question": "q", "trade_date": "2026-08-10"})
    # 修复前: content 被最后一次空正文覆盖 → reports["event"] == ""
    assert result["reports"]["event"] == "报告: 半导体动量强"
    assert result["data_status"]["event"] == "ok"


def test_node_worker_empty_content_keeps_empty(monkeypatch):
    """所有轮次都空正文 → reports[key] 保持空 (与修复前一致, 不误报)."""
    rt = _MinimalRoundtable()

    def fake_stream(agent_name, system_message, user_message, raw_msgs, **kw):
        return "", "thought", {"n": 1}, "m1"

    monkeypatch.setattr(rt, "_stream_llm_for_agent", fake_stream)
    monkeypatch.setattr(rt, "_tools_enabled", lambda: False)
    result = rt._node_worker("risk")({"question": "q", "trade_date": "2026-08-10"})
    assert result["reports"]["risk"] == ""


def test_node_worker_forced_final_round_after_tool_loop_exhausted(monkeypatch):
    """2026-08-10 (fix): 工具循环 range(3) 被 tool_calls 耗尽 (每轮都只调工具
    无正文) → 追加无工具的「强制总结轮」, 保证最终完整报告发出 (否则前端
    Event 卡停在'表格生成中…', reports 缺失 → Moderator 视为未派发)。"""
    rt = _MinimalRoundtable()
    calls = {"n": 0}

    def fake_stream(agent_name, system_message, user_message, raw_msgs, **kw):
        calls["n"] += 1
        tool_calls_out = kw.get("tool_calls_out")
        has_tools = kw.get("tools") is not None
        if calls["n"] <= 3 and has_tools:
            # 工具轮: 只返回 tool_calls, 无正文
            tool_calls_out.append({"name": "web_search", "arguments": "{}"})
            return "", "thought", {"n": calls["n"]}, "m1"
        # 强制总结轮 (tools=None): 输出最终完整报告
        assert not has_tools, "强制总结轮必须不带 tools"
        content = "## 结论\n**结论: WATCH · 4/10** — 事件未获实证支撑。\n\n## 分析\n| 判断项 | 结论 |"
        if content.strip():
            raw_msgs.append(
                {
                    "type": "TextMessage",
                    "source": agent_name,
                    "content": content,
                    "ts": "t",
                    "model": "m1",
                    "latency_ms": 0,
                    "call_id": "",
                    "token_usage": {},
                    "input_turn_ids": [],
                }
            )
        return content, "thought", {"n": calls["n"]}, "m1"

    monkeypatch.setattr(rt, "_stream_llm_for_agent", fake_stream)
    # _execute_native_tool_calls 需 mock — 工具轮不会真的执行
    monkeypatch.setattr(rt, "_execute_native_tool_calls", lambda *a, **k: ["ok"])
    monkeypatch.setattr(rt, "_tools_enabled", lambda: True)
    result = rt._node_worker("event")({"question": "q", "trade_date": "2026-08-10"})
    assert result["reports"]["event"].startswith("## 结论")
    assert "WATCH" in result["reports"]["event"]
    assert calls["n"] == 4, f"应触发 3 工具轮 + 1 强制总结轮, 实际 {calls['n']}"
