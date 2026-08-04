"""JSON-first sector ETF watchlist contracts and deterministic decision rules."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


WatchlistStatus = Literal["active", "monitor", "excluded"]
Confidence = Literal["high", "medium", "low"]
ExcludedReason = Literal[
    "no_tradable_etf",
    "low_etf_liquidity",
    "etf_suspended",
    "mapping_uncertain",
]


class ETFWatchlistLimits(BaseModel):
    """Portfolio and report limits for the ETF observation pool."""

    max_roundtable_sectors: int = 8
    max_final_decisions: int = 3
    max_final_etfs_per_sector: int = 3
    max_active_sectors: int = 3
    max_total_active_weight: float = 0.60
    max_single_sector_weight: float = 0.15
    default_active_weight: float = 0.10
    high_confidence_active_weight: float = 0.15
    low_confidence_active_weight: float = 0.05
    monitor_weight: float = 0.0
    excluded_weight: float = 0.0


class WatchlistETFCandidate(BaseModel):
    """ETF candidate shown to and returned by the sector ETF roundtable."""

    code: str
    name: str
    match_score: float = 0.0
    liquidity_score: float = 0.0
    tracking_purity_score: float = 0.0
    total_score: float = 0.0
    reason: str = ""
    tradable: bool = True
    blocked_reasons: list[str] = Field(default_factory=list)
    pre_rank: int | None = None
    raw: dict[str, Any] = Field(default_factory=dict)


class SectorCandidatePayload(BaseModel):
    """Sector candidate passed into the batch roundtable."""

    sector_name: str
    pre_score: float
    momentum_score: float = 0.0
    breadth_score: float = 0.0
    event_score: float = 0.0
    evidence: dict[str, list[str]] = Field(default_factory=dict)
    support_evidence: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    raw_etf_candidates: list[WatchlistETFCandidate] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)


class ExcludedSectorCandidate(BaseModel):
    """Sector removed before roundtable because no executable ETF exists."""

    sector: str
    excluded_stage: Literal["pre_roundtable"] = "pre_roundtable"
    excluded_reason: ExcludedReason
    brief_evidence: list[str] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)


class SectorWatchlistDecision(BaseModel):
    """Final JSON contract for one sector in the ETF watchlist."""

    sector: str
    status: WatchlistStatus
    primary_etf: WatchlistETFCandidate
    backup_etfs: list[WatchlistETFCandidate] = Field(default_factory=list, max_length=2)
    watchlist_weight_hint: float = 0.0
    support_reasons: list[str] = Field(default_factory=list)
    objections: list[str] = Field(default_factory=list)
    risk_details: list[str] = Field(default_factory=list)
    why_primary_etf: list[str] = Field(default_factory=list)
    why_not_backups: list[str] = Field(default_factory=list)
    invalid_conditions: list[str] = Field(default_factory=list)
    confidence: Confidence = "low"
    review_horizon_days: list[int] = Field(default_factory=lambda: [1, 3, 5, 10])
    execution_requires_approval: bool = True
    execution_allowed: bool = False
    roundtable_score: float = 0.0


class DailyETFWatchlistReport(BaseModel):
    """Top-level JSON-first daily ETF observation pool report."""

    trade_date: str
    run_id: str
    scope: Literal["a_share_sector_etf_watchlist"] = "a_share_sector_etf_watchlist"
    generated_at: str = Field(default_factory=lambda: datetime.now().isoformat())
    limits: ETFWatchlistLimits = Field(default_factory=ETFWatchlistLimits)
    decisions: list[SectorWatchlistDecision] = Field(default_factory=list)
    excluded_sector_candidates: list[ExcludedSectorCandidate] = Field(
        default_factory=list
    )
    data_quality: dict[str, Any] = Field(default_factory=dict)
    roundtable_summary: dict[str, Any] = Field(default_factory=dict)
    approval: dict[str, Any] = Field(
        default_factory=lambda: {
            "status": "pending",
            "execution_allowed": False,
        }
    )


class RoundtableAgentOutput(BaseModel):
    """One roundtable participant's structured opinion."""

    agent: Literal["Market", "Event", "Analysis", "Risk"]
    sector: str
    stance: Literal["support", "caution", "block"]
    summary: str
    evidence: list[str] = Field(default_factory=list)
    objections: list[str] = Field(default_factory=list)


