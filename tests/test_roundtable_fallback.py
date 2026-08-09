"""LangGraph 圆桌失败处理 tests (ADR-0023/0025 + ADR-0019).

覆盖 BaseRoundtableEngine.run_stream 的失败路径 (LangGraph supervisor 引擎,
AutoGen GraphFlow 已删除, 2026-08-08):
- 收敛成功 → run_stream yield status(completed) + result (非 fallback)
- 图构建失败 → 直接抛错 (不返回 fallback result)
- round1 worker LLM 流异常 → RoundtableRunError (error_code 含 worker_)
- 超时 → RoundtableRunError (error_code=timeout)
- Moderator 终裁 JSON 缺失 → RoundtableRunError (error_code=moderator_json_missing)
- 解析失败 → RoundtableRunError (error_code=moderator_parse_error)

ADR-0019 (2026-08-06): 所有失败路径直接抛 RoundtableRunError (不再返回
带 error_code 的 fallback result), 失败时不会产生 ("result", ...) 事件.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any
from unittest.mock import patch

import pytest

from advanced_trading_agent.roundtable.market_hotspot import (
    MarketHotspotRoundtable,
    MarketHotspotRoundtableResult,
)
from advanced_trading_agent.roundtable.roundtable_engine import (
    RoundtableRunError,
)
from advanced_trading_agent.roundtable.schemas import SupervisorRouteDecision

# Moderator 终裁 JSON (ADR-0018: final_decision + pressure + etf_recommendations)
FINAL_VERDICT = {
    "summary": "半导体资金面强, 风险可控",
    "verdict": "半导体动量和资金面较强, 可列入观察池。本结论不构成交易建议。",
    "final_decision": "RECOMMEND",
    "pressure": "upgrade",
    "etf_recommendations": [
        {"code": "512480.SH", "name": "半导体ETF", "reason": "板块热度靠前"}
    ],
}

# round1 worker 报告 (末尾 JSON 块: agent/stance/data_status/summary)
WORKER_REPORT = (
    "板块层面: 半导体资金流入靠前。\n"
    '{"agent": "Market_Agent", "stance": "support", "data_status": "ok", '
    '"summary": "半导体强"}'
)

BASE_KWARGS: dict[str, Any] = {
    "question": "市场热点分析",
    "trade_date": "2026-08-05",
    "top_sectors": [{"sector": "半导体", "score": 8.5, "change_pct": 3.2}],
    "gainers": [],
    "etf_pool": [
        {"code": "512480.SH", "name": "半导体ETF", "sector": "半导体", "score": 8.5}
    ],
}


class MockLLM:
    """LangGraph 引擎 mock (ADR-0023/0025).

    * ``chat``: response_format 是 SupervisorRouteDecision 时返回结构化路由
      (全 4 worker + full_analysis), 其余返回普通字符串。
    * ``chat_stream``: 普通 generator, 按 ``messages[-1]["content"]`` 关键词
      分支 — 含"最终裁定"→ 终裁 JSON; 含"整合以下"→ 提问; 含"第一轮独立报告"
      → round1 报告 + 尾部 JSON 块; 否则 → 第二轮回应。

    可选故障注入: ``stream_error`` (chat_stream 抛异常 → worker 失败)、
    ``slow`` (time.sleep 拖慢 → 超时)、``no_final_json`` (终裁轮输出纯文本
    → 终裁 JSON 缺失)。
    """

    def __init__(
        self,
        *,
        stream_error: Exception | None = None,
        slow: bool = False,
        no_final_json: bool = False,
    ) -> None:
        self.stream_error = stream_error
        self.slow = slow
        self.no_final_json = no_final_json

    def chat(self, messages: list[dict[str, Any]], response_format: Any = None, **kwargs: Any) -> Any:
        if response_format is SupervisorRouteDecision:
            return SupervisorRouteDecision(
                intent="market_hotspot",
                workers=["market", "event", "analysis", "risk"],
                mode="full_analysis",
            )
        if response_format is not None:
            # 2026-08-13: 引擎结构化终裁通道 (ModeratorFinalVerdict) — mock 返回 schema 对象
            if self.no_final_json:
                # no_final_json 失败路径: 结构化通道也失败 → 终裁 JSON 缺失
                raise RuntimeError("no final json (mock)")
            from advanced_trading_agent.roundtable.schemas import ModeratorFinalVerdict

            return ModeratorFinalVerdict(
                summary="半导体资金面强, 风险可控",
                verdict="半导体动量和资金面较强, 可列入观察池。本结论不构成交易建议。",
                final_decision="RECOMMEND",
                pressure="upgrade",
                etf_recommendations=[
                    {"code": "512480.SH", "name": "半导体ETF", "reason": "板块热度靠前"}
                ],
            )
        return "ok"

    def chat_stream(self, messages: list[dict[str, Any]], max_tokens: int = 4096, **kwargs: Any):
        if self.slow:
            time.sleep(0.05)
        if self.stream_error is not None:
            raise self.stream_error
        user = str(messages[-1]["content"])
        if "最终裁定" in user:
            text = (
                "最终裁定: 数据不足, 无法给出推荐, 仅供参考。"
                if self.no_final_json
                else json.dumps(FINAL_VERDICT, ensure_ascii=False)
            )
        elif "整合以下" in user:
            text = "针对各 agent 的提问: 请补充半导体资金流数据。"
        elif "第一轮独立报告" in user:
            text = WORKER_REPORT
        else:
            text = "第二轮回应: 已按提问补充。"
        yield ("text", text)
        return {"usage": {}, "model": "mock-model"}


def _make_rt(**llm_kwargs: Any) -> MarketHotspotRoundtable:
    """Build a roundtable with the mock LLM wired in (provider=mock)."""
    rt = MarketHotspotRoundtable(provider="mock", model="mock-model")
    rt._build_llm = lambda: MockLLM(**llm_kwargs)
    return rt


async def _run_stream_collect(
    rt: MarketHotspotRoundtable, **kwargs: Any
) -> tuple[list[tuple[str, Any]], RoundtableRunError | None]:
    """Collect all run_stream events; capture (not raise) RoundtableRunError."""
    events: list[tuple[str, Any]] = []
    error: RoundtableRunError | None = None
    try:
        async for ev in rt.run_stream(**kwargs):
            events.append(ev)
    except RoundtableRunError as exc:
        error = exc
    return events, error


# ------------------------------------------------------------------
# 1. 收敛 + 解析成功 → 正常 result (非 fallback)
# ------------------------------------------------------------------
def test_graph_flow_converged_returns_parsed_result() -> None:
    """LangGraph 全链收敛 (Moderator 输出终裁 JSON) → run_stream 最后 yield
    status(completed) + result (非 fallback result)."""
    rt = _make_rt()
    events, error = asyncio.run(_run_stream_collect(rt, **BASE_KWARGS))
    assert error is None
    assert ("status", {"status": "completed"}) in events
    results = [payload for kind, payload in events if kind == "result"]
    assert len(results) == 1
    result = results[0]
    assert isinstance(result, MarketHotspotRoundtableResult)
    assert result.status.value == "completed"
    assert result.final_decision == "RECOMMEND"
    assert result.etf_recommendations[0].code == "512480.SH"
    assert result.is_fallback_recommendation is False


# ------------------------------------------------------------------
# 2. 图构建失败 → 直接抛错 (ADR-0019: 不返回 fallback result)
# ------------------------------------------------------------------
def test_graph_flow_build_failure_raises() -> None:
    """LangGraph 图构建 (StateGraph.compile) 失败 → run_stream 直接抛错,
    不返回 fallback result."""
    rt = _make_rt()
    with patch.object(rt, "_build_graph", side_effect=ValueError("graph invalid")):
        with pytest.raises(ValueError, match="graph invalid"):
            asyncio.run(_run_stream_collect(rt, **BASE_KWARGS))


# ------------------------------------------------------------------
# 3. round1 worker LLM 流异常 → RoundtableRunError (worker_)
# ------------------------------------------------------------------
def test_graph_flow_stream_error_raises() -> None:
    """round1 worker 的 chat_stream 抛异常 → 包成 RoundtableRunError
    (error_code 含 worker_), 且不产生 result 事件."""
    rt = _make_rt(stream_error=RuntimeError("llm down"))
    events, error = asyncio.run(_run_stream_collect(rt, **BASE_KWARGS))
    assert error is not None
    assert "worker_" in error.error_code
    assert "llm down" in str(error)
    # ADR-0019: 失败不产生 result 事件
    assert not any(kind == "result" for kind, _ in events)


# ------------------------------------------------------------------
# 4. 超时 → RoundtableRunError (timeout)
# ------------------------------------------------------------------
def test_graph_flow_timeout_raises() -> None:
    """chat_stream 用 time.sleep 拖慢 → 超过 timeout_seconds → 抛
    RoundtableRunError (error_code=timeout), 且不产生 result 事件."""
    rt = _make_rt(slow=True)
    rt.timeout_seconds = 0.001
    events, error = asyncio.run(_run_stream_collect(rt, **BASE_KWARGS))
    assert error is not None
    assert error.error_code.startswith("timeout")
    assert ("status", {"status": "timeout"}) in events
    assert not any(kind == "result" for kind, _ in events)


# ------------------------------------------------------------------
# 5. 终裁 JSON 缺失 (不收敛) → RoundtableRunError (moderator_json_missing)
# ------------------------------------------------------------------
def test_graph_flow_not_converged_raises() -> None:
    """终裁轮输出不含 final_decision 的文本 → 终裁 JSON 缺失, 直接抛
    RoundtableRunError (moderator_json_missing), 且不产生 result 事件."""
    rt = _make_rt(no_final_json=True)
    events, error = asyncio.run(_run_stream_collect(rt, **BASE_KWARGS))
    assert error is not None
    assert error.error_code == "moderator_json_missing"
    assert not any(kind == "result" for kind, _ in events)


# ------------------------------------------------------------------
# 6. graph.astream 层异常 → RoundtableRunError (langgraph_stream_error)
# ------------------------------------------------------------------
def test_graphflow_build_error_raises_instead_of_fallback() -> None:
    """graph.astream 运行中抛异常 → 抛 RoundtableRunError
    (langgraph_stream_error), 不返回 fallback result."""
    rt = _make_rt()

    class _BrokenGraph:
        async def astream(self, state, config=None, stream_mode=None):
            raise RuntimeError("graph stream boom")
            yield  # pragma: no cover - make this an async generator function

        async def aget_state(self, config=None):
            raise AssertionError("unreachable")

    with patch.object(rt, "_build_graph", return_value=_BrokenGraph()):
        with pytest.raises(RoundtableRunError) as exc_info:
            rt.run(**BASE_KWARGS)
    assert exc_info.value.error_code == "langgraph_stream_error"
    assert "graph stream boom" in str(exc_info.value)


# ------------------------------------------------------------------
# 7. 超时 → RoundtableRunError (timeout), 不返回 fallback
# ------------------------------------------------------------------
def test_graphflow_timeout_raises_instead_of_fallback() -> None:
    """图流阻塞超过 timeout → 抛 RoundtableRunError (timeout),
    不返回 fallback result."""
    rt = _make_rt()
    rt.timeout_seconds = 0.001

    class _SlowGraph:
        async def astream(self, state, config=None, stream_mode=None):
            await asyncio.sleep(0.05)
            yield ("status", {"status": "timeout"})

        async def aget_state(self, config=None):
            return None

    with patch.object(rt, "_build_graph", return_value=_SlowGraph()):
        with pytest.raises(RoundtableRunError) as exc_info:
            rt.run(**BASE_KWARGS)
    assert exc_info.value.error_code == "timeout"


# ------------------------------------------------------------------
# 8. Moderator 终裁缺 final JSON → RoundtableRunError (moderator_json_missing)
# ------------------------------------------------------------------
def test_moderator_no_final_json_raises() -> None:
    """_parse_final_decision 收到不含 final_decision 的内容 → 抛
    RoundtableRunError (moderator_json_missing)."""
    rt = _make_rt()
    state = {"force_neutral": False, "reports": {"market": "报告"}, "round2": {}}
    with pytest.raises(RoundtableRunError) as exc_info:
        rt._parse_final_decision("最终裁定: 数据不足, 无推荐, 仅供参考。", state, [])
    assert exc_info.value.error_code == "moderator_json_missing"
    assert "final_decision" in exc_info.value.reason


# ------------------------------------------------------------------
# 9. 解析失败 → RoundtableRunError (moderator_parse_error)
# ------------------------------------------------------------------
def test_parse_failure_raises() -> None:
    """解析路径收到非法 raw_messages (Auditor 无终裁 JSON) → 抛
    RoundtableRunError (error_code=moderator_parse_error)."""
    rt = _make_rt()
    raw_messages = [
        {"type": "TextMessage", "source": "Auditor_Agent", "content": "没有终裁 JSON"}
    ]
    with pytest.raises(RoundtableRunError) as exc_info:
        rt._parse_output_or_raise(
            raw_messages,
            reason_prefix="langgraph",
            question=BASE_KWARGS["question"],
            trade_date=BASE_KWARGS["trade_date"],
            top_sectors=BASE_KWARGS["top_sectors"],
            gainers=BASE_KWARGS["gainers"],
            etf_pool=BASE_KWARGS["etf_pool"],
        )
    assert exc_info.value.error_code == "moderator_parse_error"
    assert "moderator_parse_error" in str(exc_info.value)
