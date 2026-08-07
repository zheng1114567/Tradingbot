"""GraphFlow 失败处理 tests (ADR-0018 PR-2b, 用户决策: 删 RoundRobin 圆桌).

覆盖 _run_autogen_roundtable 的失败路径 (GraphFlow 是唯一决策路径):
- GraphFlow 构建失败 → 抛 RoundtableRunError (error_code=graphflow_build_error)
- GraphFlow 流异常 / 超时 → 抛 RoundtableRunError
- GraphFlow 未收敛 (Moderator 没出 final JSON) → 抛 RoundtableRunError
- 收敛 + 解析失败 → 抛 RoundtableRunError (moderator_parse_error)
- 收敛 + 解析成功 → 正常 result

ADR-0019 (2026-08-06): 所有失败路径直接抛 RoundtableRunError (不再
返回带 error_code 的 fallback result, 不静默降级).
"""

from __future__ import annotations

import asyncio
import pytest
from unittest.mock import MagicMock, patch

from advanced_trading_agent.roundtable.base_autogen_roundtable import (
    BaseAutoGenRoundtable,
    BaseRoundtableResult,
)


class _GraphFlowStub(BaseAutoGenRoundtable):
    """可编程 stub: 用 fake team 替代真实 AutoGen GraphFlow."""

    def _build_agents(self, model_client, **_kwargs):
        return [MagicMock(name=f"Agent_{i}") for i in range(5)]

    def _build_task_prompt(self, **_kwargs):
        return "task"

    def _build_model_client(self):
        return MagicMock()

    def _build_moderator_contract(self):
        return "{}"

    def _parse_output(self, raw_messages, **_kwargs):
        return BaseRoundtableResult(raw_messages=list(raw_messages))


def _make_fake_team(
    messages: list[dict], *, raises: Exception | None = None
) -> MagicMock:
    """Team whose run_stream yields serialized message dicts (or raises)."""

    class _FakeStream:
        def __init__(self, items, exc):
            self._items = items
            self._exc = exc

        def __aiter__(self):
            self._iter = iter(self._items)
            return self

        async def __anext__(self):
            try:
                return next(self._iter)
            except StopIteration:
                if self._exc is not None:
                    raise self._exc
                raise StopAsyncIteration

    team = MagicMock()
    team.run_stream = lambda task=None: _FakeStream(messages, raises)
    return team


def _as_event(msg: dict, **kwargs) -> dict:
    """Stand-in for _serialize_event: 返回序列化 dict + type 字段."""
    out = dict(msg)
    out.setdefault("type", "TextMessage")
    return out


def _with_type(messages: list[dict]) -> list[dict]:
    """期望值: 每个 msg 都带 type=TextMessage (与 _as_event 对齐)."""
    return [_as_event(m) for m in messages]


def _run(rt, **kwargs):
    return asyncio.run(rt._run_autogen_roundtable(**kwargs))


# ------------------------------------------------------------------
# 1. GraphFlow 收敛 + 解析成功 → 正常 result
# ------------------------------------------------------------------
def test_graph_flow_converged_returns_parsed_result() -> None:
    """Moderator 输出 final JSON → 收敛, 直接解析返回."""
    rt = _GraphFlowStub()
    graph_msgs = [
        {"source": "Market_Agent", "content": "第一轮报告"},
        {
            "source": "System_Moderator",
            "content": '{"final_decision": "RECOMMEND", "pressure": "upgrade"}',
        },
    ]
    graph_team = _make_fake_team(graph_msgs)

    with (
        patch.object(rt, "_build_graph_flow", return_value=graph_team) as mock_build,
        patch.object(rt, "_serialize_event", side_effect=_as_event),
    ):
        result = _run(rt, ticker="000001.SZ")
    assert mock_build.called
    assert isinstance(result, BaseRoundtableResult)
    assert result.raw_messages == _with_type(graph_msgs)
    assert result.status.value == "completed"


# ------------------------------------------------------------------
# 2. GraphFlow 构建失败 → 抛 RoundtableRunError (ADR-0019)
# ------------------------------------------------------------------
def test_graph_flow_build_failure_raises() -> None:
    """_build_graph_flow 抛异常 (拓扑不合法) → 直接抛 RoundtableRunError."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        RoundtableRunError,
    )

    rt = _GraphFlowStub()
    with patch.object(rt, "_build_graph_flow", side_effect=ValueError("graph invalid")):
        with pytest.raises(RoundtableRunError) as exc_info:
            _run(rt, ticker="000001.SZ")
    assert exc_info.value.error_code == "graphflow_build_error"
    assert "graph invalid" in str(exc_info.value)


# ------------------------------------------------------------------
# 3. GraphFlow 流异常 → 抛 RoundtableRunError
# ------------------------------------------------------------------
def test_graph_flow_stream_error_raises() -> None:
    """GraphFlow 运行中抛异常 (LLM 故障) → 直接抛 RoundtableRunError."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        RoundtableRunError,
    )

    rt = _GraphFlowStub()
    graph_team = _make_fake_team(
        [{"source": "Market_Agent", "content": "半条"}],
        raises=RuntimeError("llm down"),
    )
    with (
        patch.object(rt, "_build_graph_flow", return_value=graph_team),
        patch.object(rt, "_serialize_event", side_effect=_as_event),
    ):
        with pytest.raises(RoundtableRunError) as exc_info:
            _run(rt, ticker="000001.SZ")
    assert exc_info.value.error_code == "autogen_stream_error"
    assert "llm down" in str(exc_info.value)
    # 已收的消息保留 (审计用)
    assert exc_info.value.raw_messages == _with_type(
        [{"source": "Market_Agent", "content": "半条"}]
    )