class RoundtableDialogueTurn(BaseModel):
    """One auditable dialogue turn in the ETF roundtable.

    Phase 2 audit trail: every turn now also carries the originating
    ``call_id`` (AutoGen's per-message id), a ``token_usage`` summary
    (prompt / completion / total tokens), the chain of ``input_turn_ids``
    the speaker conditioned on, plus a run-level ``status`` and
    ``termination_reason`` so the front-end can colour the timeline
    (green = completed, yellow = degraded, red = failed) without
    re-parsing the audit log.

    The ``speaker`` field is now a plain ``str`` (was a ``Literal``)
    so we can accept the additional speaker labels used by some
    sub-rounds (``Policy`` for system policy, ``HotMoney`` for the
    short-term capital agent, etc.).  The audit log still records the
    canonical 5 names; only the *additional* labels are newly
    permitted.
    """

    round: int
    sector: str
    speaker: str
    message: str
    references: list[str] = Field(default_factory=list)
    call_id: str = ""
    token_usage: dict = Field(default_factory=dict)
    input_turn_ids: list[str] = Field(default_factory=list)
    status: str = "completed"
    termination_reason: str = ""


def build_watchlist_report(
    *,
    trade_date: str,
    candidates: list[SectorCandidatePayload],
    excluded: list[ExcludedSectorCandidate],
    limits: ETFWatchlistLimits | None = None,
    provider: str = "rules_batch_roundtable",
    roundtable_summary: dict[str, Any] | None = None,
) -> DailyETFWatchlistReport:
    """Build deterministic JSON decisions from sector and ETF candidates.

    This is the fallback roundtable adapter: it preserves the contract that the
    System Agent must output JSON with a primary ETF, support reasons, objections,
    and weight hints, without requiring live LLM/AutoGen calls in tests.
    """
    limits = limits or ETFWatchlistLimits()
    roundtable_outputs = [
        output
        for candidate in candidates[: limits.max_roundtable_sectors]
        for output in _rule_roundtable_outputs(candidate)
    ]
    dialogue_records = _rule_roundtable_dialogue(
        candidates[: limits.max_roundtable_sectors], roundtable_outputs
    )
    decisions = [
        _decision_from_candidate(c, limits)
        for c in candidates[: limits.max_roundtable_sectors]
    ]
    decisions.sort(key=lambda item: item.roundtable_score, reverse=True)
    decisions = _enforce_active_limits(decisions[: limits.max_final_decisions], limits)
    base_roundtable_summary = {
        "provider": provider,
        "mode": "rules_batch_roundtable",
        "backtest_used": False,
        "agent_outputs": [
            output.model_dump(mode="json") for output in roundtable_outputs
        ],
        "dialogue_records": [turn.model_dump(mode="json") for turn in dialogue_records],
        "round_history": _round_history_from_dialogue(dialogue_records),
        "note": "Rules fallback roundtable; use AutoGen for the default batch ETF workflow.",
    }
    if roundtable_summary is not None:
        summary_updates = {
            key: value
            for key, value in roundtable_summary.items()
            if not (
                key in {"agent_outputs", "dialogue_records", "round_history"}
                and not value
            )
        }
        base_roundtable_summary = {
            **base_roundtable_summary,
            **summary_updates,
            "backtest_used": False,
        }
        decisions = _apply_roundtable_final_decisions(
            decisions, candidates, limits, base_roundtable_summary
        )
    base_roundtable_summary.update(
        {
            "input_sector_count": len(candidates),
            "roundtable_candidate_count": min(
                len(candidates), limits.max_roundtable_sectors
            ),
            "decision_count": len(decisions),
            "max_final_decisions": limits.max_final_decisions,
            "max_active_sectors": limits.max_active_sectors,
        }
    )
    return DailyETFWatchlistReport(
        trade_date=trade_date,
        run_id=f"etf_watchlist_{trade_date}_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
        limits=limits,
        decisions=decisions,
        excluded_sector_candidates=excluded,
        data_quality={
            "candidate_count": len(candidates),
            "excluded_count": len(excluded),
            "final_decision_count": len(decisions),
            "all_final_decisions_have_primary_etf": all(
                bool(d.primary_etf.code) for d in decisions
            ),
        },
        roundtable_summary=base_roundtable_summary,
    )


