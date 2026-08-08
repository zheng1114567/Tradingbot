"""Base AutoGen roundtable shared by single-ticker / sector / watchlist paths.

Architecture (post-refactor)
---------------------------
All three analysis paths (single ticker, single sector, batch ETF watchlist)
reuse this base. Subclasses override:

* :meth:`_build_agents`        - prompt + agent roster
* :meth:`_build_task_prompt`   - opening task sent to the team
* :meth:`_build_moderator_contract` - JSON contract Moderator must emit
* :meth:`_parse_output`        - subclass-specific result coercion

Shared behaviour:

* :meth:`_serialize_event`   - includes ``ts`` / ``model`` / ``latency_ms``
* :meth:`_number_rounds`     - segment 5 agent messages per round
* :meth:`_parse_agent_json_block` - read trailing stance JSON block
* :meth:`_extract_stance_with_llm` - cheap LLM re-extraction (double-check)
* AutoGen failure & Moderator JSON failure **raise**
  :class:`RoundtableRunError` (ADR-0019): LLM/圆桌失败直接报错, 不再返回
  fallback result. (Red lines 1 & 2)
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from ..data_agent.etf_watchlist import RoundtableAgentOutput, RoundtableDialogueTurn
from ..llm.client import (
    openai_compatible_model_info,
    require_llm_api_key,
    resolve_openai_compatible_settings,
)
from .skills import RoundtableSkill

logger = logging.getLogger(__name__)

# 2026-08-08 (ADR-0022): GraphFlow + 工具集成 — autogen 的 GraphFlowManager.
# update_message_thread 用 messages[-1].source 推进图, 工具调用消息
# (ToolCallExecutionEvent / FunctionExecutionResultMessage, source=角色) 也会
# 推进 → 角色报告还没出就轮到下一位 → 乱序/提前到 Moderator。monkeypatch:
# 只有 TextMessage (角色正式发言) 才推进图, 工具消息只存历史。
_GRAPHFLOW_PATCHED = False


def _patch_graphflow_tool_propagation() -> None:
    """包装 GraphFlowManager.update_message_thread: 工具消息不推进图.

    仅在 autogen 结构匹配时生效 (try/except 静默降级, 版本变化不崩)。
    """
    global _GRAPHFLOW_PATCHED
    if _GRAPHFLOW_PATCHED:
        return
    try:
        from autogen_agentchat.messages import TextMessage
        from autogen_agentchat.teams._group_chat._graph._digraph_group_chat import (
            GraphFlowManager,
        )
        from autogen_agentchat.teams._group_chat._manager import BaseGroupChatManager
    except ImportError:  # pragma: no cover - autogen 版本变化
        return

    _orig = GraphFlowManager.update_message_thread

    async def _patched(self, messages) -> None:
        if messages and not isinstance(messages[-1], TextMessage):
            # 工具/状态消息: 只存历史 (父类), 不推进图
            await BaseGroupChatManager.update_message_thread(self, messages)
            return
        await _orig(self, messages)

    GraphFlowManager.update_message_thread = _patched  # type: ignore[method-assign]
    _GRAPHFLOW_PATCHED = True


# ============================================================
# ADR-0018 PR-2b: 结构化终止条件
# ============================================================


def _is_moderator_final_json(messages: list[Any]) -> bool:
    """检查最后一条消息是不是 Moderator 输出的含 final_decision 的 JSON.

    严格判定:
    - 必须 source == "Moderator" / "Auditor_Agent" / "System_Moderator"
    - content 含 `"final_decision"` 和 `"pressure"` 字段的合法 JSON

    同时接受 AutoGen 消息对象 (``msg.source``) 和序列化 dict
    (``msg["source"]``), 供 GraphFlow 边条件与主路径收敛判定共用.

    返回: bool. True 表示 Moderator 已经出了最终裁定, 可以终止.
    """
    if not messages:
        return False
    last = messages[-1]
    source = (
        last.get("source", "")
        if isinstance(last, dict)
        else getattr(last, "source", "")
    ) or ""
    if source not in {"Moderator", "Auditor_Agent", "System_Moderator"}:
        return False
    content = (
        last.get("content", "")
        if isinstance(last, dict)
        else getattr(last, "content", "")
    ) or ""
    if not isinstance(content, str):
        return False
    if not all(k in content for k in _MODERATOR_FINAL_FIELDS):
        return False
    match = re.search(
        r"\{[^{}]*\"final_decision\"[^{}]*\"pressure\"[^{}]*\}",
        content,
        re.DOTALL,
    )
    if not match:
        return False
    try:
        obj = json.loads(match.group(0))
        return "final_decision" in obj and "pressure" in obj
    except (json.JSONDecodeError, ValueError):
        return False


class RoundtableRunError(RuntimeError):
    """GraphFlow 圆桌失败 (ADR-0019): 直接报错, 不再返回 fallback result."""

    def __init__(
        self,
        reason: str,
        *,
        error_code: str,
        raw_messages: list[dict[str, Any]] | None = None,
    ):
        self.reason = reason
        self.error_code = error_code
        self.raw_messages = raw_messages or []
        super().__init__(f"{error_code}: {reason}")


class RoundtableStatus(str, Enum):
    """Run-level status of an AutoGen roundtable.

    Persisted in :class:`BaseRoundtableResult.status` and exposed in the
    ``to_summary_dict()`` payload so the front-end and audit trail can
    distinguish a healthy completion from a degraded / failed run.

    Values are stable strings (subclass of ``str``) so the JSON shape is
    identical whether the consumer is Python or JavaScript.
    """

    COMPLETED = "completed"
    DEGRADED = "degraded"
    FAILED = "failed"
    DETERMINISTIC_FALLBACK = "deterministic_fallback"


AGENT_SPEAKERS = {
    "Market_Agent": "Market",
    "Event_Agent": "Event",
    "Analysis_Agent": "Analysis",
    "Risk_Agent": "Risk",
    "System_Moderator": "Moderator",
}

# Known business speakers that may appear in serialized AutoGen events.  Most
# production roundtables use names from ``AGENT_SPEAKERS``; market-hotspot uses
# ``Auditor_Agent`` as its final synthesis seat.  Tests may use stub rosters
# with generic names, so forwarding cannot rely only on the local roster names.
BUSINESS_SPEAKER_SOURCES = frozenset({*AGENT_SPEAKERS, "Auditor_Agent"})

# Five agents = one "round" (Market, Event, Analysis, Risk, Moderator).
# Refactor's invariant: the segmenter increments ``round`` whenever a speaker
# already seen in the current segment re-appears.  This makes round numbering
# survive 1..N rounds and is shared by all three paths.
TEAM_SIZE = 5


@dataclass
class BaseRoundtableResult:
    """Generic result envelope for every AutoGen-driven path.

    Subclasses may extend with path-specific decision fields, but the audit
    fields (provider, agent_outputs, dialogue_records, raw_messages,
    warnings, error) are stable for the front-end and tests.

    The Phase 2 audit trail adds three new fields:

    * ``status``  - :class:`RoundtableStatus` enum value
      (completed / degraded / failed / deterministic_fallback).
    * ``error_code`` - machine-readable short reason
      (``timeout`` / ``autogen_stream_error`` / ``moderator_parse_error``
      / ``all_candidates_risk_blocked`` / …).  Stable across runs so the
      front-end can branch on it.
    * ``termination_reason`` - one of
      ``converged`` / ``risk_veto`` / ``max_rounds`` / ``timeout`` /
      ``failed`` / ``deterministic``.  Records *why* the run stopped.
    """

    provider: str = "autogen"
    mode: str = "roundtable"
    summary: str = ""
    agent_outputs: list[RoundtableAgentOutput] = field(default_factory=list)
    dialogue_records: list[RoundtableDialogueTurn] = field(default_factory=list)
    round_history: list[dict[str, Any]] = field(default_factory=list)
    raw_messages: list[dict[str, Any]] = field(default_factory=list)
    final_decisions: list[dict[str, Any]] = field(default_factory=list)
    excluded_by_roundtable: list[dict[str, Any]] = field(default_factory=list)
    llm_provider: str = ""
    model: str = ""
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    stance_disagreements: list[dict[str, Any]] = field(default_factory=list)
    status: RoundtableStatus = RoundtableStatus.COMPLETED
    error_code: str = ""
    termination_reason: str = ""

    # ADR-0018 PR-2b: 3 个新字段, 显式说明终止原因
    termination_kind: str = ""  # "moderator_final" / "max_turns" / "fallback" / "error"
    termination_detail: str = ""  # 详细描述, 给前端/审计/调试用
    termination_source: str = (
        ""  # 触发终止的具体节点/消息 source (e.g. "Moderator" / "timeout")
    )

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "mode": self.mode,
            "agent_outputs": [
                item.model_dump(mode="json") for item in self.agent_outputs
            ],
            "dialogue_records": [
                item.model_dump(mode="json") for item in self.dialogue_records
            ],
            "round_history": self.round_history,
            "summary": self.summary,
            "raw_messages": self.raw_messages,
            "final_decisions": self.final_decisions,
            "excluded_by_roundtable": self.excluded_by_roundtable,
            "llm_provider": self.llm_provider,
            "model": self.model,
            "error": self.error,
            "warnings": self.warnings,
            "stance_disagreements": self.stance_disagreements,
            "status": self.status.value,
            "error_code": self.error_code,
            "termination_reason": self.termination_reason,
            # ADR-0018 PR-2b: 显式终止原因 (要求 §2.5 "输出为什么终止")
            "termination_kind": self.termination_kind,
            "termination_detail": self.termination_detail,
            "termination_source": self.termination_source,
        }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _model_for_source(source: str, team_agents: list[Any]) -> str:
    """Look up the model string the agent is bound to.

    AutoGen's ``AssistantAgent`` stores its client at ``_model_client``; we
    read the model attribute (best effort) and fall back to ``""``. Older
    versions exposed ``model_client`` directly, so we probe both.
    """
    for agent in team_agents or []:
        if getattr(agent, "name", "") != source:
            continue
        client = getattr(agent, "_model_client", None) or getattr(
            agent, "model_client", None
        )
        model = getattr(client, "model", None)
        if model:
            return str(model)
    return ""


def _agent_system_message(agent: Any) -> str:
    """Extract the system prompt from an AutoGen AssistantAgent (best effort)."""
    for attr in ("system_message", "_system_message"):
        value = getattr(agent, attr, None)
        if isinstance(value, str) and value:
            return value
    messages = getattr(agent, "_system_messages", None) or []
    for msg in messages:
        content = getattr(msg, "content", None)
        if isinstance(content, str) and content:
            return content
    return ""


def _stringify(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(getattr(item, "text", item)) for item in content)
    return str(content or "")


def _usage_to_dict(usage: Any) -> dict[str, int]:
    """Normalize an AutoGen ``RequestUsage`` (or compatible) to a JSON dict.

    Returns an empty dict when ``usage`` is ``None`` or the object doesn't
    expose the standard ``prompt_tokens`` / ``completion_tokens`` /
    ``total_tokens`` fields.  ``total_tokens`` is computed when missing
    so the front-end can always display a single number.
    """
    if usage is None:
        return {}
    out: dict[str, int] = {}
    for attr in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = getattr(usage, attr, None)
        if value is not None:
            try:
                out[attr] = int(value)
            except (TypeError, ValueError):
                continue
    if "total_tokens" not in out and (
        "prompt_tokens" in out or "completion_tokens" in out
    ):
        out["total_tokens"] = out.get("prompt_tokens", 0) + out.get(
            "completion_tokens", 0
        )
    return out


def _speaker_label(source: str) -> str:
    return AGENT_SPEAKERS.get(source, source)


# ADR-0018 PR-2b: 结构化终止边界常量 — Moderator 最终裁定 JSON 的关键字段
_MODERATOR_FINAL_FIELDS = ("final_decision", "pressure")


class BaseAutoGenRoundtable(ABC):
    """Reusable AutoGen 4-agent + Moderator roundtable base."""

    def __init__(
        self,
        *,
        model: str | None = None,
        provider: str | None = None,
        timeout_seconds: float | None = None,
        max_turns: int | None = None,
    ) -> None:
        from ..config import config

        cfg = config.get_all()
        self.provider = provider or cfg.get("llm_provider", "deepseek")
        self.model = model or cfg.get("deep_think_llm", "deepseek-chat")
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else cfg.get("autogen_timeout", 120.0)
        )
        self.max_turns = max_turns or cfg.get("autogen_max_turns", 20)
        # 发言模式: 第一轮 5 人轮流独立发言 (轮流发言), 之后自由讨论至多
        # ``max_discussion_messages`` 条 (默认 3), 由 MaxMessageTermination 精确封顶.
        self.max_discussion_messages = int(cfg.get("autogen_discussion_messages", 3))

    # ------------------------------------------------------------------
    # Subclass contract
    # ------------------------------------------------------------------
    @abstractmethod
    def _build_agents(self, model_client: Any, **kwargs: Any) -> list[Any]:
        """Return the [Market, Event, Analysis, Risk, Moderator] roster."""

    @abstractmethod
    def _build_task_prompt(self, **kwargs: Any) -> str:
        """The initial user-style task sent to the GraphFlow team."""

    @abstractmethod
    def _build_moderator_contract(self) -> str:
        """Plain-text contract describing the JSON Moderator must emit."""

    # ------------------------------------------------------------------
    # ADR-0018 PR-2a: skill-driven system_message
    # ------------------------------------------------------------------
    def _compose_system_message(
        self,
        skill: RoundtableSkill,
        *,
        system_context: str = "",
        extra_contract: str = "",
        extra_after: tuple[str, ...] = (),
        include_tool_workflow: bool = True,
        extra_head: str = "",
        compact: bool = False,
    ) -> str:
        """把 RoundtableSkill 字段拼成 AssistantAgent 的 system_message.

        拼接顺序:
          1. 角色定位 + role_contract
          2. 6 段契约 (input / output / boundary / failure / reject)
          3. thinking_template (角色专属思考模板, D 选项核心)
          4. report_template + respond_template (双轮)
          5. moderator_question_style (回应 Moderator 提问)
          6. extra_contract (子类特有的业务规则, 如 Risk 否决条件)
          7. system_context (运行时 context: 板块列表 / ETF 池等)
          8. extra_after (子类后置 section, 如 Moderator JSON 契约)

        子类 _build_agents 应该:
          skill = get_skill("market")
          msg = self._compose_system_message(
              skill,
              system_context=sector_context,
              extra_contract=participant_contract,
          )
          agent = AssistantAgent(name="Market_Agent", system_message=msg, ...)
        """
        is_moderator = skill.key == "moderator"
        if is_moderator:
            # Moderator 专用 3 模板 (integrate/question/finalize), 不是
            # participant 的 report/respond 双轮模板. PR-2a 遗留缺口: 统一
            # 拼 report/respond 导致 moderator 的 finalize_template 不进
            # system_message, 双轮拓扑的最终裁定 JSON 契约缺失.
            round_sections = [
                "## Moderator 整合 4 份报告",
                skill.integrate_template,
                "",
                "## Moderator 针对性提问 (第一轮后)",
                skill.question_template,
                "",
                "## Moderator 最终裁定 (第二轮后, 必须输出 JSON 契约)",
                skill.finalize_template,
            ]
            if skill.output_schema:
                round_sections += ["", "## 输出 schema", skill.output_schema]
        else:
            round_sections = [
                "## 思考模板 (角色专属, 必走)",
                skill.thinking_template,
                "",
                "## 第一轮: 按思考模板输出报告",
                skill.report_template,
                "",
                "## 第二轮: 回应 Moderator 提问",
                skill.respond_template,
                "",
                "## Moderator 提问时怎么回应",
                skill.moderator_question_style,
            ]
        parts: list[str] = []
        if extra_head:
            # 2026-08-08: 工具点名指令放 system_message 最前 (角色契约前),
            # 防止被长 prompt 淹没 (完整圆桌 qwen 不触发 function call)。
            parts += [extra_head, ""]
        parts += [
            f"你是 {skill.display_name}。",
            "",
            "## 角色契约",
            skill.role_contract,
            "",
            "## 工作范式 (ADR-0022: 工具核实)",
            (
                skill.tool_workflow
                if include_tool_workflow
                else "(无工具约束; 基于注入 context 输出)"
            ),
            "",
            "## 你要看",
            skill.input_contract,
            "",
            "## 你要输出",
            skill.output_contract,
            "",
            "## 硬边界（违反必拒答）",
            *[f"- {r}" for r in skill.boundary_rules],
            "",
            "## 失败兜底",
            *[f"- {m}" for m in skill.failure_modes],
            "",
            "## 禁止说",
            "/ ".join(skill.reject_phrases),
            *(
                []
                if compact
                else ["", "## 示例", *[f"- {s}" for s in skill.few_shot_examples]]
            ),
            "",
            *round_sections,
        ]
        if extra_contract:
            parts.extend(["", "## 子类附加契约", extra_contract])
        if system_context:
            parts.extend(["", "## 当前 context (运行时)", system_context])
        for section in extra_after:
            parts.extend(["", section])
        return "\n".join(parts)

    # ------------------------------------------------------------------
    # ADR-0018 PR-2b: GraphFlow 双轮拓扑 (Plan-then-Execute)
    # ------------------------------------------------------------------
    def _build_team(self, agents: list[Any], task: str) -> Any:
        """GraphFlow (默认双轮) — 工具模式亦走 GraphFlow (patch 已让工具消息
        不推进图, 见 ``_patch_graphflow_tool_propagation``).

        2026-08-08 (ADR-0022): GraphFlow + 工具调用原乱序 (autogen 用
        messages[-1].source 推进图, 工具消息也推进) → patch 只对 TextMessage
        推进; 工具模式 (ATA_ROUNDTABLE_TOOLS=1) 不再走 RoundRobin (实测
        RoundRobin 长上下文下角色漂移明显)。
        """
        _patch_graphflow_tool_propagation()
        return self._build_graph_flow(agents, task=task)

    async def _isolated_team_stream(self, agents: list[Any], task: str) -> Any:
        """隔离上下文双轮编排 (2026-08-08, ADR-0022).

        用户方向: 主 agent (Moderator) 提问模式, 每 agent **不共享聊天记录** —
        只看自己的视图 + Moderator 的问题。实验证据: 共享上下文 qwen 0 次
        function call + 角色漂移; 独立上下文 6s 双 agent 稳定真调工具。

        产出与 ``team.run_stream`` 兼容的事件 (TextMessage / ToolCall*),
        供 run_stream 现有事件循环原样处理 (speak / tool_call 转发不变)。

        双轮: Round 1 四角色独立报告 → Moderator 整合逐人提问 → Round 2
        各自回应 (自己的报告 + 提问) → Moderator 终裁 JSON。
        """
        from autogen_agentchat.messages import TextMessage

        specialists = list(agents[: self.TEAM_SIZE - 1])
        moderator = agents[self.TEAM_SIZE - 1]
        reports: dict[str, str] = {}
        responses: dict[str, str] = {}
        questions_text = ""

        def _runner() -> tuple[Any, dict[str, str]]:
            """闭包: 流式 yield 事件 + 收集该 agent 最终 TextMessage 作报告."""
            holder: dict[str, str] = {"content": ""}

            async def _run(agent: Any, content: str) -> Any:
                async for ev in agent.on_messages_stream(
                    [TextMessage(content=content, source="user")], None
                ):
                    if isinstance(ev, TextMessage):
                        holder["content"] = str(ev.content or "")
                    yield ev

            return _run, holder

        # Round 1: 四角色独立报告
        for agent in specialists:
            run, holder = _runner()
            async for ev in run(agent, task):
                yield ev
            reports[agent.name] = holder["content"]

        # Moderator 整合 + 逐人提问
        mod_task = (
            "你是 Auditor/Moderator。整合以下 4 份第一轮报告, 对每个 agent "
            "给出 1 个针对性提问 (引用具体数字)。不要输出终裁 JSON。\n\n"
            + "\n\n".join(f"## {k}\n{v}" for k, v in reports.items() if v)
        )
        run, holder = _runner()
        async for ev in run(moderator, mod_task):
            if isinstance(ev, TextMessage):
                questions_text = holder["content"]
            yield ev

        # Round 2: 各自回应提问 (自己的报告 + Moderator 提问)
        for agent in specialists:
            r2_task = (
                f"你的第一轮报告:\n{reports.get(agent.name, '')}\n\n"
                f"Moderator 提问 (找针对你的部分):\n{questions_text}\n\n"
                "请回应针对你的提问 (修正/补充/澄清), 只输出你的回应。"
            )
            run, holder = _runner()
            async for ev in run(agent, r2_task):
                yield ev
            responses[agent.name] = holder["content"]

        # Moderator 终裁 JSON
        final_task = (
            "你收到 4 份第一轮报告 + 4 份第二轮回应。现在做最终裁定, "
            "**必须输出合法 JSON** (不要 Markdown 包装), 含 final_decision "
            "(RECOMMEND/WATCH/REJECT) + pressure (upgrade/neutral/downgrade) "
            "+ etf_recommendations 数组。\n\n"
            + "\n\n".join(
                f"## {k} 第一轮\n{reports.get(k, '')}\n## {k} 第二轮\n{responses.get(k, '')}"
                for k in reports
            )
        )
        run, _holder = _runner()
        async for ev in run(moderator, final_task):
            yield ev

    def _build_graph_flow(self, agents: list[Any], *, task: str) -> Any:
        """Build the Plan-then-Execute GraphFlow team (ADR-0018 §2.3).

        拓扑 (双轮 + Moderator 介入):
        ```
        START → Market.report → Event.report → Analysis.report → Risk.report
                                                                    ↓
                                                      Moderator.questions
                                                  ┌───────────────┴───────────────┐
                                     (不含 final JSON)                     (含 final JSON)
                                                  ↓                               ↓
                                            Market.respond ...        System_End (leaf → 终止)
                                            → Moderator.finalize
        ```

        GraphFlow 约束 (autogen-agentchat 0.7.5 DiGraphBuilder):
        - 节点按 agent.name 去重 → 同一个 agent 对象在两轮里复用 = 环形边
          (Moderator → Market 回流), 不是两个节点
        - 环必须有条件边: Moderator 的出边必须带 condition (否则 graph_validate 报错)
        - 节点出边不能混用条件/无条件边 → Moderator 两条出边都要有 condition
        - 必须有 leaf node → 追加 System_End 哨兵 (收到 final JSON 后自然终止)

        终止三层 (ADR-0018 §2.4):
        1. 结构化 JSON: Moderator 输出含 final_decision + pressure → 条件边走向
           System_End → GraphFlow 自然终止
        2. max_turns: 消息数超上限 → MaxMessageTermination 兜底
        3. (备用) 文本标记 FINAL_DECISION: 兼容旧路径 (由调用方检测)

        roster 约定: 前 4 个是 4 专才 (Market/Event/Analysis/Risk), 最后 1 个是
        Moderator (子类 _build_agents 的返回顺序, 与现有 RoundRobin 路径一致).
        """
        from autogen_agentchat.conditions import MaxMessageTermination
        from autogen_agentchat.teams import DiGraphBuilder, GraphFlow

        if len(agents) < TEAM_SIZE:
            raise ValueError(
                f"GraphFlow 需要至少 {TEAM_SIZE} 个 agent, 实际 {len(agents)}"
            )

        # roster 前 5 个: 4 专才 + Moderator; 其余 (若有) 保留在 participants 里
        # 但图拓扑只连前 5 个 (与现有 RoundRobin 行为对齐).
        specialists = list(agents[: TEAM_SIZE - 1])
        moderator = agents[TEAM_SIZE - 1]

        # ---- System_End 哨兵: leaf node, 收到 final JSON 后自然终止 ----
        from autogen_agentchat.agents import AssistantAgent

        end_agent = AssistantAgent(
            name="System_End",
            model_client=moderator._model_client,
            system_message=(
                "你是圆桌 END 哨兵。收到 Moderator 的最终裁定 JSON 后, "
                "只回复一个字: END。不要讨论、不要补充。"
            ),
        )
        all_agents = specialists + [moderator, end_agent]

        def _is_moderator_final(msg: Any) -> bool:
            """边条件: 消息是否已是 Moderator 最终裁定 (含 final_decision+pressure).

            2026-08-08 修复: 必须确认消息来自 Moderator 本身 — 工具化后
            角色工具结果 (FunctionExecutionResultMessage) 也可能携带含
            'final_decision' 的 JSON 片段, 不加 source 检查会误触发 →
            System_End 提前终止 (实测圆桌只 1 条 moderator evidence)。
            """
            src = str(getattr(msg, "source", "") or "")
            if src and "moderator" not in src.lower() and "auditor" not in src.lower():
                return False
            content = getattr(msg, "content", "") or ""
            if not isinstance(content, str):
                return False
            return all(k in content for k in _MODERATOR_FINAL_FIELDS)

        builder = DiGraphBuilder()
        for agent in all_agents:
            builder.add_node(agent)

        # 第一轮线性链: Market → Event → Analysis → Risk → Moderator
        for src, dst in zip(specialists, specialists[1:]):
            builder.add_edge(src, dst)
        builder.add_edge(specialists[-1], moderator)

        # Moderator 条件出边 (必须全条件, 满足 graph_validate):
        #   - 含 final JSON → System_End (leaf, 终止)
        #   - 不含 → 回 Market (第二轮)
        builder.add_edge(
            moderator, end_agent, condition=lambda m: _is_moderator_final(m)
        )
        builder.add_edge(
            moderator, specialists[0], condition=lambda m: not _is_moderator_final(m)
        )
        builder.set_entry_point(specialists[0])

        graph = builder.build()
        # 双轮 5 发言 + Moderator 提问 + 回流 4 + 裁定 + END ≈ 12 条;
        # 上限 20 条 = 2 轮 + 余量, 避免异常情况无限回流.
        return GraphFlow(
            all_agents,
            graph,
            termination_condition=MaxMessageTermination(
                max_messages=max(20, 4 * len(all_agents))
            ),
        )

    def _build_participant_contract(self) -> str:
        """Common participant rules — overridable but rarely needed.

        v6.2 (issue 0002 S4): 限长 + summary/full 分离 + 协调改进
        - 圆桌席位只显示短总结 (≤ 50 字), 完整发言进"对话记录"
        - 每个 agent 必须严格遵守 ≤ 200 字上限, 关键信息前置
        - 输出格式固定为「结论: 1 句 + 理由: 2-3 短句 + 风险/条件: 1 短句」
        - 末尾追加 JSON {agent, stance, summary, reasons} 四个字段
        """
        return (
            "【发言模式 (两阶段)】\n"
            "  第 1 轮: 按固定顺序轮流独立发言, 只围绕给定标的/候选讨论; 明确给出 "
            "support / caution / block; 必须写出证据、反对意见和需要人工审批的条件; "
            "不要虚构外部行情。\n"
            "  后续轮为自由讨论: 只针对前序发言的实质分歧进行反驳或补充; 无新观点就简短附"
            "和, 不重复他人已说内容。\n"
            "  **禁止复述**: 你的发言只包含你角色的独立分析, 不得把其他 agent 的报告"
            " (如 '## Market Agent 第一轮报告') 原样贴进自己的输出 — 团队上下文里已有"
            "他人发言, 复述 = 冗余 + 污染 UI。引用他人观点用一句话概括, 不要整段照搬。\n"
            "  **禁止假装调用工具**: 只有真正发起 function call (工具执行并返回) 才算"
            "调用工具; 未实际调用时, 不要编造'我调用了 X 工具返回 Y' — 一律写"
            "「基于注入 context 数据」, 数据不足就明说。虚构工具调用 = 幻觉, 违者拒答。\n"
            "\n"
            "【限长 + 总结/全文分离 (硬约束)】\n"
            "  全文 text 字段 ≤ 200 中文字符, 关键信息前置, 结论先行, 不寒暄。\n"
            "  summary 字段 ≤ 50 中文字符, 是发言的「圆桌席位卡片」显示内容 — "
            "必须能让人扫一眼就知道你的立场和最关键的 1 个理由。\n"
            '  例如 summary: "推荐: 半导体板块资金净流入 + 政策面支持, 流动性 OK"; '
            "  完整理由在 text 字段展开。\n"
            "\n"
            "【输出格式 (严格按此)】\n"
            "  1) 一段不超过 200 字的发言 (text 全文), 顺序: 结论 → 1-2 条关键理由 → 风险/条件。\n"
            "  2) 末尾追加 JSON 块 (必须含 summary 字段):\n"
            "```json\n"
            "{\n"
            '  "agent": "<YourName>",\n'
            '  "stance": "<support|caution|block|neutral>",\n'
            '  "summary": "≤50 字短总结, 给圆桌席位卡片用",\n'
            '  "reasons": ["<r1>", "<r2>"]\n'
            "}\n"
            "```\n"
            "\n"
            "【协调 (system)】\n"
            "  - 不要复述其他 agent 已说过的证据; 只补充新视角或反驳。\n"
            "  - stance 必须从 support / caution / block / neutral 中选; 数据不足用 neutral。\n"
            "  - 不要重复「开始发言」「以下是分析」之类客套, 第一句就是结论。\n"
        )

    @abstractmethod
    def _parse_output(self, raw_messages: list[dict[str, Any]], **kwargs: Any) -> Any:
        """Convert raw AutoGen messages into the subclass-specific result."""

    # ------------------------------------------------------------------
    # Sync / async entrypoints
    # ------------------------------------------------------------------
    def run(self, **kwargs: Any) -> Any:
        """Public sync entrypoint — wraps the async stream in ``asyncio.run``."""
        # Guard against re-entering an active loop (e.g. tests running under pytest-asyncio).
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            raise RuntimeError(
                "AutoGen roundtable cannot run inside an active event loop"
            )
        return asyncio.run(self._run_autogen_roundtable(**kwargs))

    async def _run_autogen_roundtable(self, **kwargs: Any) -> Any:
        """Async core: build team, stream events, parse result.

        Red line 1 (ADR-0019, 2026-08-06): any failure inside AutoGen is
        **raised** as :class:`RoundtableRunError` — build error / stream
        error / timeout / 未收敛 / 解析失败一律直接报错, 不再返回
        fallback result (用户决策: 不静默降级, 用户必须看到明确错误).
        Callers (console SSE) catch it and yield an error event.

        Phase 2 audit trail: the run is wrapped in
        :func:`asyncio.timeout`; every failure path carries a structured
        ``error_code`` on the raised exception.

        ADR-0018 PR-2b (Plan-then-Execute): GraphFlow 是**唯一**决策路径
        (双轮 + Moderator 介入). 用户决策 (2026-08-06): 删掉 RoundRobin
        单轮圆桌, 不再降级 — GraphFlow 构建失败 / 超时 / 未收敛 / 解析失败
        一律抛 :class:`RoundtableRunError` (ADR-0019).
        """
        from autogen_agentchat.conditions import MaxMessageTermination  # noqa: F401

        # Tone AutoGen's log noise down before importing anything else.
        for noisy in ("autogen_core", "autogen_core.events", "autogen_agentchat"):
            logging.getLogger(noisy).setLevel(logging.WARNING)

        model_client = self._build_model_client()
        agents = self._build_agents(model_client, **kwargs)
        task = self._build_task_prompt(**kwargs)

        agent_started_at: dict[str, float] = {}
        try:
            team = self._build_team(agents, task=task)
        except Exception as exc:
            logger.error("GraphFlow build failed: %s", exc)
            raise RoundtableRunError(
                reason=f"graphflow_build_error: {type(exc).__name__}: {exc}",
                error_code="graphflow_build_error",
            ) from exc

        graph_msgs, graph_error = await self._collect_team_messages(
            team, task, agents, agent_started_at
        )
        if graph_error is not None:
            raise RoundtableRunError(
                reason=graph_error,
                error_code=graph_error.split(":", 1)[0].strip(),
                raw_messages=graph_msgs,
            )

        # GraphFlow 跑完但 Moderator 没出 final JSON → 未收敛, 直接报错
        # (不再降级 RoundRobin, 用户决策; ADR-0019 不再返回 fallback result).
        if not _is_moderator_final_json(
            [m for m in graph_msgs if m.get("type") == "TextMessage"]
        ):
            logger.warning("GraphFlow 未收敛: Moderator 没有输出 final JSON")
            raise RoundtableRunError(
                reason="moderator_final_json_missing",
                error_code="moderator_final_json_missing",
                raw_messages=graph_msgs,
            )

        # Red line 2 (ADR-0019): Moderator JSON parse failure raises
        # RoundtableRunError instead of returning a fallback result.
        return self._parse_output_or_raise(
            graph_msgs, reason_prefix="graphflow", **kwargs
        )

    async def _collect_team_messages(
        self,
        team: Any,
        task: str,
        agents: list[Any],
        agent_started_at: dict[str, float],
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Stream one team run and serialize events into raw_messages.

        Returns ``(raw_messages, error_or_None)``.  Timeout and stream
        failures are folded into the error string so callers can decide
        whether to fall back.
        """
        raw_messages: list[dict[str, Any]] = []
        try:
            async with asyncio.timeout(self.timeout_seconds):
                async for event in team.run_stream(task=task):
                    raw_messages.append(
                        self._serialize_event(
                            event,
                            agent_started_at=agent_started_at,
                            team_agents=agents,
                        )
                    )
        except asyncio.TimeoutError:
            logger.error("AutoGen roundtable timeout after %ss", self.timeout_seconds)
            return raw_messages, f"timeout_{int(self.timeout_seconds)}s"
        except Exception as exc:  # pragma: no cover - exercised via tests
            logger.error("AutoGen roundtable stream failed: %s", exc)
            return raw_messages, f"autogen_stream_error: {type(exc).__name__}: {exc}"
        return raw_messages, None

    def _parse_output_or_raise(self, raw_messages, *, reason_prefix: str, **kwargs):
        """Parse output; on failure raise :class:`RoundtableRunError` (red line 2).

        ADR-0019: 解析失败不再返回 fallback result, 直接抛异常 — 调用方
        (console SSE) 捕获后 yield error 事件.
        """
        try:
            result = self._parse_output(raw_messages, **kwargs)
            # ADR-0018 PR-2b: 结构化终止标记 — GraphFlow 收敛 = moderator_final.
            if hasattr(result, "termination_kind") and not result.termination_kind:
                result.termination_kind = (
                    "moderator_final"
                    if reason_prefix == "graphflow"
                    else f"{reason_prefix}_ok"
                )
            return result
        except Exception as exc:
            logger.error("Moderator parse failed: %s", exc)
            raise RoundtableRunError(
                reason=f"moderator_parse_error: {type(exc).__name__}: {exc}",
                error_code="moderator_parse_error",
                raw_messages=raw_messages,
            ) from exc

    async def run_stream(self, **kwargs: Any):
        """Streaming variant of :meth:`run` that yields events as they happen.

        Yields ``(kind, payload)`` tuples. ``kind`` is one of:

        * ``"speaking"`` — payload ``{"agent": source}``: this agent just
          started producing tokens. Use to render a "正在发言" pulse on the
          UI so the user knows which seat is currently generating.
        * ``"done_speaking"`` — payload ``{"agent": source}``: the agent's
          generation finished. The next ``"speak"`` event carries the full
          message text.
        * ``"speak"`` — payload ``{"agent": source, "text": ..., "call_id":
          ...}``: complete message for the agent. Web console forwards this
          as ``agent_speak`` SSE.
        * ``"status"`` — payload ``{"status": "completed"|"timeout"|"failed",
          ...}``: run-level status, emitted at the end.
        * ``"result"`` — payload: the parsed :class:`BaseRoundtableResult`
          (or subclass-specific result). Emitted last.

        ADR-0019: on failure (build / timeout / stream / parse) a ``"status"``
        marker is yielded first, then :class:`RoundtableRunError` is **raised**
        — no fallback ``"result"`` is emitted. The console ``_drive()`` catches
        it and forwards an SSE error event.

        Internally temporarily flips each agent's ``model_client_stream`` to
        ``True`` so the LLM client emits token-stream chunks. The flag is
        restored on exit so the blocking :meth:`run` keeps its original
        behaviour. If a model client does not support streaming, the
        ``"speaking"`` markers are silently skipped and ``"speak"`` markers
        still fire on the resulting ``TextMessage``.
        """
        # Tone AutoGen's log noise down before importing anything else.
        for noisy in ("autogen_core", "autogen_core.events", "autogen_agentchat"):
            logging.getLogger(noisy).setLevel(logging.WARNING)

        model_client = self._build_model_client()
        agents = self._build_agents(model_client, **kwargs)

        # Temporarily enable token streaming on every agent that supports it
        # so the UI can show "正在发言" while the LLM is generating.
        prev_stream_states: list[tuple[Any, bool]] = []
        for agent in agents:
            if hasattr(agent, "_model_client_stream"):
                prev_stream_states.append((agent, agent._model_client_stream))
                agent._model_client_stream = True

        task = self._build_task_prompt(**kwargs)
        # ADR-0018 PR-2b: GraphFlow 是唯一决策路径 (用户决策删 RoundRobin).
        # ADR-0019: 构建失败 → yield failed 状态后抛 RoundtableRunError (不再
        # 返回 fallback result; console _drive() 的 except BaseException 兜底
        # 转 SSE error 事件).
        try:
            import os as _os

            _tools_on = str(_os.environ.get("ATA_ROUNDTABLE_TOOLS", "0")).strip() in (
                "1",
                "true",
                "yes",
                "on",
            )
            if _tools_on:
                # 隔离上下文双轮 (2026-08-08): 每 agent 独立, 不看别人聊天记录
                stream = self._isolated_team_stream(agents, task)
            else:
                team = self._build_team(agents, task=task)
                stream = team.run_stream(task=task)
        except Exception as exc:
            logger.error("GraphFlow build failed: %s", exc)
            for agent, prev in prev_stream_states:
                agent._model_client_stream = prev
            yield ("status", {"status": "failed", "error": str(exc)})
            # ADR-0019: 失败直接报错 (run_stream 抛 RoundtableRunError,
            # console 的 _drive() except BaseException 转 SSE error 事件).
            raise RoundtableRunError(
                reason=f"graphflow_build_error: {type(exc).__name__}: {exc}",
                error_code="graphflow_build_error",
            ) from exc

        agent_started_at: dict[str, float] = {}
        raw_messages: list[dict[str, Any]] = []
        last_speaking_source: str | None = None
        _STREAMING_CHUNK = "ModelClientStreamingChunkEvent"

        # ADR-0018 PR-2b: System_End 是 GraphFlow 的内部终止哨兵, 不向 UI
        # 转发它的发言 (它不是业务圆桌成员).
        _END_SENTINEL = "System_End"

        def _flush_speaker() -> Any:
            nonlocal last_speaking_source
            if last_speaking_source:
                payload = {"agent": last_speaking_source}
                last_speaking_source = None
                return ("done_speaking", payload)
            return None

        # 只转发圆桌 roster 内的业务 agent; HumanMessage(任务 prompt)/System/
        # Tool 等非业务成员不转发 (2026-08-08 修复: task 被当作第一条
        # agent_evidence 泄漏给 UI, role 落 analysis)。
        team_names = {str(a.name).lower() for a in agents}

        def _should_forward_agent(source: str) -> bool:
            return (
                bool(source)
                and source != _END_SENTINEL
                and (
                    str(source).lower() in team_names
                    or source in BUSINESS_SPEAKER_SOURCES
                )
            )

        try:
            async with asyncio.timeout(self.timeout_seconds):
                async for event in stream:
                    source = str(getattr(event, "source", "") or "")
                    event_type = type(event).__name__
                    serialized = self._serialize_event(
                        event,
                        agent_started_at=agent_started_at,
                        team_agents=agents,
                    )
                    raw_messages.append(serialized)

                    if event_type == _STREAMING_CHUNK and source:
                        # First chunk from a new source = "started speaking"
                        if source != last_speaking_source:
                            flushed = _flush_speaker()
                            if flushed is not None:
                                yield flushed
                            last_speaking_source = source
                            if _should_forward_agent(source):
                                yield ("speaking", {"agent": source})
                        # Drop chunk content; we only need the start signal
                        continue

                    if event_type == "TextMessage" and source:
                        if source == last_speaking_source:
                            flushed = _flush_speaker()
                            if flushed is not None:
                                yield flushed
                        content = (serialized.get("content") or "").strip()
                        if (
                            content
                            and content != "TERMINATE"
                            and _should_forward_agent(source)
                        ):
                            yield (
                                "speak",
                                {
                                    "agent": source,
                                    "text": content,
                                    "call_id": serialized.get("call_id", ""),
                                    "model": serialized.get("model", ""),
                                    "token_usage": serialized.get("token_usage", {}),
                                    "ts": serialized.get("ts", ""),
                                },
                            )
                        continue

                    # ToolCall 事件 — 工具(function call)日志 (2026-08-08):
                    # 转发给 UI, 但**不暴露具体内容** (工具名 + 发起/成功/失败,
                    # 不含参数/返回值 — 防敏感数据入对话 + 保持简洁)。
                    # Request (LLM 发起 function call) + Execution (结果) 都转发,
                    # 否则执行失败/被吞时 function call 会漏报。
                    if event_type in ("ToolCallRequestEvent", "ToolCallExecutionEvent"):
                        if source and _should_forward_agent(source):
                            payload: dict[str, Any] = {
                                "agent": source,
                                "ts": serialized.get("ts", ""),
                            }
                            if event_type == "ToolCallRequestEvent":
                                calls = []
                                for r in getattr(event, "content", None) or []:
                                    name = str(getattr(r, "name", "") or "")
                                    if name:
                                        calls.append({"tool": name, "status": "call"})
                                if calls:
                                    payload["calls"] = calls
                                    yield ("tool_call", payload)
                            else:
                                calls = []
                                for r in getattr(event, "content", None) or []:
                                    name = str(getattr(r, "name", "") or "")
                                    if not name:
                                        continue
                                    calls.append(
                                        {
                                            "tool": name,
                                            "status": (
                                                "ok"
                                                if not bool(
                                                    getattr(r, "is_error", None)
                                                )
                                                else "error"
                                            ),
                                        }
                                    )
                                if calls:
                                    payload["calls"] = calls
                                    yield ("tool_call", payload)
                        continue

                    # Other event types (ToolCallRequest*, ModelClientStreaming*, etc.)
                    # — intentionally not forwarded: too noisy and not user-facing.
        except asyncio.TimeoutError:
            logger.error("AutoGen roundtable timeout after %ss", self.timeout_seconds)
            flushed = _flush_speaker()
            if flushed is not None:
                yield flushed
            yield ("status", {"status": "timeout"})
            raise RoundtableRunError(
                reason=f"timeout_{int(self.timeout_seconds)}s",
                error_code="timeout",
                raw_messages=raw_messages,
            )
        except (
            Exception
        ) as exc:  # pragma: no cover - exercised via tests via monkeypatch
            logger.error("AutoGen roundtable stream failed: %s", exc)
            flushed = _flush_speaker()
            if flushed is not None:
                yield flushed
            yield ("status", {"status": "failed", "error": str(exc)})
            raise RoundtableRunError(
                reason=f"autogen_stream_error: {type(exc).__name__}: {exc}",
                error_code="autogen_stream_error",
                raw_messages=raw_messages,
            ) from exc
        finally:
            # Restore agents' original model_client_stream setting so the
            # blocking :meth:`run` keeps its previous behaviour.
            for agent, prev in prev_stream_states:
                agent._model_client_stream = prev

        flushed = _flush_speaker()
        if flushed is not None:
            yield flushed

        try:
            result = self._parse_output(raw_messages, **kwargs)
            yield ("status", {"status": "completed"})
        except Exception as exc:
            logger.error("Moderator parse failed: %s", exc)
            yield ("status", {"status": "failed", "error": str(exc)})
            raise RoundtableRunError(
                reason=f"moderator_parse_error: {type(exc).__name__}: {exc}",
                error_code="moderator_parse_error",
                raw_messages=raw_messages,
            ) from exc
        yield ("result", result)

    def _build_fallback_result(
        self,
        *,
        reason: str,
        status: RoundtableStatus = RoundtableStatus.FAILED,
        error_code: str = "",
        raw_messages: list[dict[str, Any]] | None = None,
        termination_reason: str = "",
        **kwargs: Any,
    ) -> Any:
        """Return a WATCH-style fallback result. Subclasses may override.

        ADR-0019 (2026-08-06): 主路径 (_run_autogen_roundtable) **不再调用**
        本方法 — 失败一律抛 :class:`RoundtableRunError`. 保留仅供子类
        确定性降级路径 / 覆写使用 (RoundtableStatus.DETERMINISTIC_FALLBACK
        枚举同样保留).

        Phase 2: the fallback result is tagged with a
        :class:`RoundtableStatus` and a short machine-readable
        ``error_code`` so callers can branch on the run outcome without
        parsing the free-text ``reason`` / ``error`` fields.
        """
        # Default the error code from the leading segment of ``reason``
        # so historical callers that pass only ``reason`` keep a usable
        # ``error_code`` for the audit trail.
        inferred_code = error_code or (
            reason.split(":", 1)[0].strip() if reason else ""
        )
        result = BaseRoundtableResult(
            summary=f"AutoGen roundtable {status.value}: {reason}",
            raw_messages=list(raw_messages or []),
            error=reason,
            error_code=inferred_code,
            warnings=[reason],
            llm_provider=self.provider,
            model=self.model,
            status=status,
            termination_reason=termination_reason,
        )
        return result

    # ------------------------------------------------------------------
    # Model client + event serialisation
    # ------------------------------------------------------------------
    def _build_model_client(self) -> Any:
        from autogen_ext.models.openai import OpenAIChatCompletionClient

        settings = resolve_openai_compatible_settings(self.provider)
        model_info = openai_compatible_model_info()
        api_key, _env = require_llm_api_key(self.provider)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "api_key": api_key,
            "model_info": model_info,
        }
        if settings.base_url:
            kwargs["base_url"] = settings.base_url
        return OpenAIChatCompletionClient(**kwargs)

    def _serialize_event(
        self,
        event: Any,
        *,
        agent_started_at: dict[str, float],
        team_agents: list[Any],
    ) -> dict[str, Any]:
        """Convert an AutoGen event into the wire envelope.

        Red line 5: every event MUST carry ``ts`` / ``model`` / ``latency_ms``.

        Phase 2: also read the real ``id`` / ``models_usage`` /
        ``metadata.input_turn_ids`` fields from AutoGen's
        :class:`TextMessage` so the front-end can correlate turns and
        display token accounting.  All reads are best-effort
        (``getattr`` with empty defaults) so older AutoGen versions and
        custom event types still serialise cleanly.
        """
        now = time.time()
        source = getattr(event, "source", "") or ""
        ts = _now_iso()
        model = _model_for_source(source, team_agents)
        prev = agent_started_at.get(source, now)
        latency_ms = max(0, int((now - prev) * 1000))
        agent_started_at[source] = now
        content = _stringify(getattr(event, "content", ""))
        call_id = getattr(event, "id", "") or ""
        token_usage = _usage_to_dict(getattr(event, "models_usage", None))
        metadata = getattr(event, "metadata", None) or {}
        if not isinstance(metadata, dict):
            metadata = {}
        input_turn_ids = metadata.get("input_turn_ids") or []
        if not isinstance(input_turn_ids, list):
            input_turn_ids = list(input_turn_ids)
        return {
            "type": type(event).__name__,
            "source": source,
            "ts": ts,
            "model": model,
            "latency_ms": latency_ms,
            "content": content,
            "call_id": call_id,
            "token_usage": token_usage,
            "input_turn_ids": input_turn_ids,
        }

    # ------------------------------------------------------------------
    # Round numbering + agent output extraction
    # ------------------------------------------------------------------
    def _number_rounds(
        self,
        raw_messages: list[dict[str, Any]],
        *,
        team_size: int = TEAM_SIZE,
    ) -> list[RoundtableDialogueTurn]:
        """Segment messages into rounds: ``team_size`` consecutive distinct
        agents = 1 round.

        Red line 4: the round counter is incremented whenever a speaker
        already seen in the current segment re-appears. This guarantees that
        the audit-trail ``round`` field matches the real AutoGen conversation
        rather than always reporting 1.
        """
        records: list[RoundtableDialogueTurn] = []
        if not raw_messages:
            return records
        current_round = 1
        recent: list[str] = []
        for msg in raw_messages:
            content = (
                _stringify(msg.get("content", "")).replace("TERMINATE", "").strip()
            )
            if not content:
                continue
            source = str(msg.get("source") or "")
            speaker = _speaker_label(source)
            if speaker in recent and len(recent) >= team_size:
                current_round += 1
                recent = []
            recent.append(speaker)
            records.append(
                RoundtableDialogueTurn(
                    round=current_round,
                    sector="batch",
                    speaker=speaker,  # type: ignore[arg-type]
                    message=content[:500],
                    references=[],
                )
            )
        return records

    def _round_history(
        self,
        dialogue_records: list[RoundtableDialogueTurn],
    ) -> list[dict[str, Any]]:
        grouped: dict[int, list[RoundtableDialogueTurn]] = {}
        for turn in dialogue_records:
            grouped.setdefault(turn.round, []).append(turn)
        return [
            {
                "round": round_number,
                "sector": turns[0].sector if turns else "batch",
                "turn_count": len(turns),
                "turns": [turn.model_dump(mode="json") for turn in turns],
            }
            for round_number, turns in sorted(grouped.items())
        ]

    def _agent_outputs_from_messages(
        self,
        raw_messages: list[dict[str, Any]],
    ) -> list[RoundtableAgentOutput]:
        """Best-effort agent output extraction (last message per speaker)."""
        outputs: list[RoundtableAgentOutput] = []
        seen: set[str] = set()
        for msg in raw_messages:
            source = str(msg.get("source") or "")
            speaker = _speaker_label(source)
            if speaker == "Moderator" or speaker in seen:
                continue
            content = (
                _stringify(msg.get("content", "")).replace("TERMINATE", "").strip()
            )
            if not content:
                continue
            outputs.append(
                RoundtableAgentOutput(
                    agent=speaker,  # type: ignore[arg-type]
                    sector="batch",
                    stance=self._stance_from_json_block(content) or "caution",
                    summary=content[:300],
                    evidence=[],
                    objections=[],
                )
            )
            seen.add(speaker)
        return outputs

    # ------------------------------------------------------------------
    # JSON block parsing & stance double-check
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_agent_json_block(content: str) -> dict[str, Any] | None:
        """Pull a trailing ``{...}`` JSON block out of a free-form message.

        Used for the per-agent stance JSON trailer (double-insurance against
        string-matching). We don't require Markdown fences; we look for the
        last balanced JSON object that decodes cleanly.
        """
        if not content:
            return None
        # Prefer a fenced ```json block if present.
        fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", content, flags=re.S)
        candidates: list[str] = list(reversed(fenced))
        decoder = json.JSONDecoder()
        # Also try the last "{" substring.
        for start in (m.start() for m in re.finditer(r"\{", content)):
            try:
                obj, _end = decoder.raw_decode(content[start:])
                if isinstance(obj, dict):
                    candidates.append(content[start : start + _end])
            except json.JSONDecodeError:
                continue
        for snippet in candidates:
            try:
                obj = json.loads(snippet)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and obj.get("agent") and obj.get("stance"):
                return obj
        return None

    def _stance_from_json_block(self, content: str) -> str | None:
        block = self._parse_agent_json_block(content)
        if not block:
            return None
        stance = str(block.get("stance") or "").lower()
        if stance in {"support", "caution", "block"}:
            return stance
        return None

    def _extract_stance_with_llm(
        self,
        raw_messages: list[dict[str, Any]],
    ) -> dict[str, str]:
        """Cheap LLM-based stance re-extraction (double-check).

        Red line 3: never string-match alone. We invoke the configured
        ``LLMClient`` (or a mock) with a short JSON-only prompt and ask it
        to pick a stance for every speaker. Any disagreement with the JSON
        block primary stance is logged as a warning, and the **primary
        stance (JSON block) wins**. Tests can monkeypatch this method.
        """
        from ..llm.client import LLMClient

        # Build a compact transcript: one line per agent message.
        transcript_lines: list[str] = []
        for msg in raw_messages:
            source = _speaker_label(str(msg.get("source") or ""))
            content = (
                _stringify(msg.get("content", "")).replace("TERMINATE", "").strip()
            )
            if not content or source == "Moderator":
                continue
            transcript_lines.append(f"[{source}] {content[:240]}")
        transcript = "\n".join(transcript_lines) or "(empty)"

        prompt = (
            "对以下每个 agent 发言给出 stance (support|caution|block)。"
            '仅输出 JSON: {"Market": "...", "Event": "...", '
            '"Analysis": "...", "Risk": "..."}。\n'
            f"发言:\n{transcript}"
        )
        try:
            client = LLMClient()
            raw = client.chat(prompt)
        except Exception as exc:  # pragma: no cover - tests use a mock
            logger.debug("LLM stance extractor failed (%s); returning empty", exc)
            return {}

        match = re.search(r"\{[^{}]*\"Market\"[^{}]*\}", raw or "", flags=re.S)
        if not match:
            return {}
        try:
            obj = json.loads(match.group())
        except json.JSONDecodeError:
            return {}
        if not isinstance(obj, dict):
            return {}
        result: dict[str, str] = {}
        for agent in ("Market", "Event", "Analysis", "Risk"):
            stance = str(obj.get(agent) or "").lower()
            if stance in {"support", "caution", "block"}:
                result[agent] = stance
        return result

    def detect_stance_disagreements(
        self,
        raw_messages: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Compare JSON-block primary stances vs. LLM secondary stances.

        Returns a list of ``{agent, primary, secondary}`` disagreements.
        Per red-line 3 the primary (JSON block) wins, but the disagreement
        is appended to ``warnings`` so the audit trail records it.
        """
        primary_by_agent: dict[str, str] = {}
        for msg in raw_messages:
            source = _speaker_label(str(msg.get("source") or ""))
            if source == "Moderator":
                continue
            content = _stringify(msg.get("content", ""))
            stance = self._stance_from_json_block(content)
            if stance:
                primary_by_agent[source] = stance
        if not primary_by_agent:
            return []
        secondary = self._extract_stance_with_llm(raw_messages)
        disagreements: list[dict[str, Any]] = []
        for agent, primary in primary_by_agent.items():
            sec = secondary.get(agent)
            if sec and sec != primary:
                disagreements.append(
                    {
                        "agent": agent,
                        "primary": primary,
                        "secondary": sec,
                        "winner": primary,
                    }
                )
        return disagreements
