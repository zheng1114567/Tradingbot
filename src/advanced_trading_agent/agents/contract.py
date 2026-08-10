"""Shared helpers for agent node outputs."""

from __future__ import annotations

import json
import logging
from typing import Any

from langchain.agents import create_agent
from langchain_core.messages import HumanMessage

logger = logging.getLogger(__name__)


def _parse_json_content(content: Any, response_format: type) -> Any | None:
    """Extract a Pydantic instance from an LLM JSON payload (best effort).

    与 ``LLMClient._parse_structured`` 同策略: 剥离推理模型 (MiniMax M2.7 /
    DeepSeek-reasoner) 的 ``<think>...</think>`` 块和 markdown 代码围栏后再
    ``json.loads`` + ``model_validate``。解析失败返回 None (由调用方重试)。
    """
    text = str(content or "").strip()
    if not text:
        return None
    if text.startswith("<think>"):
        end = text.find("</think>")
        if end != -1:
            text = text[end + len("</think>") :].strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return None
    try:
        return response_format.model_validate(parsed)
    except Exception:
        return None


def build_react_agent(
    *,
    llm: Any,
    tools: Any,
    system_prompt: str,
    response_format: type,
) -> Any | None:
    """Build a LangGraph prebuilt ReAct agent.

    ``create_agent(response_format=...)`` 在 LangChain 1.x 下对 schema 走
    ToolStrategy (结构化输出工具 + tool_choice), MiniMax 等推理模型实测可用
    (2026-08-08 验证: structured_response 正常返回); 偶发 None 由
    ``run_react_agent`` 的显式重试 + JSON 兜底解析处理。
    """
    if not hasattr(llm, "as_langchain_chat_model"):
        return None
    try:
        return create_agent(
            model=llm.as_langchain_chat_model(),
            tools=tools,
            system_prompt=system_prompt,
            response_format=response_format,
        )
    except Exception as exc:
        logger.warning("Unable to create react agent, falling back: %s", exc)
        return None


def run_react_agent(
    agent: Any | None,
    user_content: str,
    max_retries: int = 2,
    response_format: type | None = None,
) -> tuple[Any | None, list[dict[str, Any]]]:
    """Run a prebuilt agent and extract tool traces, or fall back cleanly.

    重试语义 (2026-08-08): MiniMax 等 provider 走 ``json_object`` + prompt 内嵌
    schema 的兼容路径, 偶发返回 200 但 ``structured_response`` 为 None (LLM 没
    按 schema 输出纯文本)。这不是异常, 不会触发 ``retry_with_backoff``, 因此
    在这里对 None 做显式重试 (LLM 偶发, 重试大概率成功)。工具调用轨迹跨次
    累积, 保留审计完整性。

    *response_format* (2026-08-08 批次 1 配套): non-native-json-schema
    provider 的 agent 不带 LangChain structured output, 在此从最后 AI 消息
    content 提取 JSON 兜底解析。
    """
    if agent is None:
        return None, []
    trace: list[dict[str, Any]] = []
    for attempt in range(max_retries + 1):
        try:
            result = agent.invoke({"messages": [HumanMessage(content=user_content)]})
        except Exception as exc:
            logger.warning(
                "Prebuilt agent failed (attempt %d/%d), falling back: %s",
                attempt + 1,
                max_retries + 1,
                exc,
            )
            return None, trace
        trace.extend(extract_react_tool_calls(result.get("messages", [])))
        # 2026-08-10 (e2e 观测): LLM 语义理解/推理发言也进 trace — 用户要看
        # agent 的思考过程, 判断是否"说数据缺"、决策依据。
        trace.extend(extract_react_llm_reasoning(result.get("messages", [])))
        structured = result.get("structured_response")
        if structured is not None:
            return structured, trace
        if response_format is not None:
            last_content = None
            for msg in reversed(result.get("messages", [])):
                if getattr(msg, "type", None) == "ai" and msg.content:
                    last_content = msg.content
                    break
            parsed = _parse_json_content(last_content, response_format)
            if parsed is not None:
                return parsed, trace
        if attempt < max_retries:
            logger.warning(
                "Structured response missing (attempt %d/%d), retrying...",
                attempt + 1,
                max_retries + 1,
            )
    return None, trace


