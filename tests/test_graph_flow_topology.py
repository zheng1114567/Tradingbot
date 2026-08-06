"""GraphFlow 双轮拓扑 tests (ADR-0018 PR-2b).

覆盖:
- _build_graph_flow 构建的 GraphFlow 拓扑 (节点/边/条件/入口)
- 双轮回流: Moderator 不含 final JSON → 回 Market 第二轮
- 终止: Moderator 含 final JSON → END (leaf) 自然终止
- 结构化终止检测 _is_moderator_final_json 的边界
"""

from __future__ import annotations

from unittest.mock import MagicMock

from advanced_trading_agent.roundtable.base_autogen_roundtable import (
    _is_moderator_final_json,
)


# ============================================================
# 1. _is_moderator_final_json 结构化终止检测
# ============================================================


def test_is_moderator_final_json_true_on_final_block() -> None:
    """Moderator 消息含 final_decision + pressure JSON → True."""
    msg = MagicMock()
    msg.source = "System_Moderator"
    msg.content = '说明文字 {"final_decision": "RECOMMEND", "pressure": "upgrade"} 结尾'
    assert _is_moderator_final_json([msg]) is True


def test_is_moderator_final_json_auditor_alias() -> None:
    """market_hotspot 的 Auditor_Agent 也视为 Moderator."""
    msg = MagicMock()
    msg.source = "Auditor_Agent"
    msg.content = '{"final_decision": "WATCH", "pressure": "neutral"}'
    assert _is_moderator_final_json([msg]) is True


def test_is_moderator_final_json_wrong_source() -> None:
    """非 Moderator source → False."""
    msg = MagicMock()
    msg.source = "Market_Agent"
    msg.content = '{"final_decision": "RECOMMEND", "pressure": "upgrade"}'
    assert _is_moderator_final_json([msg]) is False


def test_is_moderator_final_json_missing_pressure() -> None:
    """缺 pressure 字段 → False (防止提问阶段误判)."""
    msg = MagicMock()
    msg.source = "System_Moderator"
    msg.content = '{"final_decision": "RECOMMEND"}'
    assert _is_moderator_final_json([msg]) is False


def test_is_moderator_final_json_question_only() -> None:
    """Moderator 第一轮提问 (无 JSON) → False."""
    msg = MagicMock()
    msg.source = "System_Moderator"
    msg.content = "Market 请解释资金背离与政策利好的矛盾。"
    assert _is_moderator_final_json([msg]) is False


def test_is_moderator_final_json_empty_messages() -> None:
    assert _is_moderator_final_json([]) is False


# ============================================================
# 2. GraphFlow 拓扑构建
# ============================================================


def _make_agents():
    """创建 6 个真实 AssistantAgent (fake model client), 名字与生产一致."""
    from autogen_agentchat.agents import AssistantAgent

    class _FakeModelClient:
        def __init__(self, replies: list[str]):
            self._replies = list(replies)
            self.model_info = {
                "function_calling": False,
                "json_output": True,
                "vision": False,
                "family": "unknown",
            }

        async def create(
            self,
            messages,
            *,
            tools=[],
            tool_choice="auto",
            json_output=None,
            extra_create_args={},
            cancellation_token=None,
            **kw,
        ):
            from autogen_core.models import CreateResult, RequestUsage

            reply = self._replies.pop(0) if self._replies else "(no more replies)"
            return CreateResult(
                finish_reason="stop",
                content=reply,
                usage=RequestUsage(prompt_tokens=1, completion_tokens=1),
                cached=False,
            )

        async def close(self):
            pass

    return [
        AssistantAgent(
            name="Market_Agent", model_client=_FakeModelClient(["m1", "m2"])
        ),
        AssistantAgent(name="Event_Agent", model_client=_FakeModelClient(["e1", "e2"])),
        AssistantAgent(
            name="Analysis_Agent", model_client=_FakeModelClient(["a1", "a2"])
        ),
        AssistantAgent(name="Risk_Agent", model_client=_FakeModelClient(["r1", "r2"])),
        AssistantAgent(
            name="System_Moderator",
            model_client=_FakeModelClient(
                ["q1", '{"final_decision": "RECOMMEND", "pressure": "upgrade"}']
            ),
        ),
        AssistantAgent(name="System_End", model_client=_FakeModelClient(["END"])),
    ]


def test_build_graph_flow_returns_graph_flow_with_6_nodes() -> None:
    """_build_graph_flow 返回 GraphFlow, 图含 5 业务 agent + System_End 哨兵."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        BaseAutoGenRoundtable,
    )

    # 用真实子类的方法做最小实例
    class _Stub(BaseAutoGenRoundtable):
        def _build_agents(self, *a, **kw):
            return _make_agents()

        def _build_task_prompt(self, **kw):
            return "task"

        def _build_moderator_contract(self):
            return "{}"

        def _parse_output(self, raw_messages, **kw):
            return None

    rt = _Stub()
    agents = _make_agents()
    team = rt._build_graph_flow(agents, task="开始")
    assert team is not None
    graph = team._graph
    # 6 个节点: Market / Event / Analysis / Risk / Moderator / End
    assert set(graph.nodes.keys()) == {
        "Market_Agent",
        "Event_Agent",
        "Analysis_Agent",
        "Risk_Agent",
        "System_Moderator",
        "System_End",
    }
    # 入口 = Market
    assert graph.default_start_node == "Market_Agent"
    # leaf = System_End (唯一无出边)
    leaves = {n for n, node in graph.nodes.items() if not node.edges}
    assert leaves == {"System_End"}


def test_build_graph_flow_moderator_conditional_edges() -> None:
    """Moderator 两条条件出边: 含 final → End; 不含 → Market 回流."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        BaseAutoGenRoundtable,
    )

    class _Stub(BaseAutoGenRoundtable):
        def _build_agents(self, *a, **kw):
            return _make_agents()

        def _build_task_prompt(self, **kw):
            return "task"

        def _build_moderator_contract(self):
            return "{}"

        def _parse_output(self, raw_messages, **kw):
            return None

    rt = _Stub()
    agents = _make_agents()
    team = rt._build_graph_flow(agents, task="开始")
    graph = team._graph

    moderator_node = graph.nodes["System_Moderator"]
    # 两条出边, 都有 condition (graph_validate 强制, 不能混用无条件)
    assert len(moderator_node.edges) == 2
    for edge in moderator_node.edges:
        assert edge.condition_function is not None, (
            f"Moderator 出边 {edge.target} 必须是条件边"
        )
    targets = {edge.target for edge in moderator_node.edges}
    assert targets == {"System_End", "Market_Agent"}