def render_watchlist_markdown(report: DailyETFWatchlistReport) -> str:
    """Render a readable Markdown report from the JSON contract."""
    lines = [
        "# A股板块 ETF 观察池",
        "",
        f"**交易日期**: {report.trade_date}",
        f"**运行ID**: {report.run_id}",
        f"**生成时间**: {report.generated_at}",
        "",
        "## 观察池结论",
        "",
    ]
    if not report.decisions:
        lines.append("未发现具备可交易 ETF 的板块候选。")
    for idx, decision in enumerate(report.decisions, start=1):
        primary = decision.primary_etf
        backups = "；".join(f"{e.code} {e.name}" for e in decision.backup_etfs) or "无"
        sector_outputs = [
            item
            for item in report.roundtable_summary.get("agent_outputs", [])
            if item.get("sector") == decision.sector
            or (
                item.get("sector") == "batch"
                and decision.sector in str(item.get("summary", ""))
            )
        ]
        sector_dialogue = [
            turn
            for turn in report.roundtable_summary.get("dialogue_records", [])
            if turn.get("sector") == decision.sector
        ]
        roundtable_output_lines = [
            f"- {item.get('agent')}: {item.get('stance')} - {item.get('summary')}"
            for item in sector_outputs
        ] or ["- 详见下方“圆桌完整对话记录”；本轮 AutoGen 为 batch 讨论。"]
        sector_dialogue_lines = [
            f"- R{turn.get('round')} {turn.get('speaker')}: {turn.get('message')}"
            for turn in sector_dialogue
        ] or ["- 详见下方“圆桌完整对话记录”。"]
        lines.extend(
            [
                f"### {idx}. {decision.sector} - {decision.status}",
                "",
                f"- **首选 ETF**: {primary.code} {primary.name}",
                f"- **备选 ETF**: {backups}",
                f"- **观察池权重**: {decision.watchlist_weight_hint:.0%}",
                f"- **置信度**: {decision.confidence}",
                "",
                "**支持理由**:",
                *[f"- {reason}" for reason in decision.support_reasons],
                "",
                "**圆桌输出**:",
                *roundtable_output_lines,
                "",
                "**圆桌对话记录**:",
                *sector_dialogue_lines,
                "",
                "**反对理由**:",
                *[
                    f"- {reason}"
                    for reason in (decision.objections or ["暂无重大反对意见"])
                ],
                "",
                "**为什么是首选 ETF**:",
                *[f"- {reason}" for reason in decision.why_primary_etf],
                "",
                "**失效条件**:",
                *[f"- {item}" for item in decision.invalid_conditions],
                "",
            ]
        )
    if report.excluded_sector_candidates:
        lines.extend(["## 剔除清单", ""])
        for item in report.excluded_sector_candidates:
            evidence = "；".join(item.brief_evidence[:4])
            lines.append(f"- **{item.sector}**: {item.excluded_reason}。{evidence}")
    dialogue_records = report.roundtable_summary.get("dialogue_records", [])
    if dialogue_records:
        lines.extend(["", "## 圆桌完整对话记录", ""])
        for turn in dialogue_records:
            lines.append(
                f"- R{turn.get('round')} {turn.get('speaker')} "
                f"[{turn.get('sector', 'batch')}]: {turn.get('message')}"
            )
    lines.extend(
        [
            "",
            "## 审批",
            "",
            f"- 状态: {report.approval.get('status', 'pending')}",
            f"- 可执行: {report.approval.get('execution_allowed', False)}",
        ]
    )
    return "\n".join(lines)