# ------------------------------------------------------------------
# 4. GraphFlow 超时 → 抛 RoundtableRunError
# ------------------------------------------------------------------
def test_graph_flow_timeout_raises() -> None:
    """GraphFlow 超时 → 直接抛 RoundtableRunError (timeout error_code)."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        RoundtableRunError,
    )

    rt = _GraphFlowStub()
    rt.timeout_seconds = 0.001  # 立即超时

    async def _slow_stream(task=None):
        await asyncio.sleep(0.05)
        yield _as_event({"source": "Market_Agent", "content": "太慢"})

    graph_team = MagicMock()
    graph_team.run_stream = _slow_stream
    with (
        patch.object(rt, "_build_graph_flow", return_value=graph_team),
        patch.object(rt, "_serialize_event", side_effect=_as_event),
    ):
        with pytest.raises(RoundtableRunError) as exc_info:
            _run(rt, ticker="000001.SZ")
    assert exc_info.value.error_code.startswith("timeout")


# ------------------------------------------------------------------
# 5. GraphFlow 未收敛 → 抛 RoundtableRunError
# ------------------------------------------------------------------
def test_graph_flow_not_converged_raises() -> None:
    """Moderator 没出 final JSON (GraphFlow 空转) → 未收敛, 直接抛错.

    用户决策: 不再降级 RoundRobin, 未收敛即失败 (ADR-0019: 不再返回
    fallback result).
    """
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        RoundtableRunError,
    )

    rt = _GraphFlowStub()
    graph_msgs = [
        {"source": "Market_Agent", "content": "第一轮报告"},
        {"source": "System_Moderator", "content": "提问, 无 final JSON"},
    ]
    graph_team = _make_fake_team(graph_msgs)
    with (
        patch.object(rt, "_build_graph_flow", return_value=graph_team),
        patch.object(rt, "_serialize_event", side_effect=_as_event),
    ):
        with pytest.raises(RoundtableRunError) as exc_info:
            _run(rt, ticker="000001.SZ")
    assert exc_info.value.error_code == "moderator_final_json_missing"
    # 已收的消息保留 (审计用)
    assert exc_info.value.raw_messages == _with_type(graph_msgs)


# ------------------------------------------------------------------
# 6. 收敛 + 解析失败 → 抛 RoundtableRunError (red line 2)
# ------------------------------------------------------------------
def test_parse_failure_raises() -> None:
    """GraphFlow 收敛但 _parse_output 抛异常 → 直接抛 RoundtableRunError."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        RoundtableRunError,
    )

    rt = _GraphFlowStub()
    graph_msgs = [
        {
            "source": "System_Moderator",
            "content": '{"final_decision": "RECOMMEND", "pressure": "upgrade"}',
        },
    ]
    graph_team = _make_fake_team(graph_msgs)

    def _boom(raw_messages, **kwargs):
        raise ValueError("schema fail")

    with (
        patch.object(rt, "_build_graph_flow", return_value=graph_team),
        patch.object(rt, "_parse_output", side_effect=_boom),
        patch.object(rt, "_serialize_event", side_effect=_as_event),
    ):
        with pytest.raises(RoundtableRunError) as exc_info:
            _run(rt, ticker="000001.SZ")
    assert exc_info.value.error_code == "moderator_parse_error"
    assert "schema fail" in str(exc_info.value)


# ── ADR-0019: 失败路径改为直接报错 (不再返回 fallback result) ──


def test_graphflow_build_error_raises_instead_of_fallback():
    """GraphFlow 构建失败 → 抛 RoundtableRunError, 不返回 fallback result."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        RoundtableRunError,
    )

    stub = _GraphFlowStub()
    with patch.object(stub, "_build_graph_flow", side_effect=RuntimeError("boom")):
        with pytest.raises(RoundtableRunError) as exc_info:
            asyncio.run(stub.run())
    assert "graphflow_build_error" in str(exc_info.value)


def test_graphflow_timeout_raises_instead_of_fallback():
    """GraphFlow 流超时 → 抛 RoundtableRunError, 不返回 fallback result."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        RoundtableRunError,
    )

    stub = _GraphFlowStub()
    fake_team = _make_fake_team([], raises=TimeoutError("slow"))
    with patch.object(stub, "_build_graph_flow", return_value=fake_team):
        with pytest.raises(RoundtableRunError):
            asyncio.run(stub.run())


def test_moderator_no_final_json_raises():
    """Moderator 没出 final JSON → 抛 RoundtableRunError."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        RoundtableRunError,
    )

    stub = _GraphFlowStub()
    fake_team = _make_fake_team(
        [{"type": "TextMessage", "content": "这是讨论不是 JSON"}]
    )
    with patch.object(stub, "_build_graph_flow", return_value=fake_team):
        with pytest.raises(RoundtableRunError):
            asyncio.run(stub.run())
