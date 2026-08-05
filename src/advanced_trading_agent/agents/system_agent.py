"""
System Agent — 组长与裁判

职责:
1. 初始化: 加载 Tier 1 → 数据质量检查 → Memory 召回
2. Round 1 调度 (数据流控制)
3. 判断是否进 Round 2
4. 执行硬风控 (三层)
5. 最终裁定

硬风控三时间点:
- ① 分析前: ST/停牌/退市 → HARD_VETO 直接终止
- ② Round1 后: 流动性/涨跌停 → SOFT_VETO 带入讨论
- ③ 裁定前: 冲击成本/仓位 → 最终 HARD_VETO

借鉴 TradingAgents' portfolio_manager.py 的裁定模式,
但硬风控由代码执行, LLM 不可覆盖。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from ..core.cache_manager import Tier1Data, WINTER_SENTIMENTS, decide_tier2_loading
from ..core.data_quality import DataQualityChecker
from ..llm.client import LLMClient
from ..risk.hard_risk import HardRiskController
from ..risk.soft_risk import SignalType, SoftRiskAssessment, SoftRiskController
from ..roundtable.contradiction_detector import ContradictionDetector
from ..roundtable.vote_aggregator import aggregate_with_neutral_check
from .contract import basic_self_check, build_node_audit_update
from .schemas import (
    AnalysisReport,
    BacktestReport,
    DecisionType,
    EventReport,
    MarketReport,
    RiskVerdict,
    SystemDecision,
    SystemRubric,
)

logger = logging.getLogger(__name__)


_DECISION_RANK = {
    DecisionType.REJECT: 0,
    DecisionType.WATCH: 1,
    DecisionType.NEUTRAL: 2,  # v2 新增（ADR-0011 §决策 2）— NEUTRAL 在 WATCH 之上
    DecisionType.RECOMMEND: 3,
}


# ============================================================
# Internal data carriers — keep ``final_decision_node`` thin.
# ============================================================


@dataclass(frozen=True)
class RiskInputs:
    """All risk-related inputs collected for the final decision.

    Each ``check`` is the verbatim dict produced by the corresponding risk
    node (``risk_check_*`` from :mod:`graph.risk_nodes`); ``overlay`` is
    the HardRiskController re-evaluation of the proposed position; and
    ``soft_assessment`` is the :class:`SoftRiskController.assess_all`
    result. Bundling them here lets each post-LLM override function
    accept one parameter instead of nine.
    """

    risk_check_1: dict[str, Any] = field(default_factory=dict)
    risk_check_2: dict[str, Any] = field(default_factory=dict)
    risk_check_3: dict[str, Any] = field(default_factory=dict)
    risk_overlay: dict[str, Any] = field(default_factory=dict)
    soft_assessment: SoftRiskAssessment = field(default_factory=SoftRiskAssessment)

    def any_hard_veto(self) -> bool:
        return any(
            check.get("verdict") == "HARD_VETO"
            for check in (
                self.risk_check_1,
                self.risk_check_2,
                self.risk_check_3,
                self.risk_overlay,
            )
        )

    def any_soft_veto(self) -> bool:
        return any(
            check.get("verdict") == "SOFT_VETO"
            for check in (
                self.risk_check_1,
                self.risk_check_2,
                self.risk_check_3,
                self.risk_overlay,
            )
        )


@dataclass(frozen=True)
class Round2Context:
    """Structured view of the Round 2 moderator output for rubric consumption."""

    summary: str
    final_pressure: str  # "upgrade" | "neutral" | "downgrade"
    provider: str
    fallback_reason: str
    has_unresolved_conflicts: bool


def _build_system_rubric(
    *,
    market_rpt: Any,
    event_rpt: Any,
    analysis_rpt: Any,
    backtest_rpt: Any,
    memory_ctx: str,
    risk1: dict[str, Any],
    risk_overlay: dict[str, Any],
    risk3_verdict: str,
    risk3_reasons: list[str],
    risk2: dict[str, Any],
    soft_assessment: Any,
    round2_summary: str,
    round2_final_pressure: str,
) -> SystemRubric:
    """Build a deterministic rubric before asking the LLM to express the decision."""
    support: list[str] = []
    objections: list[str] = []
    forced_downgrades: list[str] = []

    market_score = 0
    if market_rpt:
        if market_rpt.market_state in (
            "冰点",
            "高潮",
        ) or market_rpt.capital_confirmation in ("资金背离", "资金不足"):
            market_score = 1 if market_rpt.position_cap > 0 else 0
            objections.append(
                f"市场/资金约束: {market_rpt.market_state}, {market_rpt.capital_confirmation}"
            )
        else:
            market_score = 2
            support.append(
                f"市场环境可交易: {market_rpt.market_state}, {market_rpt.capital_confirmation}"
            )
    else:
        objections.append("缺少市场报告")

    event_score = 0
    if event_rpt:
        if (
            event_rpt.direction == "利好"
            and event_rpt.chain_quality == "direct"
            and event_rpt.confidence >= 0.6
        ):
            event_score = 2
            support.append(f"事件链条直接且偏利好: {event_rpt.event_type}")
        elif event_rpt.direction == "利好" and event_rpt.chain_quality != "weak":
            event_score = 1
            objections.append("事件存在但置信度/链条强度不足")
        else:
            objections.append(
                f"事件不支持推荐: {event_rpt.direction}/{event_rpt.chain_quality}"
            )
    else:
        objections.append("缺少事件报告")

    analysis_score = 0
    if analysis_rpt and analysis_rpt.stock_rankings:
        top = analysis_rpt.stock_rankings[0]
        warnings = list(top.warnings or []) + list(analysis_rpt.factor_warnings or [])
        if top.composite_score >= 7 and not warnings:
            analysis_score = 2
            support.append(f"因子排序靠前: {top.code} {top.composite_score:.1f}")
        else:
            analysis_score = 1
            objections.append("因子分数或拥挤警告不足以直接推荐")
    else:
        objections.append("缺少可用因子排序")

    backtest_score = 0
    if backtest_rpt:
        if (
            backtest_rpt.sample_size >= 30
            and backtest_rpt.win_rate >= 0.5
            and backtest_rpt.avg_excess_return > 0
        ):
            backtest_score = 2
            support.append(
                f"回测样本有效: n={backtest_rpt.sample_size}, "
                f"win={backtest_rpt.win_rate:.0%}, excess={backtest_rpt.avg_excess_return:+.2%}"
            )
        elif backtest_rpt.sample_size > 0:
            backtest_score = 1
            objections.append("回测样本/胜率/超额不足以支撑强推荐")
        else:
            objections.append("回测无有效样本")
    else:
        objections.append("缺少回测报告")

    memory_score = 1 if memory_ctx else 0
    if memory_ctx:
        support.append("存在同标的历史复盘记忆")

    risk_score = 2
    risk1_reasons = list(risk1.get("reasons", []) or [])
    overlay_reasons = list(risk_overlay.get("reasons", []) or [])
    if (
        risk1.get("verdict") == "HARD_VETO"
        or risk2.get("verdict") == "HARD_VETO"
        or risk_overlay.get("verdict") == "HARD_VETO"
        or risk3_verdict == "HARD_VETO"
    ):
        risk_score = 0
        forced_downgrades.extend(
            risk1_reasons + risk2.get("reasons", []) + overlay_reasons + risk3_reasons
            or ["硬风控否决"]
        )
    elif (
        risk1.get("verdict") == "SOFT_VETO"
        or risk2.get("verdict") == "SOFT_VETO"
        or risk3_verdict == "SOFT_VETO"
        or risk_overlay.get("verdict") == "SOFT_VETO"
    ):
        risk_score = 1
        forced_downgrades.extend(
            risk1_reasons + risk2.get("reasons", []) + risk3_reasons + overlay_reasons
        )

    if soft_assessment.signal in (SignalType.AVOID, SignalType.SELL):
        risk_score = 0
        forced_downgrades.extend(soft_assessment.reasons or ["软风控触发退出/回避"])
    elif soft_assessment.signal == SignalType.REDUCE:
        risk_score = min(risk_score, 1)
        forced_downgrades.extend(soft_assessment.reasons or ["软风控建议减仓"])

    if round2_summary:
        forced_downgrades.append("Round 2 存在争议，需写入反对意见或降级")
    if round2_final_pressure == "downgrade":
        forced_downgrades.append("Round 2 Moderator 要求降级")

    total_score = (
        market_score
        + event_score
        + analysis_score
        + backtest_score
        + memory_score
        + risk_score
    )
    if risk_score == 0:
        recommendation_floor = DecisionType.REJECT
    elif total_score >= 9 and not forced_downgrades:
        recommendation_floor = DecisionType.RECOMMEND
    else:
        recommendation_floor = DecisionType.WATCH

    return SystemRubric(
        market_score=market_score,
        event_score=event_score,
        analysis_score=analysis_score,
        backtest_score=backtest_score,
        memory_score=memory_score,
        risk_score=risk_score,
        total_score=total_score,
        recommendation_floor=recommendation_floor,
        support=support,
        objections=objections,
        forced_downgrades=forced_downgrades,
    )


def _enforce_rubric_floor(decision: SystemDecision, rubric: SystemRubric) -> bool:
    """Downgrade LLM output when deterministic rubric allows only a weaker conclusion."""
    if _DECISION_RANK[decision.decision] <= _DECISION_RANK[rubric.recommendation_floor]:
        return False

    original = decision.decision
    decision.decision = rubric.recommendation_floor
    if rubric.recommendation_floor == DecisionType.REJECT:
        decision.position = 0
        decision.risk_verdict = (
            RiskVerdict.SOFT_VETO if rubric.risk_score > 0 else RiskVerdict.HARD_VETO
        )
    elif rubric.recommendation_floor == DecisionType.WATCH:
        decision.position = 0

    reason = (
        f"结构化rubric限制: {original.value} 降级为 {rubric.recommendation_floor.value}"
    )
    decision.reasons = [reason, *decision.reasons]
    decision.objections = [
        *decision.objections,
        *rubric.objections,
        *rubric.forced_downgrades,
    ]
    decision.risk_details = [*decision.risk_details, *rubric.forced_downgrades]
    return True


def _hard_veto_reasons(*checks: dict[str, Any]) -> list[str]:
    """Collect all code-enforced HARD_VETO reasons from risk checks."""
    reasons: list[str] = []
    for check in checks:
        if check.get("verdict") == "HARD_VETO":
            reasons.extend(str(reason) for reason in check.get("reasons", []) or [])
    return reasons or ["硬风控否决"]


# ============================================================
# final_decision_node — phase helpers
#
# These were extracted from the original 300-line ``final_decision_node``
# to make the node a thin orchestrator. Each helper has one job; each
# accepts either a :class:`RiskInputs` bundle or the raw pieces it needs.
# ============================================================


def _collect_risk_inputs(
    state: dict[str, Any], ticker: str, llm: LLMClient
) -> RiskInputs:
    """Build the :class:`RiskInputs` bundle for the final decision.

    Runs :class:`HardRiskController.check_all` (position overlay) and
    :class:`SoftRiskController.assess_all` so downstream helpers don't
    have to know which tier of risk owns which field.
    """
    tier1_risk = state.get("tier1_data", {}).get("risk", {}) or {}
    tier2 = state.get("tier2_data", {}) or {}
    soft_state = tier2.get("current_state", {}) or {}

    proposed_position = tier1_risk.get("proposed_position")
    if proposed_position is None:
        proposed_position = (
            getattr(state.get("system_decision_obj"), "position", None) or 0.10
        )

    position_verdict = HardRiskController().check_all(
        code=ticker,
        daily_volume_cny=tier1_risk.get("daily_volume"),
        is_limit_up=tier1_risk.get("is_limit_up", False),
        is_limit_down=tier1_risk.get("is_limit_down", False),
        estimated_impact_bps=tier1_risk.get("estimated_impact_bps", 0),
        expected_return_bps=tier1_risk.get("expected_return_bps", 0),
        current_position_pct=tier1_risk.get("current_position", 0),
        current_sector_pct=tier1_risk.get("current_sector_position", 0),
        proposed_pct=proposed_position,
    )

    soft_assessment = SoftRiskController().assess_all(
        holding_days=tier1_risk.get("holding_days", soft_state.get("holding_days", 0)),
        current_return=tier1_risk.get(
            "current_return", soft_state.get("current_return", 0)
        ),
        portfolio_drawdown=tier1_risk.get(
            "portfolio_drawdown",
            soft_state.get("portfolio_drawdown", 0),
        ),
        half_life_days=tier1_risk.get(
            "half_life_days", soft_state.get("half_life_days")
        ),
        invalid_conditions=tier1_risk.get(
            "invalid_conditions",
            soft_state.get("invalid_conditions"),
        ),
        current_state=soft_state or tier1_risk.get("current_state"),
        llm=llm,
    )

    return RiskInputs(
        risk_check_1=state.get("risk_check_1", {}) or {},
        risk_check_2=state.get("risk_check_2", {}) or {},
        risk_check_3=state.get("risk_check_3", {}) or {},
        risk_overlay={
            "verdict": position_verdict.verdict.value,
            "reasons": position_verdict.reasons,
            "suggested": position_verdict.suggested_actions,
        },
        soft_assessment=soft_assessment,
    )


def _format_agent_summary(
    market: MarketReport | None,
    event: EventReport | None,
    analysis: AnalysisReport | None,
    backtest: BacktestReport | None,
) -> str:
    """Render the per-agent one-liners used in the LLM prompt and audit log."""
    lines: list[str] = []
    if market:
        lines.append(
            f"Market Agent: 市场{market.market_state}, "
            f"仓位上限{market.position_cap:.0%}, "
            f"资金{market.capital_confirmation}"
        )
    if event:
        lines.append(
            f"Event Agent: [{event.event_type}] "
            f"{event.direction}({event.confidence:.0%}), "
            f"链条{event.chain_quality}"
        )
    if analysis:
        lines.append(
            f"Analysis Agent: 板块评分{analysis.sector_score or 'N/A'}, "
            f"Top股票{len(analysis.stock_rankings)}只"
        )
    if backtest:
        lines.append(
            f"Backtest Agent: {backtest.sample_size}样本, "
            f"胜率{backtest.win_rate:.0%}, "
            f"超额{backtest.avg_excess_return:+.2%}"
        )
    return "\n".join(lines)


def _format_round2_context(state: dict[str, Any]) -> Round2Context:
    """Extract the structured Round 2 moderator output.

    Falls back to legacy keyword-based parsing if the new ``moderator_output``
    field is missing — preserves backward compatibility with older runs.
    """
    round2 = state.get("round2_state", {}) or {}
    table_summary = state.get("round2_summary", "") or round2.get("summary", "")
    moderator = round2.get("moderator_output")
    contradiction_records = round2.get("contradiction_records", [])

    if moderator:
        final_pressure = str(moderator.get("final_pressure", "neutral"))
        unresolved_ids = moderator.get("unresolved_contradiction_ids", [])
        parts: list[str] = []
        if table_summary:
            parts.append(table_summary)
        for rec in contradiction_records:
            if rec.get("id") in unresolved_ids:
                parts.append(f"  - 未解决 [{rec['id']}]: {rec.get('description', '')}")
        if not moderator.get("converged", True):
            parts.append("  - Round 2 辩论未收敛")
        has_conflicts = bool(unresolved_ids) or not moderator.get("converged", True)
        summary = "\n".join(parts) if parts else table_summary
    else:
        final_pressure = str(round2.get("final_pressure", "neutral") or "neutral")
        summary = table_summary
        has_conflicts = bool(round2.get("unresolved_conflicts"))

    return Round2Context(
        summary=summary,
        final_pressure=final_pressure,
        provider=str(round2.get("provider", "") or ""),
        fallback_reason=str(round2.get("fallback_reason", "") or ""),
        has_unresolved_conflicts=has_conflicts,
    )


def _build_final_decision_prompt(
    *,
    ticker: str,
    trade_date: str,
    agent_summary: str,
    round2_ctx: Round2Context,
    risks: RiskInputs,
    soft_assessment: SoftRiskAssessment,
    rubric: SystemRubric,
    memory_ctx: str,
) -> str:
    """Assemble the LLM prompt for the final decision."""
    risk3 = risks.risk_check_3
    return f"""你是 System Agent, 负责最终裁定。