def _decision_from_candidate(
    candidate: SectorCandidatePayload,
    limits: ETFWatchlistLimits,
) -> SectorWatchlistDecision:
    etfs = sorted(
        candidate.raw_etf_candidates, key=lambda item: item.total_score, reverse=True
    )
    final_etfs = etfs[: limits.max_final_etfs_per_sector]
    if not final_etfs:
        raise ValueError(f"Sector {candidate.sector_name} has no ETF candidates")
    primary = final_etfs[0]
    backups = final_etfs[1:3]
    objections = list(candidate.risk_flags)
    score = candidate.pre_score + min(primary.total_score / 4.0, 3.0)
    confidence: Confidence = (
        "high"
        if score >= 9 and len(objections) <= 1
        else "medium"
        if score >= 7
        else "low"
    )
    status: WatchlistStatus
    if score >= 8 and primary.liquidity_score >= 1.0:
        status = "active"
    elif score >= 5:
        status = "monitor"
    else:
        status = "excluded"
    if primary.blocked_reasons:
        status = "excluded"
        objections.extend(primary.blocked_reasons)
    weight = _weight_for_status(status, confidence, limits)
    why_not_backups = [
        f"{etf.code} {etf.name}: 备选，综合分 {etf.total_score:.1f} 低于首选 {primary.total_score:.1f}"
        for etf in backups
    ]
    return SectorWatchlistDecision(
        sector=candidate.sector_name,
        status=status,
        primary_etf=primary,
        backup_etfs=backups,
        watchlist_weight_hint=weight,
        support_reasons=_support_reasons(candidate, primary),
        objections=objections,
        risk_details=objections,
        why_primary_etf=[
            primary.reason,
            f"ETF 综合分 {primary.total_score:.1f}，流动性评分 {primary.liquidity_score:.1f}",
            f"主题跟踪纯度评分 {primary.tracking_purity_score:.1f}",
        ],
        why_not_backups=why_not_backups,
        invalid_conditions=[
            "板块动量和宽度明显回落",
            "首选 ETF 成交额跌破流动性阈值",
            "事件催化证伪或新闻半衰期结束",
            "ETF 停牌、涨跌停或出现异常溢价",
        ],
        confidence=confidence,
        roundtable_score=round(score, 2),
    )


def _apply_roundtable_final_decisions(
    default_decisions: list[SectorWatchlistDecision],
    candidates: list[SectorCandidatePayload],
    limits: ETFWatchlistLimits,
    roundtable_summary: dict[str, Any],
) -> list[SectorWatchlistDecision]:
    """Use AutoGen Moderator JSON as the authoritative final ordering when available.

    Contract (统一后): 生产者 ``etf_watchlist_autogen`` 输出
    ``{sector, action(保留|剔除), primary_etf_code, reason}``;
    兼容历史 ``{status, primary_etf_code, support_reasons, objections}`` 形状。
    ``excluded_by_roundtable`` 清单中的 sector 一律从最终决策移除。
    """
    final_items = roundtable_summary.get("final_decisions")
    excluded_sectors = {
        str(item.get("sector") or "").strip()
        for item in roundtable_summary.get("excluded_by_roundtable", [])
        if isinstance(item, dict)
    }
    if (not isinstance(final_items, list) or not final_items) and not excluded_sectors:
        roundtable_summary["final_decisions_applied"] = False
        return default_decisions

    by_sector = {decision.sector: decision for decision in default_decisions}
    all_by_sector = {
        candidate.sector_name: _decision_from_candidate(candidate, limits)
        for candidate in candidates[: limits.max_roundtable_sectors]
        if candidate.raw_etf_candidates
    }
    by_sector.update(all_by_sector)

    # Moderator 全部剔除 (final_decisions 空) → 剔除清单直接作用于默认决策
    if not isinstance(final_items, list) or not final_items:
        filtered = [d for d in default_decisions if d.sector not in excluded_sectors]
        roundtable_summary["final_decisions_applied"] = bool(filtered)
        return filtered

    applied: list[SectorWatchlistDecision] = []
    for item in final_items[: limits.max_final_decisions]:
        if not isinstance(item, dict):
            continue
        sector = str(item.get("sector") or "").strip()
        if not sector or sector not in by_sector:
            continue
        if sector in excluded_sectors:
            continue  # Moderator 剔除清单优先
        decision = by_sector[sector].model_copy(deep=True)
        action = str(item.get("action") or "").strip().lower()
        status = str(item.get("status") or "").strip().lower()
        if action in ("exclude", "排除", "剔除"):
            decision.status = "excluded"
        elif status in ("active", "monitor", "excluded"):
            decision.status = status
        # 其余 (保留 / 未给 status) → 保持确定性状态, 不抬升
        confidence = str(item.get("confidence") or decision.confidence).strip().lower()
        if confidence in ("high", "medium", "low"):
            decision.confidence = confidence  # type: ignore[assignment]
        primary_code = str(
            item.get("primary_etf_code")
            or item.get("primary_etf")
            or item.get("top_etf")
            or ""
        ).strip()
        if primary_code:
            matched = [decision.primary_etf, *decision.backup_etfs]
            for etf in matched:
                if etf.code == primary_code:
                    decision.primary_etf = etf
                    decision.backup_etfs = [
                        candidate
                        for candidate in matched
                        if candidate.code != primary_code
                    ][:2]
                    break
        support_reasons = _coerce_reason_list(item.get("support_reasons"))
        if not support_reasons:
            reason = str(item.get("reason") or "").strip()
            if reason:
                support_reasons = [reason]
        objections = _coerce_reason_list(item.get("objections"))
        if support_reasons:
            decision.support_reasons = support_reasons
        if objections:
            decision.objections = objections
            decision.risk_details = objections
        # 硬风控复检: 确定性 blocked_reasons (停牌/涨跌停/退市/ST) 不得被 Moderator
        # 抬回 active/monitor — 项目不变量 §3.1 "硬风控不可覆盖"
        if decision.status in ("active", "monitor"):
            hard_blocked = list(
                getattr(decision.primary_etf, "blocked_reasons", None) or []
            )
            if hard_blocked:
                decision.status = "excluded"
                decision.objections = [
                    f"硬风控复检拦截: {decision.primary_etf.code} {hard_blocked}",
                    *decision.objections,
                ]
        decision.watchlist_weight_hint = _weight_for_status(
            decision.status, decision.confidence, limits
        )
        decision.execution_requires_approval = True
        decision.execution_allowed = False
        applied.append(decision)

    applied = _enforce_active_limits(applied, limits)
    roundtable_summary["final_decisions_applied"] = bool(applied)
    if not applied and not excluded_sectors:
        return default_decisions
    return applied