def extract_react_tool_calls(messages: list[Any]) -> list[dict[str, Any]]:
    """Extract tool call trace from a LangGraph create_react_agent result messages."""
    trace: list[dict[str, Any]] = []
    for msg in messages:
        for call in getattr(msg, "tool_calls", None) or []:
            trace.append(
                {
                    "tool": call.get("name", ""),
                    "args": call.get("args", {}),
                    "id": call.get("id", ""),
                }
            )
        if getattr(msg, "type", None) == "tool":
            trace.append(
                {
                    "tool": getattr(msg, "name", ""),
                    "observation": str(getattr(msg, "content", ""))[:1000],
                    "id": getattr(msg, "tool_call_id", ""),
                }
            )
    return trace


def extract_react_llm_reasoning(messages: list[Any]) -> list[dict[str, Any]]:
    """Extract LLM 语义理解/推理发言 from ReAct agent messages (2026-08-10 e2e 观测).

    AI 消息 (非工具调用、有正文) → ``{"llm_reasoning": content}``。工具调用轮
    的 AI 消息 (tool_calls 非空) 也记录正文 (LLM 决定调什么工具前的思考)。
    """
    out: list[dict[str, Any]] = []
    for msg in messages:
        if getattr(msg, "type", None) != "ai":
            continue
        content = str(getattr(msg, "content", "") or "").strip()
        calls = getattr(msg, "tool_calls", None) or []
        if not content and not calls:
            continue
        entry: dict[str, Any] = {"llm_reasoning": content[:800]}
        if calls:
            entry["decided_tools"] = [c.get("name", "") for c in calls]
        out.append(entry)
    return out


def build_agent_update(
    state: dict[str, Any],
    *,
    sender: str,
    report_key: str,
    report: str,
    report_obj_key: str,
    report_obj: Any,
    evidence: list[str] | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    self_check: dict[str, Any] | None = None,
    data_status: str | None = None,
    data_dimensions_degraded: list[str] | None = None,
) -> dict[str, Any]:
    """Return an incremental LangGraph state update for an agent node.

    When *data_status* is provided it is stored under ``{report_key}_data_status``
    so pre-roundtable evidence collection (ADR-0011 §规则 18) can trigger a
    NEUTRAL override when a Round 1 agent reports insufficient data.
    """
    update: dict[str, Any] = {
        "sender": sender,
        report_key: report,
        report_obj_key: report_obj,
        "agent_evidence": {sender: evidence or []},
        "agent_tool_calls": {sender: tool_calls or []},
        "agent_self_checks": {sender: self_check or {}},
    }
    if data_status is not None:
        update[f"{report_key}_data_status"] = data_status
    if data_dimensions_degraded:
        update[f"{report_key}_data_dimensions_degraded"] = list(
            data_dimensions_degraded
        )
    return update


def build_node_audit_update(
    *,
    sender: str,
    evidence: list[str] | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    self_check: dict[str, Any] | None = None,
    **updates: Any,
) -> dict[str, Any]:
    """Attach a standard audit envelope to any LangGraph node update."""
    return {
        "sender": sender,
        **updates,
        "agent_evidence": {sender: evidence or []},
        "agent_tool_calls": {sender: tool_calls or []},
        "agent_self_checks": {sender: self_check or {}},
    }


def basic_self_check(
    *,
    evidence: list[str],
    passed_rules: list[str] | None = None,
    warnings: list[str] | None = None,
    confidence: str | float | None = None,
) -> dict[str, Any]:
    """Create a compact, auditable self-check instead of exposing raw CoT."""
    warnings = warnings or []
    return {
        "evidence_count": len([item for item in evidence if item]),
        "passed_rules": passed_rules or [],
        "warnings": warnings,
        "confidence": confidence,
        "needs_review": bool(warnings),
    }