## 标的
{ticker} ({trade_date})

## 各 Agent 分析汇总
{agent_summary}

## Round 2 争议
{round2_ctx.summary or "无明显矛盾"}

## Round 2 元数据
provider={round2_ctx.provider or "none"}
final_pressure={round2_ctx.final_pressure}
fallback_reason={round2_ctx.fallback_reason or "none"}

## Round 2 圆桌要求
如果圆桌仍存在未消除分歧, 最终裁定必须降级或写入反对意见。
如果 final_pressure=downgrade, 最终裁定不得为推荐。

## 硬风控
risk_check_1={risks.risk_check_1}
risk_check_2={risks.risk_check_2}
risk_check_3={risk3}
position_overlay={risks.risk_overlay}

## 软风控
{soft_assessment}

## 历史记忆
{memory_ctx[:400] if memory_ctx else "暂无"}

## 结构化 Rubric
{rubric.model_dump_json(indent=2)}

## 裁定规则
推荐: Alpha 清晰 + 资金确认 + 因子支持 + 回测有效 + 风控通过
观察: Alpha 存在但样本不足/资金背离/估值过高/链条偏弱
拒绝: 风控不通过/Alpha 不清晰/反例强/成本过高

每个推荐必须绑定 Alpha 来源。
硬风控 HARD_VETO 不可覆盖, 必须输出拒绝。
结构化 Rubric 给出的是最高允许裁定等级，不能被 LLM 上调。"""


def _call_llm_decision(
    llm: LLMClient,
    prompt: str,
    risk3_verdict: str,
    risk3_reasons: list[str],
) -> SystemDecision:
    """Invoke the LLM and return a structured :class:`SystemDecision`.

    On any LLM error, fall back to a conservative WATCH — never raise, so
    the workflow can still emit a final report and audit trace.
    """
    try:
        return llm.chat(
            messages=[
                (
                    "system",
                    "你是 A 股交易系统组长。"
                    "严格遵守硬风控结果。"
                    "不输出无 Alpha 来源的推荐。",
                ),
                ("human", prompt),
            ],
            response_format=SystemDecision,
        )
    except Exception as exc:
        logger.warning("LLM decision failed, defaulting to watch: %s", exc)
        return SystemDecision(
            decision=DecisionType.WATCH,
            alpha_source=[],
            horizon_days=5,
            reasons=["LLM 不可用, 默认观察"],
            objections=["无法获取 LLM 裁定"],
            risk_verdict=(
                RiskVerdict.PASS if risk3_verdict == "PASS" else RiskVerdict.SOFT_VETO
            ),
            risk_details=risk3_reasons,
            reasoning="LLM 降级: 默认观察",
        )


def _apply_hard_veto_override(
    decision: SystemDecision,
    risks: RiskInputs,
) -> bool:
    """Force REJECT + HARD_VETO when any code-level check says HARD_VETO.

    Returns True if a hard veto was applied (caller skips the rubric-floor
    enforcement, since REJECT is already the strictest level).
    """
    if not risks.any_hard_veto():
        return False
    reasons = _hard_veto_reasons(
        risks.risk_check_1,
        risks.risk_check_2,
        risks.risk_check_3,
        risks.risk_overlay,
    )
    decision.decision = DecisionType.REJECT
    decision.risk_verdict = RiskVerdict.HARD_VETO
    decision.position = 0
    decision.reasons = [f"硬风控否决: {'; '.join(reasons)}"]
    decision.risk_details = reasons
    decision.reasoning = "硬风控不通过"
    return True


def _apply_soft_veto_override(decision: SystemDecision, risks: RiskInputs) -> None:
    """Apply SOFT_VETO overlay: tag ``risk_verdict`` and downgrade RECOMMEND.

    The rubric floor already prevents RECOMMEND promotion when SOFT_VETO
    reasons are present, but the LLM may still emit RECOMMEND. This helper
    is the explicit catch that:
      - sets ``decision.risk_verdict = SOFT_VETO``
      - appends the reasons to ``decision.objections``
      - downgrades RECOMMEND → WATCH so the audit chain is honest.
    """
    if not risks.any_soft_veto():
        return
    decision.risk_verdict = RiskVerdict.SOFT_VETO
    risk_reasons = (
        risks.risk_check_1.get("reasons", [])
        + risks.risk_check_2.get("reasons", [])
        + risks.risk_check_3.get("reasons", [])
        + risks.risk_overlay.get("reasons", [])
    )
    decision.risk_details = risk_reasons
    decision.objections = [*decision.objections, *risk_reasons]
    if decision.decision == DecisionType.RECOMMEND:
        decision.decision = DecisionType.WATCH
        decision.position = 0
        decision.reasons = ["软风控未通过，推荐降级为观察", *decision.reasons]


def _apply_soft_assessment_override(
    decision: SystemDecision,
    soft: SoftRiskAssessment,
) -> None:
    """Apply the ``SoftRiskController.assess_all`` signal to the decision.

    AVOID/SELL → REJECT (matches rubric's ``risk_score=0`` floor).
    REDUCE → cap position at 5% and downgrade RECOMMEND → WATCH.
    """
    if soft.signal in (SignalType.AVOID, SignalType.SELL):
        decision.decision = DecisionType.REJECT
        decision.risk_verdict = RiskVerdict.SOFT_VETO
        decision.position = 0
        decision.reasons = ["软风控触发退出/回避", *soft.reasons]
        decision.risk_details = soft.reasons
    elif soft.signal == SignalType.REDUCE:
        decision.risk_verdict = RiskVerdict.SOFT_VETO
        decision.risk_details = soft.reasons
        if decision.decision == DecisionType.RECOMMEND:
            decision.decision = DecisionType.WATCH
            decision.position = min(decision.position or 0.05, 0.05)
            decision.reasons = ["软风控建议减仓，推荐降级为观察", *decision.reasons]


def _roundtable_stances_from_state(state: dict[str, Any]) -> list[Any]:
    """Collect Round 1/2 agent stances available in state (ADR-0011 §决策 4).

    Only sources that write a ``{source}_stance`` key are included today
    (industry_quality / etf_microstructure). Once market/event/analysis/backtest
    write stances carrying ``agent`` + ``data_status``, they slot in here and
    the per-stance NEUTRAL trigger activates automatically.
    """
    stances: list[Any] = []
    for key in ("industry_quality_stance", "etf_microstructure_stance"):
        stance = state.get(key)
        if stance is not None:
            stances.append(stance)
    return stances


def _apply_neutral_override(decision: SystemDecision, state: dict[str, Any]) -> bool:
    """Force NEUTRAL when pre-roundtable evidence reports insufficient data.

    Single production implementation (ADR-0013, H1 方案 A). Delegates to
    ``vote_aggregator.aggregate_with_neutral_check`` — the ADR-0011 §决策 4 spec —
    instead of maintaining a parallel override, so the spec is the runtime and
    the two implementations can no longer drift.
    """
    tier2 = dict(state.get("tier2_data") or {})
    report = state.get("pre_roundtable_evidence_report")
    if isinstance(report, dict):
        tier2.setdefault("pre_roundtable_evidence", report)
    result = aggregate_with_neutral_check(_roundtable_stances_from_state(state), tier2)
    neutral_sources = [str(x) for x in result.get("neutral_sources", [])]
    if not neutral_sources:
        return False

    degraded = [str(x) for x in result.get("data_dimensions_degraded", [])]
    source_text = ", ".join(neutral_sources)
    decision.decision = DecisionType.NEUTRAL
    decision.position = None
    decision.alpha_source = []
    decision.neutral_sources = neutral_sources
    decision.data_dimensions_degraded = degraded
    decision.reasons = [f"数据不足触发 NEUTRAL: {source_text}", *decision.reasons]
    decision.objections = [*decision.objections, *degraded]
    decision.reasoning = (
        f"aggregate_with_neutral_check=NEUTRAL; "
        f"neutral_sources={neutral_sources}; "
        f"data_dimensions_degraded={degraded}"
    )
    return True


def _build_final_evidence(
    decision: SystemDecision,
    rubric: SystemRubric,
    risks: RiskInputs,
    round2_ctx: Round2Context,
    is_veto: bool,
    rubric_downgraded: bool,
) -> tuple[list[str], list[str]]:
    """Collect the (evidence, warnings) pair for the audit envelope."""
    evidence = [
        f"decision={decision.decision.value}",
        f"risk_verdict={decision.risk_verdict.value}",
        f"rubric_total={rubric.total_score}",
        f"rubric_floor={rubric.recommendation_floor.value}",
        f"rubric_downgraded={rubric_downgraded}",
        f"round2_provider={round2_ctx.provider or 'none'}",
        f"round2_final_pressure={round2_ctx.final_pressure}",
        f"risk1_verdict={risks.risk_check_1.get('verdict', 'PASS')}",
        f"risk_overlay_verdict={risks.risk_overlay.get('verdict', 'PASS')}",
        f"alpha_sources={len(decision.alpha_source)}",
        f"neutral_sources={len(decision.neutral_sources)}",
        f"data_dimensions_degraded={len(decision.data_dimensions_degraded)}",
        f"reasons={len(decision.reasons)}",
        f"objections={len(decision.objections)}",
    ]
    warnings: list[str] = []
    if not decision.alpha_source and decision.decision == DecisionType.RECOMMEND:
        warnings.append("推荐缺少 Alpha 来源")
    if is_veto:
        warnings.extend(risks.risk_check_3.get("reasons", []))
    warnings.extend(risks.risk_check_1.get("reasons", []))
    warnings.extend(risks.risk_overlay.get("reasons", []))
    warnings.extend(risks.soft_assessment.reasons)
    return evidence, warnings


def create_system_agent(llm: LLMClient):
    """创建 System Agent 节点函数"""

    def init_node(state: dict[str, Any]) -> dict[str, Any]:
        """初始化节点: 数据质量检查 + 判断 Winter 模式 + Tier2 加载决策

        这个节点在 Market Agent 之前执行。
        硬风控1 (ST/停牌/退市) 已在 Risk Check 1 节点完成。
        """
        ticker = state.get("company_of_interest", "")
        trade_date = state.get("trade_date", str(date.today()))
        tier1 = state.get("tier1_data", {})

        # 数据质量检查
        quality = DataQualityChecker.check_tier1(tier1)

        # 判断是否 Winter 模式
        sentiment = tier1.get("sentiment", {}).get("sentiment", "正常")
        winter = sentiment in WINTER_SENTIMENTS

        tier2_decision = decide_tier2_loading(
            Tier1Data(
                market=tier1.get("market", {}),
                sentiment=tier1.get("sentiment", {}),
                capital=tier1.get("capital", {}),
                winter_mode=winter,
            )
        )

        evidence = [
            f"ticker={ticker}",
            f"trade_date={trade_date}",
            f"sentiment={sentiment}",
            f"winter_mode={winter}",
        ]

        return build_node_audit_update(
            sender="System Init",
            data_quality_report=quality,
            system_state="running",
            tier1_data={**tier1, "winter_mode": winter},
            tier2_decision=tier2_decision,
            evidence=evidence,
            self_check=basic_self_check(
                evidence=evidence,
                passed_rules=["tier1_quality_checked", "tier2_loading_decided"],
                warnings=[],
                confidence="winter" if winter else "normal",
            ),
        )

    def round2_judge_node(state: dict[str, Any]) -> dict[str, Any]:
        """判断是否需要 Round 2 交叉质询

        使用 ContradictionDetector 进行双层矛盾检测:
        - 第一层: 8 个确定性模式
        - 第二层: LLM 语义检测 (仅当第一层发现 < 2 个矛盾时)
        """
        market_rpt = state.get("market_report_obj")
        event_rpt = state.get("event_report_obj")
        analysis_rpt = state.get("analysis_report_obj")
        backtest_rpt = state.get("backtest_report_obj")
        memory_recall = state.get("memory_recall")

        detector = ContradictionDetector()
        # NOTE (2026-08-05, audit): Round 2 已在 graph/conditional.py 简化为
        # 单轮 check, 不再有多轮 H/P/U/R AutoGen 圆桌, 因此这里没有可传的
        # ``roundtable_stances`` / ``tier2_data`` —— 生产只走 P5 (基于
        # market_rpt.capital_confirmation + event_rpt.direction 的 report 桥)。
        # 不要把 P5 的 event_rpt 兼容桥删掉只留 tier2 路径, 否则该调用点将
        # 检测不到任何矛盾, Round 2 门空转 (needs_round2 恒 False)。
        records = detector.detect(
            market_rpt=market_rpt,
            event_rpt=event_rpt,
            analysis_rpt=analysis_rpt,
            backtest_rpt=backtest_rpt,
            memory_recall=memory_recall,
            llm=llm,
        )

        contradictions = [r.description for r in records]
        contradiction_records = [r.model_dump(mode="json") for r in records]
        needs_round2 = len(contradictions) > 0

        evidence = [
            f"contradictions={len(contradictions)}",
            f"needs_round2={needs_round2}",
            f"detection_patterns={sum(1 for r in records if r.detection_method == 'pattern')}",
            f"detection_llm={sum(1 for r in records if r.detection_method == 'llm')}",
        ]

        return build_node_audit_update(
            sender="Round 2 Judge",
            round2_state={
                "active": needs_round2,
                "round_count": 0,
                "max_rounds": 8,
                "contradictions": contradictions,
                "contradiction_records": contradiction_records,
                "evidence_board": [],
                "round_history": [],
                "moderator_output": None,
                "current_speaker": "",
                "completed": not needs_round2,
                "summary": "",
                "provider": "none",
                "fallback_reason": "",
                "final_pressure": "neutral",
                "unresolved_conflicts": contradictions,
            },
            system_state="round2" if needs_round2 else "finalizing",
            evidence=evidence + contradictions,
            self_check=basic_self_check(
                evidence=evidence + contradictions,
                passed_rules=["round2_gate_evaluated"],
                warnings=contradictions,
                confidence=len(contradictions),
            ),
        )

    def final_decision_node(state: dict[str, Any]) -> dict[str, Any]:
        """最终裁定: LLM 综合 + 硬风控 3

        Thin orchestrator — see ``_collect_risk_inputs``,
        ``_format_agent_summary``, ``_format_round2_context``,
        ``_call_llm_decision``, ``_apply_hard_veto_override``,
        ``_apply_soft_veto_override``, ``_apply_soft_assessment_override``,
        ``_build_final_evidence`` for the per-phase logic.
        """
        ticker = state.get("company_of_interest", "")
        trade_date = state.get("trade_date", str(date.today()))

        # ---- Phase 1: collect inputs -------------------------------------
        market_rpt = state.get("market_report_obj")
        event_rpt = state.get("event_report_obj")
        analysis_rpt = state.get("analysis_report_obj")
        backtest_rpt = state.get("backtest_report_obj")
        memory_ctx = state.get("memory_context", "")

        risks = _collect_risk_inputs(state, ticker, llm)
        agent_summary = _format_agent_summary(
            market_rpt,
            event_rpt,
            analysis_rpt,
            backtest_rpt,
        )
        round2_ctx = _format_round2_context(state)

        # ---- Phase 2: build rubric + LLM call ----------------------------
        rubric = _build_system_rubric(
            market_rpt=market_rpt,
            event_rpt=event_rpt,
            analysis_rpt=analysis_rpt,
            backtest_rpt=backtest_rpt,
            memory_ctx=memory_ctx,
            risk1=risks.risk_check_1,
            risk_overlay=risks.risk_overlay,
            risk3_verdict=risks.risk_check_3.get("verdict", "PASS"),
            risk3_reasons=risks.risk_check_3.get("reasons", []),
            risk2=risks.risk_check_2,
            soft_assessment=risks.soft_assessment,
            round2_summary=round2_ctx.summary,
            round2_final_pressure=round2_ctx.final_pressure,
        )

        prompt = _build_final_decision_prompt(
            ticker=ticker,
            trade_date=trade_date,
            agent_summary=agent_summary,
            round2_ctx=round2_ctx,
            risks=risks,
            soft_assessment=risks.soft_assessment,
            rubric=rubric,
            memory_ctx=memory_ctx,
        )
        decision = _call_llm_decision(
            llm,
            prompt,
            risk3_verdict=risks.risk_check_3.get("verdict", "PASS"),
            risk3_reasons=risks.risk_check_3.get("reasons", []),
        )

        # ---- Phase 3: post-LLM overrides (HARD > SOFT > soft_assess) -----
        is_veto = _apply_hard_veto_override(decision, risks)
        is_neutral = False
        if not is_veto:
            _apply_soft_veto_override(decision, risks)
            _apply_soft_assessment_override(decision, risks.soft_assessment)
            is_neutral = _apply_neutral_override(decision, state)

        rubric_downgraded = False
        if not is_veto and not is_neutral:
            rubric_downgraded = _enforce_rubric_floor(decision, rubric)

        # ---- Phase 4: assemble audit envelope ----------------------------
        evidence, warnings = _build_final_evidence(
            decision,
            rubric,
            risks,
            round2_ctx,
            is_veto=is_veto,
            rubric_downgraded=rubric_downgraded,
        )
        return build_node_audit_update(
            sender="System Final Decision",
            system_decision_obj=decision,
            system_rubric=rubric.model_dump(mode="json"),
            risk_check_3={
                "verdict": decision.risk_verdict.value,
                "reasons": (
                    risks.risk_check_3.get("reasons", [])
                    + risks.soft_assessment.reasons
                ),
            },
            system_state="completed",
            evidence=evidence,
            self_check=basic_self_check(
                evidence=evidence,
                passed_rules=[
                    "hard_veto_override_enforced",
                    "soft_risk_state_checked",
                    "structured_rubric_floor_enforced",
                ],
                warnings=warnings,
                confidence=decision.decision.value,
            ),
        )

    return {
        "init": init_node,
        "round2_judge": round2_judge_node,
        "final": final_decision_node,
    }
