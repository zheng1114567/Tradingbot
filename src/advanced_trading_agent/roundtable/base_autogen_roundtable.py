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
* AutoGen failure & Moderator JSON failure both **fall back to WATCH +
  warning**, never raise. (Red lines 1 & 2)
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
        """The initial user-style task sent to ``RoundRobinGroupChat``."""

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
        parts: list[str] = [
            f"你是 {skill.display_name}。",
            "",
            "## 角色契约",
            skill.role_contract,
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
            "",
            "## 示例",
            *[f"- {s}" for s in skill.few_shot_examples],
            "",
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
        if extra_contract:
            parts.extend(["", "## 子类附加契约", extra_contract])
        if system_context:
            parts.extend(["", "## 当前 context (运行时)", system_context])
        for section in extra_after:
            parts.extend(["", section])
        return "\n".join(parts)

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
            "\n"
            "【限长 + 总结/全文分离 (硬约束)】\n"
            "  全文 text 字段 ≤ 200 中文字符, 关键信息前置, 结论先行, 不寒暄。\n"
            "  summary 字段 ≤ 50 中文字符, 是发言的「圆桌席位卡片」显示内容 — "
            "必须能让人扫一眼就知道你的立场和最关键的 1 个理由。\n"
            "  例如 summary: \"推荐: 半导体板块资金净流入 + 政策面支持, 流动性 OK\"; "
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

        Red line 1: any failure inside AutoGen results in a WATCH-style
        fallback result with a warning; we never raise to the caller.

        Phase 2 audit trail: the run is wrapped in
        :func:`asyncio.timeout` and every fallback path now carries
        :class:`RoundtableStatus` + ``error_code`` so the front-end can
        render the run as completed / degraded / failed without scanning
        the free-text ``error`` field.
        """
        from autogen_agentchat.conditions import MaxMessageTermination
        from autogen_agentchat.teams import RoundRobinGroupChat

        # Tone AutoGen's log noise down before importing anything else.
        for noisy in ("autogen_core", "autogen_core.events", "autogen_agentchat"):
            logging.getLogger(noisy).setLevel(logging.WARNING)

        model_client = self._build_model_client()
        agents = self._build_agents(model_client, **kwargs)
        # 发言模式: 第一轮轮流独立发言 (TEAM_SIZE 条) + 自由讨论。讨论预算
        # 至少补满一整轮 (max(..., TEAM_SIZE)) 让收口席位 (Auditor/Moderator,
        # 位于 roster 末尾) 在讨论之后拿到最后汇总发言; +1 是初始 task 消息.
        discussion_budget = max(self.max_discussion_messages, TEAM_SIZE)
        max_total_messages = 1 + TEAM_SIZE + discussion_budget
        team = RoundRobinGroupChat(
            agents,
            max_turns=self.max_turns,
            termination_condition=MaxMessageTermination(
                max_messages=max_total_messages
            ),
        )
        task = self._build_task_prompt(**kwargs)

        agent_started_at: dict[str, float] = {}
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
            return self._build_fallback_result(
                reason=f"timeout_{int(self.timeout_seconds)}s",
                status=RoundtableStatus.FAILED,
                error_code="timeout",
                raw_messages=raw_messages,
                **kwargs,
            )
        except (
            Exception
        ) as exc:  # pragma: no cover - exercised via tests via monkeypatch
            logger.error("AutoGen roundtable stream failed: %s", exc)
            return self._build_fallback_result(
                reason=f"autogen_stream_error: {type(exc).__name__}: {exc}",
                status=RoundtableStatus.FAILED,
                error_code="autogen_stream_error",
                raw_messages=raw_messages,
                **kwargs,
            )

        # Red line 2: Moderator JSON parse failure also returns a fallback
        # result, not a raised exception.
        try:
            return self._parse_output(raw_messages, **kwargs)
        except Exception as exc:
            logger.error("Moderator parse failed: %s", exc)
            return self._build_fallback_result(
                reason=f"moderator_parse_error: {type(exc).__name__}: {exc}",
                status=RoundtableStatus.FAILED,
                error_code="moderator_parse_error",
                raw_messages=raw_messages,
                **kwargs,
            )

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

        Internally temporarily flips each agent's ``model_client_stream`` to
        ``True`` so the LLM client emits token-stream chunks. The flag is
        restored on exit so the blocking :meth:`run` keeps its original
        behaviour. If a model client does not support streaming, the
        ``"speaking"`` markers are silently skipped and ``"speak"`` markers
        still fire on the resulting ``TextMessage``.
        """
        from autogen_agentchat.teams import RoundRobinGroupChat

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

        team = RoundRobinGroupChat(agents, max_turns=self.max_turns)
        task = self._build_task_prompt(**kwargs)

        agent_started_at: dict[str, float] = {}
        raw_messages: list[dict[str, Any]] = []
        last_speaking_source: str | None = None
        _STREAMING_CHUNK = "ModelClientStreamingChunkEvent"

        def _flush_speaker() -> Any:
            nonlocal last_speaking_source
            if last_speaking_source:
                payload = {"agent": last_speaking_source}
                last_speaking_source = None
                return ("done_speaking", payload)
            return None

        try:
            async with asyncio.timeout(self.timeout_seconds):
                async for event in team.run_stream(task=task):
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
                            yield ("speaking", {"agent": source})
                        # Drop chunk content; we only need the start signal
                        continue

                    if event_type == "TextMessage" and source:
                        if source == last_speaking_source:
                            flushed = _flush_speaker()
                            if flushed is not None:
                                yield flushed
                        content = (serialized.get("content") or "").strip()
                        if content and content != "TERMINATE":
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

                    # Other event types (ToolCall*, etc.) — intentionally
                    # not forwarded: too noisy and not user-facing.
        except asyncio.TimeoutError:
            logger.error("AutoGen roundtable timeout after %ss", self.timeout_seconds)
            flushed = _flush_speaker()
            if flushed is not None:
                yield flushed
            yield ("status", {"status": "timeout"})
            result = self._build_fallback_result(
                reason=f"timeout_{int(self.timeout_seconds)}s",
                status=RoundtableStatus.FAILED,
                error_code="timeout",
                raw_messages=raw_messages,
                **kwargs,
            )
            yield ("result", result)
            return
        except (
            Exception
        ) as exc:  # pragma: no cover - exercised via tests via monkeypatch
            logger.error("AutoGen roundtable stream failed: %s", exc)
            flushed = _flush_speaker()
            if flushed is not None:
                yield flushed
            yield ("status", {"status": "failed", "error": str(exc)})
            result = self._build_fallback_result(
                reason=f"autogen_stream_error: {type(exc).__name__}: {exc}",
                status=RoundtableStatus.FAILED,
                error_code="autogen_stream_error",
                raw_messages=raw_messages,
                **kwargs,
            )
            yield ("result", result)
            return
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
            result = self._build_fallback_result(
                reason=f"moderator_parse_error: {type(exc).__name__}: {exc}",
                status=RoundtableStatus.FAILED,
                error_code="moderator_parse_error",
                raw_messages=raw_messages,
                **kwargs,
            )
            yield ("status", {"status": "failed", "error": str(exc)})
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

        Phase 2: the fallback result is now tagged with a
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
