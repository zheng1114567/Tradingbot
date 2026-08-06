"""AutoGen-backed roundtable for the batch sector ETF watchlist."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..config import config
from ..data_agent.etf_watchlist import (
    RoundtableAgentOutput,
    RoundtableDialogueTurn,
    SectorCandidatePayload,
)
from ..llm.client import (
    openai_compatible_model_info,
    resolve_openai_compatible_settings,
)
from .base_autogen_roundtable import BaseAutoGenRoundtable, RoundtableRunError
from .skills import get_skill

logger = logging.getLogger(__name__)

_AGENT_SPEAKERS = {
    "Market_Agent": "Market",
    "Event_Agent": "Event",
    "Analysis_Agent": "Analysis",
    "Risk_Agent": "Risk",
    "System_Moderator": "Moderator",
}


def _try_parse_json_block(text: str) -> dict[str, Any] | None:
    """Best-effort: extract the first top-level JSON object from *text*.

    Handles both raw JSON and ``\`\`\`json ... \`\`\`` fenced blocks, the
    two shapes the AutoGen moderator emits depending on the model.
    Returns ``None`` when the text contains no parseable JSON.
    """
    if not text:
        return None
    # Strip ```json ... ``` fences if present.
    cleaned = text
    if "```" in cleaned:
        for match in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL):
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                continue
    # Try the largest {...} block in the text.
    candidates: list[str] = []
    depth = 0
    start = -1
    for idx, ch in enumerate(cleaned):
        if ch == "{":
            if depth == 0:
                start = idx
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start != -1:
                    candidates.append(cleaned[start : idx + 1])
                    start = -1
    for candidate in sorted(candidates, key=len, reverse=True):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return None


@dataclass
class ETFWatchlistAutoGenResult:
    """Structured AutoGen output for the batch ETF watchlist report."""

    provider: str = "autogen"
    mode: str = "autogen_batch_roundtable"
    summary: str = ""
    agent_outputs: list[RoundtableAgentOutput] = field(default_factory=list)
    dialogue_records: list[RoundtableDialogueTurn] = field(default_factory=list)
    round_history: list[dict[str, Any]] = field(default_factory=list)
    raw_messages: list[dict[str, Any]] = field(default_factory=list)
    final_decisions: list[dict[str, Any]] = field(default_factory=list)
    excluded_by_roundtable: list[dict[str, Any]] = field(default_factory=list)
    llm_provider: str = ""
    model: str = ""

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "mode": self.mode,
            "backtest_used": False,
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
            "note": "AutoGen batch roundtable; no backtest is used for ETF watchlist decisions.",
        }


class ETFWatchlistAutoGenRoundtable(BaseAutoGenRoundtable):
    """Run a bounded AutoGen roundtable for all ETF sector candidates."""

    def __init__(
        self,
        *,
        model: str | None = None,
        provider: str | None = None,
        timeout_seconds: float | None = None,
        max_turns: int | None = None,
    ) -> None:
        super().__init__(
            provider=provider,
            model=model,
            timeout_seconds=timeout_seconds,
            max_turns=max_turns,
        )
        cfg = config.get_all()
        self.provider = provider or cfg.get("llm_provider", "deepseek")
        self.model = model or cfg.get("deep_think_llm", "deepseek-chat")
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else cfg.get("autogen_timeout", 120.0)
        )
        self.max_turns = max_turns or cfg.get("autogen_max_turns", 20)

    def run(
        self,
        *,
        trade_date: str,
        candidates: list[SectorCandidatePayload],
        max_final_decisions: int = 3,
    ) -> ETFWatchlistAutoGenResult:
        """Run AutoGen roundtable synchronously (wraps async)."""
        if not candidates:
            return ETFWatchlistAutoGenResult(summary="没有可进入圆桌的 ETF 板块候选。")

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            raise RuntimeError(
                "ETF AutoGen roundtable cannot run inside an active event loop"
            )

        return asyncio.run(
            self._run_autogen_roundtable(
                trade_date=trade_date,
                candidates=candidates,
                max_final_decisions=max_final_decisions,
            )
        )

    async def _run_autogen_roundtable(
        self,
        *,
        trade_date: str,
        candidates: list[SectorCandidatePayload],
        max_final_decisions: int = 3,
    ) -> ETFWatchlistAutoGenResult:
        """Async core: create agents, run GraphFlow, parse output.

        ADR-0018 PR-2b: GraphFlow 是唯一决策路径 (用户决策删 RoundRobin).
        """
        if not candidates:
            return ETFWatchlistAutoGenResult(summary="没有可进入圆桌的 ETF 板块候选。")

        logging.getLogger("autogen_core").setLevel(logging.WARNING)
        logging.getLogger("autogen_core.events").setLevel(logging.WARNING)
        logging.getLogger("autogen_agentchat").setLevel(logging.WARNING)

        model_client = self._build_model_client()
        agents = self._build_agents(
            model_client,
            trade_date,
            candidates,
            max_final_decisions=max_final_decisions,
        )
        task = self._build_task_prompt(
            trade_date=trade_date,
            candidates=candidates,
            max_final_decisions=max_final_decisions,
        )
        try:
            team = self._build_graph_flow(agents, task=task)
        except Exception as exc:
            logger.error("GraphFlow build failed: %s", exc)
            # ADR-0019: 失败直接报错 (runner.run_watchlist_roundtable 已有
            # except Exception → RuntimeError 兜底).
            raise RoundtableRunError(
                reason=f"graphflow_build_error: {type(exc).__name__}: {exc}",
                error_code="graphflow_build_error",
            ) from exc

        raw_messages: list[dict[str, Any]] = []
        try:
            async for event in team.run_stream(task=task):
                raw_messages.append(self._serialize_event(event))
        except Exception as exc:
            logger.error("AutoGen GraphFlow stream failed: %s", exc)
            raise RoundtableRunError(
                reason=f"autogen_stream_error: {type(exc).__name__}: {exc}",
                error_code="autogen_stream_error",
                raw_messages=raw_messages,
            ) from exc

        return self._parse_output(raw_messages, candidates, max_final_decisions)

    def _build_model_client(self) -> Any:
        """Create an OpenAI-compatible model client for AutoGen."""
        from autogen_ext.models.openai import OpenAIChatCompletionClient

        settings = resolve_openai_compatible_settings(self.provider)
        model_info = openai_compatible_model_info(settings["base_url"])
        return OpenAIChatCompletionClient(
            model=self.model,
            base_url=settings["base_url"],
            api_key=settings.get("api_key")
            or os.environ.get(settings.get("api_key_env", "")),
            model_info=model_info,
        )

    def _build_agents(
        self,
        model_client: Any,
        trade_date: str,
        candidates: list[SectorCandidatePayload],
        *,
        max_final_decisions: int = 3,
    ) -> list[Any]:
        """Build the four specialist agents plus moderator."""
        from autogen_agentchat.agents import AssistantAgent

        candidate_summary = "\n\n".join(
            f"## 候选 {i + 1}: {c.sector}\n"
            f"  热度排名: {c.hot_rank}\n"
            f"  板块涨跌幅: {c.sector_change_pct:+.2f}%\n"
            f"  资金流向: {c.capital_flow_summary or 'N/A'}\n"
            f"  主要ETF: {', '.join(f'{e.code} {e.name}' for e in c.etf_candidates[:2])}\n"
            for i, c in enumerate(candidates)
        )

        system_context = (
            f"当前交易日: {trade_date}\n"
            f"最大最终决策数: {max_final_decisions}\n\n"
            f"## 候选板块一览\n{candidate_summary}"
        )

        market_agent = AssistantAgent(
            name="Market_Agent",
            model_client=model_client,
            system_message=self._compose_system_message(
                get_skill("market"),
                system_context=system_context,
            ),
        )

        event_agent = AssistantAgent(
            name="Event_Agent",
            model_client=model_client,
            system_message=self._compose_system_message(
                get_skill("event"),
                system_context=system_context,
            ),
        )

        analysis_agent = AssistantAgent(
            name="Analysis_Agent",
            model_client=model_client,
            system_message=self._compose_system_message(
                get_skill("analysis"),
                system_context=system_context,
            ),
        )

        risk_agent = AssistantAgent(
            name="Risk_Agent",
            model_client=model_client,
            system_message=self._compose_system_message(
                get_skill("risk"),
                system_context=system_context,
                extra_contract=(
                    "你有否决权: 如果某板块的 ETF 不可交易或风险过高, "
                    "应排除该板块. 重点关注 ETF 流动性、溢折价、停牌风险、板块集中度."
                ),
            ),
        )

        moderator = AssistantAgent(
            name="System_Moderator",
            model_client=model_client,
            system_message=self._compose_system_message(
                get_skill("moderator"),
                system_context=system_context,
                extra_after=(self._build_moderator_contract(),),
            ),
        )

        return [market_agent, event_agent, analysis_agent, risk_agent, moderator]

    def _build_task_prompt(self, **kwargs: Any) -> str:
        """Compose the initial user-style task for the GraphFlow team.

        Required kwargs (passed by ``run``):
            trade_date:        trading day under analysis
            candidates:        list[SectorCandidatePayload]
            max_final_decisions: int
        """
        trade_date = kwargs.get("trade_date", "")
        candidates = kwargs.get("candidates", []) or []
        max_final = int(kwargs.get("max_final_decisions", 3) or 3)
        return self._build_direct_json_task(
            trade_date=trade_date,
            candidates=candidates,
            max_final_decisions=max_final,
        )

    def _build_moderator_contract(self) -> str:
        """Plain-text contract for the System_Moderator's final response.

        Kept short so the moderator's first reply parses reliably even
        with weaker models. The contract is JSON-only; the parent class
        handles the per-participant stance format.

        ADR-0018 PR-2b/PR-4: 每个板块一个 JSON 行, 最后**追加一行终裁 JSON**
        (final_decision + pressure), 供 _is_moderator_final_json 结构化终止
        (GraphFlow 收敛判定). 终裁行不含 sector/action, 不会被板块正则误解析.
        """
        return (
            "你是 ETF 板块圆桌的主持人。请按以下两段输出 (不要 markdown):\n"
            "\n"
            "第 1 段: 每个板块单独成行 JSON (不要解释, 每个板块一行):\n"
            '{"sector": "<板块名>", "action": "保留|剔除", '
            '"reason": "<一句话理由>", "top_etf": "<首选 ETF 代码或空>"}\n'
            "\n"
            "第 2 段: 最后**单独一行**终裁 JSON (机器读, 供终止判定, 不许省略):\n"
            '{"final_decision": "RECOMMEND|WATCH|REJECT", '
            '"pressure": "upgrade|neutral|downgrade", '
            '"summary": "≤60 字总裁定"}\n'
            "\n"
            "最后写 TERMINATE。"
        )

    def _parse_output(
        self,
        raw_messages: list[dict[str, Any]],
        candidates: list[SectorCandidatePayload],
        max_final_decisions: int,
    ) -> ETFWatchlistAutoGenResult:
        """Parse AutoGen raw messages into structured result."""
        summary = ""
        for msg in raw_messages:
            content = msg.get("content", "")
            if isinstance(content, str) and len(content) > len(summary):
                summary = content

        # Extract JSON decision blocks from moderator output
        final_decisions: list[dict[str, Any]] = []
        excluded_by_roundtable: list[dict[str, Any]] = []
        moderator_messages = [
            m
            for m in raw_messages
            if m.get("source") == "System_Moderator"
            and isinstance(m.get("content"), str)
        ]
        for msg in moderator_messages[-3:]:
            content: str = msg.get("content", "")
            for candidate in self._json_object_candidates(content):
                sector_name = candidate.get("sector", "").strip()
                action = candidate.get("action", "").strip().lower()
                # prompt 产出 top_etf, 兼容历史 primary_etf 字段;
                # 消费者 _apply_roundtable_final_decisions 读 primary_etf_code
                primary_code = str(
                    candidate.get("top_etf") or candidate.get("primary_etf") or ""
                ).strip()
                entry = {
                    "sector": sector_name,
                    "action": action,
                    "primary_etf_code": primary_code,
                    "primary_etf": primary_code,
                    "reason": candidate.get("reason", ""),
                }
                if action in ("exclude", "排除"):
                    excluded_by_roundtable.append(entry)
                else:
                    final_decisions.append(entry)

        agent_outputs = self._coerce_agent_outputs(raw_messages)
        dialogue = self._coerce_dialogue_records(raw_messages)

        structured = self._extract_structured_summary(summary)
        return ETFWatchlistAutoGenResult(
            provider="autogen",
            mode="autogen_batch_roundtable",
            summary=structured.get("summary", summary[:2000]) if summary else "",
            agent_outputs=agent_outputs,
            dialogue_records=dialogue,
            raw_messages=raw_messages,
            final_decisions=final_decisions[:max_final_decisions],
            excluded_by_roundtable=excluded_by_roundtable,
            llm_provider=self.provider,
            model=self.model,
        )

    def _serialize_event(
        self,
        event: Any,
        *,
        agent_started_at: dict[str, float] | None = None,
        team_agents: list[Any] | None = None,
    ) -> dict[str, Any]:
        """Serialize an AutoGen event into the wire envelope.

        Subclass override of :meth:`BaseAutoGenRoundtable._serialize_event`.
        We accept the same ``agent_started_at`` + ``team_agents`` kwargs so
        all subclasses share an identical event shape (``ts`` / ``model`` /
        ``latency_ms``).
        """
        import time as _time

        now = _time.time()
        if agent_started_at is None:
            agent_started_at = {}
        if team_agents is None:
            team_agents = []
        content = ""
        if hasattr(event, "content"):
            raw = event.content
            if isinstance(raw, list):
                content = " ".join(
                    str(getattr(item, "text", str(item))) for item in raw
                )
            elif isinstance(raw, str):
                content = raw
            else:
                content = str(raw)
        source = ""
        if hasattr(event, "source"):
            source = str(event.source or "")
        # Resolve model from the team roster when available.
        model = ""
        for agent in team_agents or []:
            name = getattr(agent, "name", "")
            if name and name == source:
                client = getattr(agent, "model_client", None) or getattr(
                    agent, "_model_client", None
                )
                model = str(getattr(client, "model", "") or "")
                break
        prev = agent_started_at.get(source, now)
        latency_ms = max(0, int((now - prev) * 1000))
        agent_started_at[source] = now
        ts = datetime.now(timezone.utc).isoformat()
        return {
            "type": type(event).__name__,
            "source": source,
            "ts": ts,
            "model": model,
            "latency_ms": latency_ms,
            "content": content,
        }

    @staticmethod
    def _to_result(
        messages: list[dict[str, Any]],
        *,
        candidates: list[Any] | None = None,
    ) -> "ETFWatchlistAutoGenResult":
        """Coerce a list of agent message dicts into an ``ETFWatchlistAutoGenResult``.

        The legacy AutoGen path embeds a structured JSON block in the
        System_Moderator's last message. We try to extract it first; if
        parsing fails (or there is no JSON block), we fall back to the
        per-message summary used by the older tests.
        """
        candidates = candidates or []
        primary_sector = getattr(candidates[0], "sector_name", "") if candidates else ""
        if not primary_sector and candidates and isinstance(candidates[0], dict):
            primary_sector = candidates[0].get("sector_name", "")

        agent_outputs: list[RoundtableAgentOutput] = []
        dialogue: list[RoundtableDialogueTurn] = []
        final_decisions: list[dict[str, Any]] = []
        excluded: list[dict[str, Any]] = []
        summary_lines: list[str] = []

        # 1) Try to parse a structured JSON block out of the moderator's
        #    last content. The legacy tests put the entire payload in a
        #    single moderator message; the live path also embeds one
        #    ``final_decisions`` block at the end.
        moderator_payload: dict[str, Any] | None = None
        for msg in messages:
            if str(msg.get("source", "")) != "System_Moderator":
                continue
            content = str(msg.get("content", "") or "")
            parsed = _try_parse_json_block(content)
            if parsed and any(
                k in parsed
                for k in ("agent_outputs", "dialogue_records", "final_decisions")
            ):
                moderator_payload = parsed
                break

        if moderator_payload is not None:
            for item in moderator_payload.get("agent_outputs", []) or []:
                if not isinstance(item, dict):
                    continue
                try:
                    agent_outputs.append(RoundtableAgentOutput.model_validate(item))
                except Exception:
                    # Fall back to a hand-coerced entry so we still surface
                    # the speaker even if the schema drifted.
                    speaker = str(item.get("agent", "Market"))
                    if speaker not in {"Market", "Event", "Analysis", "Risk"}:
                        speaker = "Market"
                    agent_outputs.append(
                        RoundtableAgentOutput(
                            agent=speaker,  # type: ignore[arg-type]
                            sector=str(item.get("sector", primary_sector or "unknown")),
                            stance=str(item.get("stance", "caution")),  # type: ignore[arg-type]
                            summary=str(item.get("summary", "")),
                            evidence=list(item.get("evidence", []) or []),
                            objections=list(item.get("objections", []) or []),
                        )
                    )
            for turn in moderator_payload.get("dialogue_records", []) or []:
                if not isinstance(turn, dict):
                    continue
                try:
                    dialogue.append(RoundtableDialogueTurn.model_validate(turn))
                except Exception:
                    speaker = str(turn.get("speaker", "Market"))
                    if speaker not in {
                        "Moderator",
                        "Market",
                        "Event",
                        "Analysis",
                        "Risk",
                    }:
                        speaker = "Market"
                    dialogue.append(
                        RoundtableDialogueTurn(
                            round=int(turn.get("round", 1) or 1),
                            sector=str(turn.get("sector", primary_sector or "unknown")),
                            speaker=speaker,  # type: ignore[arg-type]
                            message=str(turn.get("message", "")),
                            references=list(turn.get("references", []) or []),
                        )
                    )
            for decision in moderator_payload.get("final_decisions", []) or []:
                if isinstance(decision, dict):
                    final_decisions.append(decision)
            for ex in moderator_payload.get("excluded_by_roundtable", []) or []:
                if isinstance(ex, dict):
                    excluded.append(ex)

        # 2) Walk every message and ensure (a) dialogue has the full chat
        #    log and (b) non-Moderator lines surface as agent_outputs when
        #    the structured JSON block did not already cover them.
        #    Use just the speaker as the dedup key so the moderator's
        #    own turn isn't doubled even when the JSON block used a
        #    different sector label.
        seen_speakers: set[str] = {t.speaker for t in dialogue}
        for msg in messages:
            source = str(msg.get("source", "") or "")
            content = str(msg.get("content", "") or "")
            speaker_label = _AGENT_SPEAKERS.get(source, "Market")
            if source == "System_Moderator":
                speaker_label = "Moderator"
            sector_key = primary_sector or "unknown"
            if speaker_label not in seen_speakers and content:
                # Best-effort fallback dialogue entry so the chat log is
                # never empty even when the JSON block was absent.
                if speaker_label in {
                    "Moderator",
                    "Market",
                    "Event",
                    "Analysis",
                    "Risk",
                }:
                    dialogue.append(
                        RoundtableDialogueTurn(
                            round=1,
                            sector=sector_key,
                            speaker=speaker_label,  # type: ignore[arg-type]
                            message=content[:2000],
                            references=[],
                        )
                    )
                    seen_speakers.add(speaker_label)
            if source and source != "System_Moderator":
                # Only add an agent_output if the structured JSON didn't
                # already include one for this speaker.
                speaker = (
                    speaker_label
                    if speaker_label in {"Market", "Event", "Analysis", "Risk"}
                    else "Market"
                )
                if not any(a.agent == speaker for a in agent_outputs):
                    stance = (
                        "support"
                        if any(
                            tok in content for tok in ("支持", "保留", "看好", "入选")
                        )
                        else "caution"
                    )
                    agent_outputs.append(
                        RoundtableAgentOutput(
                            agent=speaker,  # type: ignore[arg-type]
                            sector=primary_sector or "unknown",
                            stance=stance,  # type: ignore[arg-type]
                            summary=content[:1000],
                            evidence=[],
                            objections=[],
                        )
                    )
            if source == "System_Moderator" and content:
                summary_lines.append(content.replace("TERMINATE", "").strip())

        # 3) Build round_history by grouping dialogue turns. The base
        #    class has the same logic but is abstract, so we inline the
        #    trivial version here.
        grouped: dict[int, list[RoundtableDialogueTurn]] = {}
        for turn in dialogue:
            grouped.setdefault(turn.round, []).append(turn)
        round_history = [
            {
                "round": round_number,
                "sector": turns[0].sector if turns else primary_sector or "batch",
                "turn_count": len(turns),
                "turns": [turn.model_dump(mode="json") for turn in turns],
            }
            for round_number, turns in sorted(grouped.items())
        ]

        return ETFWatchlistAutoGenResult(
            provider="autogen",
            mode="autogen_batch_roundtable",
            summary="\n".join(line for line in summary_lines if line)[:2000],
            agent_outputs=agent_outputs,
            dialogue_records=dialogue,
            round_history=round_history,
            raw_messages=list(messages),
            final_decisions=final_decisions,
            excluded_by_roundtable=excluded,
        )

    @staticmethod
    def _build_direct_json_task(
        trade_date: str,
        candidates: list[Any],
        *,
        max_final_decisions: int = 3,
    ) -> str:
        """Build the direct-JSON task prompt for the qwen-direct path.

        Returns a Chinese-language task string that the AutoGen agents
        parse into a structured JSON decision. Kept short and concrete so
        the model's first response is reliably parseable.
        """
        candidate_lines = []
        for idx, c in enumerate(candidates, start=1):
            name = getattr(c, "sector_name", "") or (
                c.get("sector_name", "") if isinstance(c, dict) else ""
            )
            score = (
                getattr(c, "pre_score", None)
                if not isinstance(c, dict)
                else c.get("pre_score")
            )
            candidate_lines.append(f"{idx}. {name} 评分 {score}")
        candidate_block = "\n".join(candidate_lines) or "（无候选）"
        return (
            f"交易日: {trade_date}\n\n"
            f"以下是该交易日的 ETF 板块候选池, 请从其中严格 JSON 选出最多 {max_final_decisions} 个板块:\n"
            f"{candidate_block}\n\n"
            "输出严格 JSON 数组, 每个元素一行, 格式:\n"
            '{"sector": "<板块名>", "action": "保留|剔除", '
            '"reason": "<一句话理由>", "top_etf": "<首选 ETF 代码或空>"}\n'
            "不要输出其它解释, 不要 markdown。"
        )

    @staticmethod
    def _json_object_candidates(content: str) -> list[dict[str, Any]]:
        """Extract JSON-like sector decision objects from text."""
        results = []
        for match in re.finditer(
            r'\{\s*"sector"\s*:\s*"[^"]*"\s*,\s*"action"\s*:\s*"[^"]*"\s*[^}]*\}',
            content,
        ):
            try:
                obj = json.loads(match.group())
                if isinstance(obj, dict) and obj.get("sector") and obj.get("action"):
                    results.append(obj)
            except json.JSONDecodeError:
                continue
        return results

    @staticmethod
    def _stringify_content(content: Any) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return " ".join(str(item) for item in content)
        return str(content)

    @staticmethod
    def _infer_stance(content: str) -> str:
        """Infer a canonical stance from free-text content.

        Returns one of the ``RoundtableAgentOutput.stance`` literals
        (``support`` / ``caution`` / ``block``); the Chinese keywords are
        the LLM's natural output and must be translated before the value
        hits the Pydantic model.
        """
        lowered = content.lower()
        pos_words = ["保留", "推荐", "看好", "positive", "保留/推荐", "建议保留"]
        neg_words = ["排除", "不推荐", "不看好", "negative", "排除/不推荐", "建议排除"]
        pos_score = sum(1 for w in pos_words if w in lowered)
        neg_score = sum(1 for w in neg_words if w in lowered)
        if pos_score > neg_score:
            return "support"
        if neg_score > pos_score:
            return "block"
        return "caution"

    @staticmethod
    def _extract_objections(content: str) -> list[str]:
        objections = []
        for marker in ("风险", "担忧", "不足", "问题", "注意"):
            if marker in content:
                for sentence in re.split(r"[。！？\n]", content):
                    if marker in sentence:
                        s = sentence.strip()
                        if s and len(s) > 4:
                            objections.append(s)
        return objections[:5]

    @staticmethod
    def _extract_structured_summary(summary: str) -> dict[str, Any]:
        """Extract structured fields from moderator summary text."""
        result: dict[str, Any] = {"summary": summary[:2000] if summary else ""}
        patterns = {
            "market_verdict": r"市场[：:](.+?)(?=\s|$)",
            "final_action": r"(最终)?决策[：:](.+?)(?=\s|$)",
        }
        for key, pattern in patterns.items():
            match = re.search(pattern, summary)
            if match:
                result[key] = match.group(1).strip()
        return result

    @staticmethod
    def _coerce_agent_outputs(
        raw_messages: list[dict[str, Any]],
    ) -> list[RoundtableAgentOutput]:
        """Coerce raw messages into structured agent outputs."""
        outputs: list[RoundtableAgentOutput] = []
        seen = set()
        for msg in raw_messages:
            source = msg.get("source", "")
            display = _AGENT_SPEAKERS.get(source, source)
            if display in seen:
                continue
            content = ETFWatchlistAutoGenRoundtable._stringify_content(
                msg.get("content", "")
            )
            if not content:
                continue
            stance = ETFWatchlistAutoGenRoundtable._infer_stance(content)
            outputs.append(
                RoundtableAgentOutput(
                    agent=display,
                    stance=stance,
                    summary=content[:300],
                    objections=ETFWatchlistAutoGenRoundtable._extract_objections(
                        content
                    ),
                    evidence_keys=[],
                )
            )
            seen.add(display)
        return outputs

    @staticmethod
    def _coerce_dialogue_records(
        raw_messages: list[dict[str, Any]],
    ) -> list[RoundtableDialogueTurn]:
        """Coerce raw messages into chronological dialogue turns."""
        records: list[RoundtableDialogueTurn] = []
        for idx, msg in enumerate(raw_messages, start=1):
            source = msg.get("source", "")
            content = ETFWatchlistAutoGenRoundtable._stringify_content(
                msg.get("content", "")
            )
            if not content:
                continue
            records.append(
                RoundtableDialogueTurn(
                    round=idx,
                    sector="",
                    speaker=_AGENT_SPEAKERS.get(source, source),
                    message=content[:500],
                )
            )
        return records