def _coerce_reason_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _rule_roundtable_outputs(
    candidate: SectorCandidatePayload,
) -> list[RoundtableAgentOutput]:
    """Produce deterministic fallback agent opinions from collected/processed data."""
    best_etf = max(candidate.raw_etf_candidates, key=lambda item: item.total_score)
    market_stance: Literal["support", "caution", "block"] = (
        "support"
        if candidate.momentum_score >= 5 and candidate.breadth_score >= 1
        else "caution"
    )
    event_stance: Literal["support", "caution", "block"] = (
        "support" if candidate.event_score >= 2 else "caution"
    )
    analysis_stance: Literal["support", "caution", "block"] = (
        "support" if best_etf.total_score >= 7 and best_etf.tradable else "block"
    )
    risk_stance: Literal["support", "caution", "block"] = (
        "block"
        if candidate.risk_flags
        and any("未匹配" in item or "流动性" in item for item in candidate.risk_flags)
        else "caution"
        if candidate.risk_flags
        else "support"
    )
    return [
        RoundtableAgentOutput(
            agent="Market",
            sector=candidate.sector_name,
            stance=market_stance,
            summary=f"板块动量 {candidate.momentum_score:.1f}，宽度 {candidate.breadth_score:.1f}",
            evidence=candidate.evidence.get("momentum", [])
            + candidate.evidence.get("breadth", []),
        ),
        RoundtableAgentOutput(
            agent="Event",
            sector=candidate.sector_name,
            stance=event_stance,
            summary=f"事件/新闻评分 {candidate.event_score:.1f}",
            evidence=candidate.evidence.get("events", []),
            objections=[]
            if event_stance == "support"
            else ["事件催化不足，状态不应仅靠动量上调"],
        ),
        RoundtableAgentOutput(
            agent="Analysis",
            sector=candidate.sector_name,
            stance=analysis_stance,
            summary=f"ETF 候选 {len(candidate.raw_etf_candidates)} 个，首选候选综合分 {best_etf.total_score:.1f}",
            evidence=[best_etf.reason],
            objections=best_etf.blocked_reasons,
        ),
        RoundtableAgentOutput(
            agent="Risk",
            sector=candidate.sector_name,
            stance=risk_stance,
            summary="默认不使用回测；只检查 ETF 可交易性、流动性和组合上限",
            evidence=[
                f"primary_candidate={best_etf.code}",
                f"liquidity_score={best_etf.liquidity_score:.1f}",
            ],
            objections=candidate.risk_flags,
        ),
    ]


