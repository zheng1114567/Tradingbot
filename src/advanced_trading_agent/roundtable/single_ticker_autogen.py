"""AutoGen-backed roundtable for single-ticker analysis.

Schema: the Moderator must emit
``{decision, position, reasons, objections, alpha_source}``.

This path is consumed by the new ``TradingSystem.analyze(use_multi_agent=True)``
entry-point in :mod:`advanced_trading_agent.graph.workflow`. Hard risk checks
(1/2/3) remain in code; this roundtable only fills the language and decision
shaping step that used to live in the sequential LangGraph pipeline.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from .base_autogen_roundtable import (
    AGENT_SPEAKERS,
    BaseAutoGenRoundtable,
    BaseRoundtableResult,
    _stringify,
)

logger = logging.getLogger(__name__)


@dataclass
class SingleTickerRoundtableResult(BaseRoundtableResult):
    """Single-ticker AutoGen result envelope."""

    provider: str = "autogen"
    mode: str = "single_ticker_roundtable"
    ticker: str = ""
    trade_date: str = ""
    decision: str = "WATCH"
    position: float = 0.0
    reasons: list[str] = field(default_factory=list)
    objections: list[str] = field(default_factory=list)
    alpha_source: list[str] = field(default_factory=list)
    confidence: str = "low"
    backtest_summary: dict[str, Any] = field(default_factory=dict)
    risk_veto: bool = False

    def to_summary_dict(self) -> dict[str, Any]:
        base = super().to_summary_dict()
        base.update(
            {
                "ticker": self.ticker,
                "trade_date": self.trade_date,
                "decision": self.decision,
                "position": self.position,
                "reasons": self.reasons,
                "objections": self.objections,
                "alpha_source": self.alpha_source,
                "confidence": self.confidence,
                "backtest_summary": self.backtest_summary,
                "risk_veto": self.risk_veto,
            }
        )
        return base


# Hard-coded thresholds mirrored from ``risk/hard_risk.py``. Kept here so the
# system prompt stays self-describing without an import cycle.
RISK_BLOCK_THRESHOLDS = {
    "liquidity_floor_cny": 10_000_000,  # min_daily_volume_cny
    "max_single_pct": 0.10,
    "max_sector_pct": 0.30,
}


class SingleTickerAutoGenRoundtable(BaseAutoGenRoundtable):
    """4-agent + Moderator AutoGen roundtable for a single ticker."""

    # BaseAutoGenRoundtable.__init__ only knows the LLM/timeout kwargs.
    # Everything else passed in by workflow callers (ticker, trade_date,
    # tier1_data, tier2_data, backtest_result, …) is stored as instance
    # state for the prompt/agent builders so the base ctor never sees an
    # unexpected kwarg.
    _INIT_BASE_KEYS = {
        "model",
        "provider",
        "timeout_seconds",
        "max_turns",
    }
    _INIT_INSTANCE_KEYS = {
        "ticker",
        "trade_date",
        "tier1_data",
        "tier2_data",
        "backtest_result",
    }

    def __init__(self, **kwargs: Any) -> None:
        base_kwargs = {k: v for k, v in kwargs.items() if k in self._INIT_BASE_KEYS}
        super().__init__(**base_kwargs)
        self._ticker: str = str(kwargs.get("ticker", "") or "")
        self._trade_date: str = str(kwargs.get("trade_date", "") or "")
        self._backtest: dict[str, Any] = kwargs.get("backtest_result") or {}
        self._tier1_data: dict[str, Any] = kwargs.get("tier1_data") or {}
        self._tier2_data: dict[str, Any] = kwargs.get("tier2_data") or {}

    # ----- subclass-specific prompt construction -------------------------
    def _build_task_prompt(  # type: ignore[override]
        self,
        *,
        ticker: str,
        trade_date: str,
        backtest_result: dict[str, Any] | None = None,
        **_unused: Any,
    ) -> str:
        self._ticker = ticker
        self._trade_date = trade_date
        self._backtest = backtest_result or {}
        bt_lines = []
        for key in ("sample_size", "win_rate", "avg_excess_return", "confidence"):
            if key in self._backtest:
                bt_lines.append(f"  {key}: {self._backtest[key]}")
        bt_block = "\n".join(bt_lines) or "  (无回测结果)"
        return (
            f"请召开单只票圆桌，标的: {ticker}，交易日: {trade_date}。\n"
            f"回测证据:\n{bt_block}\n\n"
            "四个专家必须围绕该标的发表意见。Moderator 必须在最后一次发言严格输出 JSON：\n"
            "{\n"
            '  "decision": "RECOMMEND | WATCH | REJECT",\n'
            '  "position": <0.0-0.10 的小数>,\n'
            '  "reasons": ["<r1>", "<r2>"],\n'
            '  "objections": ["<o1>"],\n'
            '  "alpha_source": ["<momentum | event | factor | backtest>"]\n'
            "}\n\n"
            "硬风控已经前置校验 (Risk Check 1 = PASS)。\n"
            "如果你给出 RECOMMEND，必须有至少一条 reason 引用动量/事件/因子/回测中的一项。\n"
            "如果你给出 REJECT，必须在 reasons 中给出风险点。\n"
        )

    def _build_moderator_contract(self) -> str:  # type: ignore[override]
        return (
            "最终输出要求：最后一次发言只输出一个 JSON 对象，不要 Markdown。\n"
            "顶层字段必须包含 decision、position、reasons、objections、alpha_source。\n"
            "decision 必须是 RECOMMEND / WATCH / REJECT。\n"
            "position 是 0.0-0.10 的小数。\n"
            "alpha_source 是数组，每项来自 momentum/event/factor/backtest。\n"
            "Risk Agent stance 为 block 时必须把 decision 设为 REJECT 并 position=0。"
        )

    def _build_agents(  # type: ignore[override]
        self,
        model_client: Any,
        *,
        ticker: str,
        trade_date: str,
        backtest_result: dict[str, Any] | None = None,
        **_unused: Any,
    ) -> list[Any]:
        from autogen_agentchat.agents import AssistantAgent

        bt = backtest_result or {}
        bt_summary = (
            f"sample_size={bt.get('sample_size', '?')}, "
            f"win_rate={bt.get('win_rate', '?')}, "
            f"avg_excess_return={bt.get('avg_excess_return', '?')}, "
            f"confidence={bt.get('confidence', '?')}"
        )
        system_context = (
            f"当前交易日: {trade_date}\n标的: {ticker}\n回测结果: {bt_summary}\n"
        )
        participant_contract = self._build_participant_contract()

        market = AssistantAgent(
            name="Market_Agent",
            model_client=model_client,
            system_message=(
                "你是 Market Agent，负责评估市场情绪、板块资金面。\n"
                f"{system_context}\n"
                "评估标准：板块热度、资金流入强度、市场情绪阶段。\n"
                f"{participant_contract}\n"
                "用 support / caution / block 给出结论。"
            ),
        )
        event = AssistantAgent(
            name="Event_Agent",
            model_client=model_client,
            system_message=(
                "你是 Event Agent，负责从事件驱动角度评估该标的。\n"
                f"{system_context}\n"
                "评估标准：政策催化、行业事件、新闻情绪、突发事件。\n"
                f"{participant_contract}\n"
                "用 support / caution / block 给出结论。"
            ),
        )
        analysis = AssistantAgent(
            name="Analysis_Agent",
            model_client=model_client,
            system_message=(
                "你是 Analysis Agent，负责因子和技术面评估。\n"
                f"{system_context}\n"
                "评估标准：动量因子、拥挤度、估值分位、技术形态。\n"
                f"{participant_contract}\n"
                "用 support / caution / block 给出结论。"
            ),
        )
        risk = AssistantAgent(
            name="Risk_Agent",
            model_client=model_client,
            system_message=(
                "你是 Risk Agent。\n"
                f"{system_context}\n"
                "对每个候选标的，最后一轮发言必须严格按以下格式输出（不要 Markdown）：\n"
                "STANCE: <support | caution | block>\n"
                "REASONS:\n"
                f"  - <原因 1>\n  - <原因 2>\n\n"
                "block 的判定（任一满足即 block）：\n"
                f"- 流动性 < {RISK_BLOCK_THRESHOLDS['liquidity_floor_cny']} (日成交额)\n"
                "- 涨跌停 / 停牌 / ST / 退市风险\n"
                f"- 单票仓位 > {RISK_BLOCK_THRESHOLDS['max_single_pct']:.0%}\n"
                f"- 板块集中度 > {RISK_BLOCK_THRESHOLDS['max_sector_pct']:.0%}\n"
                "- 你认为不可交易\n\n"
                "caution：风险存在但可交易，需要其他人讨论。\n"
                "support：无显著风险。\n"
                f"{participant_contract}\n"
                "不要给推荐意见，只给风险判断。block = 强否决。"
            ),
        )
        moderator = AssistantAgent(
            name="System_Moderator",
            model_client=model_client,
            system_message=(
                "你是 Moderator，负责综合 Market、Event、Analysis、Risk 四方的意见，"
                "做出最终决策。\n"
                f"{system_context}\n"
                f"{self._build_moderator_contract()}\n"
                "输出时把 evidence / objections 写到 reasons / objections 数组里。"
            ),
        )
        return [market, event, analysis, risk, moderator]

    # ----- parse output --------------------------------------------------
    def _parse_output(  # type: ignore[override]
        self,
        raw_messages: list[dict[str, Any]],
        *,
        ticker: str,
        trade_date: str,
        backtest_result: dict[str, Any] | None = None,
        **_unused: Any,
    ) -> SingleTickerRoundtableResult:
        payload = self._extract_moderator_payload(raw_messages)
        warnings: list[str] = []

        # Risk veto: if any Risk_Agent message says "block", force REJECT.
        risk_block = self._risk_blocked(raw_messages)
        decisions = self._coerce_decision_list(payload.get("decision"))

        if risk_block:
            warnings.append(f"risk_veto_enforced: {risk_block}")
            decision = "REJECT"
            position = 0.0
            alpha_source: list[str] = []
            reasons = [f"Risk Agent 否决: {risk_block}"]
            objections = self._collect_objections(raw_messages)
        else:
            # Otherwise use Moderator's structured decision.
            decision = self._normalise_decision(
                decisions[0] if decisions else payload.get("decision")
            )
            position = self._coerce_position(payload.get("position"))
            alpha_source = self._coerce_alpha(payload.get("alpha_source"))
            reasons = self._coerce_string_list(payload.get("reasons"))
            objections = self._coerce_string_list(
                payload.get("objections")
            ) or self._collect_objections(raw_messages)

        # If Moderator JSON failed entirely, fall back to WATCH.
        if not decisions and not risk_block and not payload:
            warnings.append("moderator_json_missing: WATCH fallback")
            decision = "WATCH"
            position = 0.0
            alpha_source = []
            reasons = reasons or ["Moderator 未输出有效 JSON，按 WATCH 处理"]
            objections = objections or []

        agent_outputs = self._agent_outputs_from_messages(raw_messages)
        dialogue_records = self._number_rounds(raw_messages)
        round_history = self._round_history(dialogue_records)
        disagreements = self.detect_stance_disagreements(raw_messages)
        if disagreements:
            warnings.append(
                "stance_disagreements: "
                + ", ".join(
                    f"{d['agent']}={d['primary']}!={d['secondary']}"
                    for d in disagreements
                )
            )
        summary = self._summarise_moderator(raw_messages) or "圆桌未达成结构化结论"

        return SingleTickerRoundtableResult(
            summary=summary,
            agent_outputs=agent_outputs,
            dialogue_records=dialogue_records,
            round_history=round_history,
            raw_messages=raw_messages,
            final_decisions=[
                {
                    "ticker": ticker,
                    "decision": decision,
                    "position": position,
                    "reasons": reasons,
                    "objections": objections,
                    "alpha_source": alpha_source,
                }
            ],
            excluded_by_roundtable=[],
            llm_provider=self.provider,
            model=self.model,
            warnings=warnings,
            stance_disagreements=disagreements,
            ticker=ticker,
            trade_date=trade_date,
            decision=decision,
            position=position,
            reasons=reasons,
            objections=objections,
            alpha_source=alpha_source,
            confidence=str(payload.get("confidence") or "low"),
            backtest_summary=backtest_result or {},
            risk_veto=bool(risk_block),
        )

    # ----- public entrypoint --------------------------------------------
    def run(  # type: ignore[override]
        self,
        *,
        ticker: str,
        trade_date: str,
        backtest_result: dict[str, Any] | None = None,
    ) -> SingleTickerRoundtableResult:
        result = super().run(
            ticker=ticker,
            trade_date=trade_date,
            backtest_result=backtest_result or {},
        )
        if isinstance(result, SingleTickerRoundtableResult):
            return result
        if isinstance(result, BaseRoundtableResult):
            coerced = SingleTickerRoundtableResult(
                summary=result.summary,
                raw_messages=result.raw_messages,
                error=result.error,
                warnings=result.warnings,
                stance_disagreements=result.stance_disagreements,
                llm_provider=result.llm_provider,
                model=result.model,
                ticker=ticker,
                trade_date=trade_date,
            )
            coerced.agent_outputs = result.agent_outputs
            coerced.dialogue_records = result.dialogue_records
            coerced.round_history = result.round_history
            coerced.final_decisions = result.final_decisions
            return coerced
        return SingleTickerRoundtableResult(
            summary=str(result),
            ticker=ticker,
            trade_date=trade_date,
            error=result.error if hasattr(result, "error") else "",
        )

    # ----- helpers -------------------------------------------------------
    @staticmethod
    def _extract_moderator_payload(
        raw_messages: list[dict[str, Any]],
    ) -> dict[str, Any]:
        for msg in reversed(raw_messages):
            source = str(msg.get("source") or "")
            if AGENT_SPEAKERS.get(source) != "Moderator":
                continue
            content = _stringify(msg.get("content", ""))
            block = BaseAutoGenRoundtable._parse_agent_json_block(content)
            if not block:
                # Fall back to any JSON-shaped object in the moderator message.
                for match in re.finditer(
                    r"\{[^{}]*\"decision\"[^{}]*\}", content, flags=re.S
                ):
                    try:
                        candidate = json.loads(match.group())
                    except json.JSONDecodeError:
                        continue
                    if isinstance(candidate, dict):
                        block = candidate
                        break
            if block and "decision" in block:
                return block
        return {}

    @staticmethod
    def _coerce_decision_list(value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(v) for v in value if v]
        if isinstance(value, str) and value:
            return [value]
        return []

    @staticmethod
    def _normalise_decision(value: Any) -> str:
        text = str(value or "").upper()
        if text in {"RECOMMEND", "WATCH", "REJECT"}:
            return text
        if "REJECT" in text:
            return "REJECT"
        if "RECOMMEND" in text or "BUY" in text:
            return "RECOMMEND"
        return "WATCH"

    @staticmethod
    def _coerce_position(value: Any) -> float:
        try:
            position = float(value)
        except (TypeError, ValueError):
            return 0.0
        if position < 0:
            return 0.0
        if position > 0.10:
            return 0.10
        return round(position, 4)

    @staticmethod
    def _coerce_alpha(value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        cleaned: list[str] = []
        for item in value:
            text = str(item or "").strip().lower()
            if text in {"momentum", "event", "factor", "backtest"}:
                cleaned.append(text)
        return cleaned

    @staticmethod
    def _coerce_string_list(value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []

    @staticmethod
    def _collect_objections(raw_messages: list[dict[str, Any]]) -> list[str]:
        out: list[str] = []
        for msg in raw_messages:
            source = AGENT_SPEAKERS.get(str(msg.get("source") or ""), "")
            if source in {"Market", "Event", "Analysis", "Risk"}:
                content = _stringify(msg.get("content", ""))
                out.extend(_extract_objection_lines(content))
        return out[:5]

    @staticmethod
    def _risk_blocked(raw_messages: list[dict[str, Any]]) -> str:
        for msg in raw_messages:
            source = AGENT_SPEAKERS.get(str(msg.get("source") or ""), "")
            if source != "Risk":
                continue
            content = _stringify(msg.get("content", ""))
            stance = BaseAutoGenRoundtable._parse_agent_json_block(content)
            if isinstance(stance, dict):
                stance = stance.get("stance")
            stance = str(stance or "").lower() if stance else ""
            if stance not in {"support", "caution", "block"}:
                stance = ""
            if not stance:
                # Direct STANCE: block line is also accepted.
                m = re.search(r"STANCE\s*:\s*(support|caution|block)", content, re.I)
                if m:
                    stance = m.group(1).lower()
            if stance == "block":
                return _first_reason(content) or "Risk agent 显式 block"
        return ""

    @staticmethod
    def _summarise_moderator(raw_messages: list[dict[str, Any]]) -> str:
        for msg in reversed(raw_messages):
            source = AGENT_SPEAKERS.get(str(msg.get("source") or ""), "")
            if source == "Moderator":
                content = _stringify(msg.get("content", ""))
                return content.replace("TERMINATE", "").strip()[:1000]
        return ""


def _extract_objection_lines(content: str) -> list[str]:
    out: list[str] = []
    for marker in ("风险", "担忧", "不足", "问题", "注意", "block", "否决"):
        if marker.lower() in content.lower():
            for sentence in re.split(r"[。！？\n]", content):
                s = sentence.strip()
                if marker in s and len(s) > 4:
                    out.append(s)
    return out[:3]


def _first_reason(content: str) -> str:
    m = re.search(r"REASONS\s*:\s*([\s\S]+)", content, re.I)
    if not m:
        return ""
    body = m.group(1)
    line = re.split(r"\n", body.strip(), maxsplit=1)[0]
    return re.sub(r"^[\s\-•]+", "", line).strip()