def test_build_graph_flow_linear_first_round_edges() -> None:
    """第一轮线性链: Market→Event→Analysis→Risk→Moderator (无条件边)."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        BaseAutoGenRoundtable,
    )

    class _Stub(BaseAutoGenRoundtable):
        def _build_agents(self, *a, **kw):
            return _make_agents()

        def _build_task_prompt(self, **kw):
            return "task"

        def _build_moderator_contract(self):
            return "{}"

        def _parse_output(self, raw_messages, **kw):
            return None

    rt = _Stub()
    agents = _make_agents()
    team = rt._build_graph_flow(agents, task="开始")
    graph = team._graph

    linear = [
        ("Market_Agent", "Event_Agent"),
        ("Event_Agent", "Analysis_Agent"),
        ("Analysis_Agent", "Risk_Agent"),
        ("Risk_Agent", "System_Moderator"),
    ]
    for src, dst in linear:
        node = graph.nodes[src]
        assert any(edge.target == dst for edge in node.edges), f"缺边 {src} → {dst}"


# ============================================================
# 3. 双轮执行语义 (集成, fake LLM)
# ============================================================


def _run_team(team) -> list[tuple[str, str]]:
    """同步驱动 GraphFlow 并收集 (source, content) 序列."""
    import asyncio

    async def _collect():
        speak: list[tuple[str, str]] = []
        async for ev in team.run_stream(task="开始"):
            if type(ev).__name__ == "TextMessage" and ev.source != "user":
                speak.append((ev.source, ev.content))
        return speak

    return asyncio.run(_collect())


def test_graph_flow_runs_two_rounds_and_terminates() -> None:
    """完整跑一遍: 双轮 + Moderator 裁定 → System_End, 消息序列符合预期."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        BaseAutoGenRoundtable,
    )

    class _Stub(BaseAutoGenRoundtable):
        def _build_agents(self, *a, **kw):
            return _make_agents()

        def _build_task_prompt(self, **kw):
            return "task"

        def _build_moderator_contract(self):
            return "{}"

        def _parse_output(self, raw_messages, **kw):
            return None

    rt = _Stub()
    agents = _make_agents()
    team = rt._build_graph_flow(agents, task="开始")

    speak = _run_team(team)

    # 期望序列: 一轮 5 发言 + 回流 4 发言 + Moderator 裁定 + End
    sources = [s for s, _ in speak]
    assert sources[0] == "Market_Agent"
    # 第一轮
    assert sources[:5] == [
        "Market_Agent",
        "Event_Agent",
        "Analysis_Agent",
        "Risk_Agent",
        "System_Moderator",
    ]
    # Moderator 第一轮是提问 (不含 final JSON) → 回流第二轮
    assert '"final_decision"' not in speak[4][1]
    # 第二轮: Market 回应
    assert sources[5] == "Market_Agent"
    assert sources[6] == "Event_Agent"
    assert sources[7] == "Analysis_Agent"
    assert sources[8] == "Risk_Agent"
    # Moderator 裁定含 final JSON
    assert '"final_decision"' in speak[9][1]
    # END 哨兵收尾
    assert sources[-1] == "System_End"


def test_graph_flow_single_round_if_moderator_final_immediately() -> None:
    """Moderator 第一轮就出 final JSON → 不走第二轮, 直接 END."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        BaseAutoGenRoundtable,
    )

    class _Stub(BaseAutoGenRoundtable):
        def _build_agents(self, *a, **kw):
            return _make_agents()

        def _build_task_prompt(self, **kw):
            return "task"

        def _build_moderator_contract(self):
            return "{}"

        def _parse_output(self, raw_messages, **kw):
            return None

    rt = _Stub()
    agents = _make_agents()
    # 覆盖 Moderator 的 fake: 第一轮就裁定
    from autogen_agentchat.agents import AssistantAgent

    final_client = type(agents[4]._model_client)(
        [
            '{"final_decision": "WATCH", "pressure": "neutral"}',
            '{"final_decision": "WATCH", "pressure": "neutral"}',
        ]
    )
    agents[4] = AssistantAgent(name="System_Moderator", model_client=final_client)
    team = rt._build_graph_flow(agents, task="开始")

    speak = _run_team(team)

    sources = [s for s, _ in speak]
    # 只跑 1 轮 + Moderator 裁定 + END, 没有第二轮回流
    assert "Market_Agent" not in sources[5:]
    assert sources[-1] == "System_End"
    assert '"final_decision"' in speak[4][1]