def _rule_roundtable_dialogue(
    candidates: list[SectorCandidatePayload],
    outputs: list[RoundtableAgentOutput],
) -> list[RoundtableDialogueTurn]:
    """Build deterministic fallback dialogue records without LLM calls."""
    outputs_by_sector: dict[str, list[RoundtableAgentOutput]] = {}
    for output in outputs:
        outputs_by_sector.setdefault(output.sector, []).append(output)

    turns: list[RoundtableDialogueTurn] = []
    for round_idx, candidate in enumerate(candidates, start=1):
        sector = candidate.sector_name
        best_etf = max(candidate.raw_etf_candidates, key=lambda item: item.total_score)
        turns.append(
            RoundtableDialogueTurn(
                round=round_idx,
                sector=sector,
                speaker="Moderator",
                message=(
                    f"讨论 {sector}：先按板块强度、事件、ETF 可交易性和风险约束判断，"
                    f"必须落到首选 ETF {best_etf.code}。"
                ),
                references=["sector_score", "etf_candidates"],
            )
        )
        for output in outputs_by_sector.get(sector, []):
            refs = [f"{output.agent.lower()}_evidence"]
            if output.evidence:
                refs.extend(output.evidence[:2])
            turns.append(
                RoundtableDialogueTurn(
                    round=round_idx,
                    sector=sector,
                    speaker=output.agent,
                    message=f"{output.stance}: {output.summary}",
                    references=refs,
                )
            )
            for objection in output.objections[:2]:
                turns.append(
                    RoundtableDialogueTurn(
                        round=round_idx,
                        sector=sector,
                        speaker=output.agent,
                        message=f"反对意见：{objection}",
                        references=[f"{output.agent.lower()}_objection"],
                    )
                )
        turns.append(
            RoundtableDialogueTurn(
                round=round_idx,
                sector=sector,
                speaker="Moderator",
                message=(
                    f"小结：保留 {sector} 入最终排序，首选 ETF 为 {best_etf.code} {best_etf.name}；"
                    "执行仍需人工审批。"
                ),
                references=["primary_etf", "approval_required"],
            )
        )
    return turns


def _round_history_from_dialogue(
    dialogue_records: list[RoundtableDialogueTurn],
) -> list[dict[str, Any]]:
    """Group dialogue turns into a compact round_history for audit consumers."""
    grouped: dict[int, list[RoundtableDialogueTurn]] = {}
    for turn in dialogue_records:
        grouped.setdefault(turn.round, []).append(turn)
    return [
        {
            "round": round_number,
            "sector": turns[0].sector if turns else "",
            "turn_count": len(turns),
            "turns": [turn.model_dump(mode="json") for turn in turns],
        }
        for round_number, turns in sorted(grouped.items())
    ]


def _support_reasons(
    candidate: SectorCandidatePayload, primary: WatchlistETFCandidate
) -> list[str]:
    reasons = [
        f"板块预评分 {candidate.pre_score:.1f}",
        *candidate.support_evidence[:5],
        f"首选 ETF {primary.code} {primary.name} 匹配该板块且具备可交易性",
    ]
    return [reason for reason in reasons if reason]


def _weight_for_status(
    status: WatchlistStatus,
    confidence: Confidence,
    limits: ETFWatchlistLimits,
) -> float:
    if status != "active":
        return 0.0
    if confidence == "high":
        return limits.high_confidence_active_weight
    if confidence == "low":
        return limits.low_confidence_active_weight
    return limits.default_active_weight


def _enforce_active_limits(
    decisions: list[SectorWatchlistDecision],
    limits: ETFWatchlistLimits,
) -> list[SectorWatchlistDecision]:
    active_count = 0
    total_weight = 0.0
    adjusted: list[SectorWatchlistDecision] = []
    for decision in decisions:
        if decision.status != "active":
            adjusted.append(decision)
            continue
        would_exceed_count = active_count >= limits.max_active_sectors
        would_exceed_weight = (
            total_weight + decision.watchlist_weight_hint
            > limits.max_total_active_weight
        )
        if would_exceed_count or would_exceed_weight:
            downgraded = decision.model_copy(deep=True)
            downgraded.status = "monitor"
            downgraded.watchlist_weight_hint = 0.0
            downgraded.objections = [
                "active 名额或总权重约束降级为 monitor",
                *downgraded.objections,
            ]
            downgraded.risk_details = downgraded.objections
            adjusted.append(downgraded)
            continue
        decision.watchlist_weight_hint = min(
            decision.watchlist_weight_hint, limits.max_single_sector_weight
        )
        total_weight += decision.watchlist_weight_hint
        active_count += 1
        adjusted.append(decision)
    return adjusted
