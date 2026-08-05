"""Unit tests for the ``final_decision_node`` phase helpers extracted from
:mod:`advanced_trading_agent.agents.system_agent`.

These tests lock in the public contract of each phase helper so future
refactors of ``final_decision_node`` can rely on them. They cover:

- :class:`RiskInputs` predicates (``any_hard_veto`` / ``any_soft_veto``)
- :func:`_format_agent_summary` — formatting all 4 agent reports
- :func:`_format_round2_context` — both modern and legacy moderator shapes
- :func:`_apply_hard_veto_override` — REJECT + HARD_VETO + reasons
- :func:`_apply_soft_veto_override` — SOFT_VETO + objections + downgrade
- :func:`_apply_soft_assessment_override` — AVOID/SELL/REDUCE signals
- :func:`_build_final_evidence` — warning aggregation

The :func:`final_decision_node` end-to-end tests still live in
``test_agents.py::TestSystemAgent``; this file covers the leaf-level
helpers in isolation.
"""

from __future__ import annotations

from typing import Any

from advanced_trading_agent.agents.schemas import (
    AnalysisReport,
    BacktestReport,
    Confidence,
    DecisionType,
    EventReport,
    MarketReport,
    RiskVerdict,
    StockRanking,
    SystemDecision,
)
from advanced_trading_agent.agents.system_agent import (
    RiskInputs,
    Round2Context,
    _apply_hard_veto_override,
    _apply_neutral_override,
    _apply_soft_assessment_override,
    _apply_soft_veto_override,
    _build_final_evidence,
    _format_agent_summary,
    _format_round2_context,
)
from advanced_trading_agent.risk.soft_risk import SignalType, SoftRiskAssessment


# ---------------------------------------------------------------------------
# Test fixtures: pre-built report objects
# ---------------------------------------------------------------------------


def _market_report() -> MarketReport:
    return MarketReport(
        market_state="正常",
        position_cap=0.6,
        capital_confirmation="资金确认",
        sector_preference=["半导体"],
        reasoning="情绪稳定",
    )


def _event_report() -> EventReport:
    return EventReport(
        event_id="evt_1",
        event_type="政策",
        direction="利好",
        confidence=0.8,
        transmission_path="政策→订单→营收",
        evidence_level="权威媒体",
        pricing_status="未定价",
        chain_quality="direct",
        reasoning="明确事件",
    )


def _analysis_report() -> AnalysisReport:
    return AnalysisReport(
        sector_score=7.5,
        stock_rankings=[
            StockRanking(
                code="000001.SZ",
                name="测试",
                composite_score=7.5,
                main_driver="质量",
            ),
        ],
        factor_explanation="质量因子领先",
        reasoning="排序靠前",
    )


def _backtest_report() -> BacktestReport:
    return BacktestReport(
        sample_size=50,
        win_rate=0.55,
        avg_excess_return=0.01,
        confidence=Confidence.MEDIUM,
        reasoning="样本充足",
    )


def _make_decision(decision: DecisionType = DecisionType.RECOMMEND) -> SystemDecision:
    return SystemDecision(
        decision=decision,
        position=0.1,
        alpha_source=["因子"],
        horizon_days=5,
        reasons=["测试"],
        objections=[],
        risk_verdict=RiskVerdict.PASS,
        reasoning="mock",
    )


# ---------------------------------------------------------------------------
# RiskInputs
# ---------------------------------------------------------------------------


class TestRiskInputs:
    def test_empty_inputs_have_no_veto(self) -> None:
        ri = RiskInputs()
        assert ri.any_hard_veto() is False
        assert ri.any_soft_veto() is False

    def test_any_hard_veto_returns_true_when_any_check_is_hard_veto(self) -> None:
        ri = RiskInputs(
            risk_check_1={"verdict": "PASS"},
            risk_check_2={"verdict": "HARD_VETO", "reasons": ["x"]},
        )
        assert ri.any_hard_veto() is True

    def test_any_soft_veto_does_not_match_hard_veto(self) -> None:
        ri = RiskInputs(
            risk_check_1={"verdict": "HARD_VETO"},
            risk_check_2={"verdict": "PASS"},
        )
        assert ri.any_soft_veto() is False
        assert ri.any_hard_veto() is True

    def test_soft_veto_in_risk_overlay(self) -> None:
        ri = RiskInputs(risk_overlay={"verdict": "SOFT_VETO", "reasons": ["x"]})
        assert ri.any_soft_veto() is True


# ---------------------------------------------------------------------------
# _format_agent_summary
# ---------------------------------------------------------------------------


class TestFormatAgentSummary:
    def test_includes_all_four_agent_lines(self) -> None:
        text = _format_agent_summary(
            _market_report(),
            _event_report(),
            _analysis_report(),
            _backtest_report(),
        )
        assert "Market Agent" in text
        assert "Event Agent" in text
        assert "Analysis Agent" in text
        assert "Backtest Agent" in text

    def test_skips_missing_reports(self) -> None:
        text = _format_agent_summary(None, None, _analysis_report(), None)
        assert "Analysis Agent" in text
        assert "Market Agent" not in text
        assert "Event Agent" not in text
        assert "Backtest Agent" not in text

    def test_all_none_returns_empty(self) -> None:
        assert _format_agent_summary(None, None, None, None) == ""


# ---------------------------------------------------------------------------
# _format_round2_context
# ---------------------------------------------------------------------------


class TestFormatRound2Context:
    def test_modern_moderator_shape(self) -> None:
        state = {
            "round2_state": {
                "summary": "table summary text",
                "provider": "debate_engine",
                "fallback_reason": "",
                "moderator_output": {
                    "final_pressure": "downgrade",
                    "converged": False,
                    "unresolved_contradiction_ids": ["ct_capital_event"],
                },
                "contradiction_records": [
                    {"id": "ct_capital_event", "description": "资金 vs 事件"},
                ],
            },
            "round2_summary": "",
        }
        ctx = _format_round2_context(state)
        assert ctx.final_pressure == "downgrade"
        assert ctx.provider == "debate_engine"
        assert ctx.has_unresolved_conflicts is True
        assert "未解决 [ct_capital_event]" in ctx.summary
        assert "Round 2 辩论未收敛" in ctx.summary

    def test_legacy_fallback_uses_final_pressure_field(self) -> None:
        state = {
            "round2_state": {
                "summary": "old summary",
                "provider": "none",
                "fallback_reason": "",
                "final_pressure": "downgrade",
                # no moderator_output → legacy path
            },
            "round2_summary": "",
        }
        ctx = _format_round2_context(state)
        assert ctx.final_pressure == "downgrade"
        assert ctx.summary == "old summary"
        assert ctx.has_unresolved_conflicts is False

    def test_empty_state_yields_neutral_context(self) -> None:
        ctx = _format_round2_context({})
        assert ctx.final_pressure == "neutral"
        assert ctx.provider == ""
        assert ctx.has_unresolved_conflicts is False


# ---------------------------------------------------------------------------
# _apply_hard_veto_override
# ---------------------------------------------------------------------------


class TestApplyHardVetoOverride:
    def test_hard_veto_forces_reject_and_returns_true(self) -> None:
        decision = _make_decision(DecisionType.RECOMMEND)
        risks = RiskInputs(
            risk_check_3={"verdict": "HARD_VETO", "reasons": ["测试"]},
        )
        applied = _apply_hard_veto_override(decision, risks)
        assert applied is True
        assert decision.decision == DecisionType.REJECT
        assert decision.risk_verdict == RiskVerdict.HARD_VETO
        assert decision.position == 0
        assert "硬风控否决" in decision.reasons[0]
        assert decision.risk_details == ["测试"]

    def test_no_hard_veto_is_a_noop(self) -> None:
        decision = _make_decision(DecisionType.RECOMMEND)
        risks = RiskInputs(
            risk_check_1={"verdict": "PASS"},
            risk_check_2={"verdict": "PASS"},
            risk_check_3={"verdict": "PASS"},
            risk_overlay={"verdict": "PASS"},
        )
        applied = _apply_hard_veto_override(decision, risks)
        assert applied is False
        assert decision.decision == DecisionType.RECOMMEND
        assert decision.risk_verdict == RiskVerdict.PASS


# ---------------------------------------------------------------------------
# _apply_soft_veto_override
# ---------------------------------------------------------------------------


class TestApplySoftVetoOverride:
    def test_soft_veto_downgrades_recommend_and_sets_verdict(self) -> None:
        decision = _make_decision(DecisionType.RECOMMEND)
        risks = RiskInputs(
            risk_check_1={
                "verdict": "SOFT_VETO",
                "reasons": ["风险基础数据缺失"],
            },
            risk_check_2={"verdict": "PASS", "reasons": []},
            risk_check_3={"verdict": "PASS", "reasons": []},
            risk_overlay={"verdict": "PASS", "reasons": []},
        )
        _apply_soft_veto_override(decision, risks)
        assert decision.decision == DecisionType.WATCH
        assert decision.risk_verdict == RiskVerdict.SOFT_VETO
        assert decision.position == 0
        assert "风险基础数据缺失" in decision.objections
        assert "风险基础数据缺失" in decision.risk_details
        assert "软风控未通过" in decision.reasons[0]

    def test_soft_veto_does_not_touch_watch_decision(self) -> None:
        decision = _make_decision(DecisionType.WATCH)
        risks = RiskInputs(
            risk_check_1={"verdict": "SOFT_VETO", "reasons": ["x"]},
        )
        _apply_soft_veto_override(decision, risks)
        assert decision.decision == DecisionType.WATCH
        assert decision.risk_verdict == RiskVerdict.SOFT_VETO

    def test_no_soft_veto_is_a_noop(self) -> None:
        decision = _make_decision(DecisionType.RECOMMEND)
        original_objections = list(decision.objections)
        risks = RiskInputs(
            risk_check_1={"verdict": "PASS"},
            risk_check_2={"verdict": "PASS"},
            risk_check_3={"verdict": "PASS"},
            risk_overlay={"verdict": "PASS"},
        )
        _apply_soft_veto_override(decision, risks)
        assert decision.decision == DecisionType.RECOMMEND
        assert decision.risk_verdict == RiskVerdict.PASS
        assert decision.objections == original_objections


# ---------------------------------------------------------------------------
# _apply_soft_assessment_override
# ---------------------------------------------------------------------------


class TestApplySoftAssessmentOverride:
    def test_avoid_signal_forces_reject(self) -> None:
        decision = _make_decision(DecisionType.RECOMMEND)
        soft = SoftRiskAssessment(
            signal=SignalType.AVOID,
            reasons=["组合回撤触发熔断"],
        )
        _apply_soft_assessment_override(decision, soft)
        assert decision.decision == DecisionType.REJECT
        assert decision.risk_verdict == RiskVerdict.SOFT_VETO
        assert decision.position == 0
        # "软风控触发退出/回避" is prepended; the original reason is appended
        assert "组合回撤触发熔断" in decision.reasons
        assert "软风控触发退出/回避" in decision.reasons[0]

    def test_sell_signal_forces_reject(self) -> None:
        decision = _make_decision(DecisionType.WATCH)
        soft = SoftRiskAssessment(signal=SignalType.SELL, reasons=["止损"])
        _apply_soft_assessment_override(decision, soft)
        assert decision.decision == DecisionType.REJECT
        assert decision.risk_verdict == RiskVerdict.SOFT_VETO

    def test_reduce_signal_caps_position_at_5_percent(self) -> None:
        decision = _make_decision(DecisionType.RECOMMEND)
        decision.position = 0.15
        soft = SoftRiskAssessment(signal=SignalType.REDUCE, reasons=["持有期超限"])
        _apply_soft_assessment_override(decision, soft)
        assert decision.decision == DecisionType.WATCH
        assert decision.position == 0.05
        assert decision.risk_verdict == RiskVerdict.SOFT_VETO

    def test_reduce_signal_preserves_smaller_position(self) -> None:
        decision = _make_decision(DecisionType.RECOMMEND)
        decision.position = 0.03  # already below the 5% cap
        soft = SoftRiskAssessment(signal=SignalType.REDUCE, reasons=["x"])
        _apply_soft_assessment_override(decision, soft)
        # Cap should not increase position
        assert decision.position == 0.03

    def test_buy_signal_is_a_noop(self) -> None:
        decision = _make_decision(DecisionType.RECOMMEND)
        soft = SoftRiskAssessment(signal=SignalType.BUY)
        _apply_soft_assessment_override(decision, soft)
        assert decision.decision == DecisionType.RECOMMEND
        assert decision.risk_verdict == RiskVerdict.PASS


# ---------------------------------------------------------------------------
# _build_final_evidence
# ---------------------------------------------------------------------------


class TestBuildFinalEvidence:
    def test_warns_when_recommendation_lacks_alpha(self) -> None:
        decision = _make_decision(DecisionType.RECOMMEND)
        decision.alpha_source = []  # no alpha source
        risks = RiskInputs()
        evidence, warnings = _build_final_evidence(
            decision,
            _make_rubric(),
            risks,
            _make_round2_ctx(),
            is_veto=False,
            rubric_downgraded=False,
        )
        assert "推荐缺少 Alpha 来源" in warnings
        assert any("decision=" in e for e in evidence)

    def test_veto_includes_risk3_reasons_in_warnings(self) -> None:
        decision = _make_decision(DecisionType.REJECT)
        risks = RiskInputs(
            risk_check_3={"verdict": "HARD_VETO", "reasons": ["熔断"]},
        )
        _, warnings = _build_final_evidence(
            decision,
            _make_rubric(),
            risks,
            _make_round2_ctx(),
            is_veto=True,
            rubric_downgraded=False,
        )
        assert "熔断" in warnings


# ---------------------------------------------------------------------------
# Helpers for tests that need a rubric / round2 ctx
# ---------------------------------------------------------------------------


def _make_rubric() -> Any:
    from advanced_trading_agent.agents.schemas import SystemRubric

    return SystemRubric(
        market_score=1,
        event_score=1,
        analysis_score=1,
        backtest_score=0,
        memory_score=0,
        risk_score=2,
        total_score=5,
        recommendation_floor=DecisionType.WATCH,
        support=["x"],
        objections=["y"],
        forced_downgrades=[],
    )


def _make_round2_ctx() -> Round2Context:
    return Round2Context(
        summary="",
        final_pressure="neutral",
        provider="",
        fallback_reason="",
        has_unresolved_conflicts=False,
    )


def _base_decision() -> SystemDecision:
    return SystemDecision(
        decision=DecisionType.RECOMMEND,
        position=0.3,
        alpha_source=["因子"],
        reasons=["测试"],
        objections=[],
        reasoning="mock",
    )


def test_apply_neutral_override_forces_neutral_on_insufficient_state() -> None:
    """ADR-0013: pre_roundtable_evidence insufficient → decision 强制 NEUTRAL.

    回归: 生产只经 vote_aggregator.aggregate_with_neutral_check 单一实现,
    不再有平行的 _apply_pre_roundtable_neutral_override 漂移。
    """
    decision = _base_decision()
    state = {
        "pre_roundtable_evidence_report": {
            "data_status": "insufficient",
            "neutral_sources": ["market"],
            "data_dimensions_degraded": ["指数收盘价缺失"],
        }
    }

    assert _apply_neutral_override(decision, state) is True
    assert decision.decision == DecisionType.NEUTRAL
    assert decision.position is None
    assert decision.alpha_source == []
    assert decision.neutral_sources == ["market"]
    assert "指数收盘价缺失" in decision.data_dimensions_degraded
    assert any("NEUTRAL" in r for r in decision.reasons)


def test_apply_neutral_override_noop_on_ok_state() -> None:
    decision = _base_decision()
    state = {
        "pre_roundtable_evidence_report": {
            "data_status": "ok",
            "neutral_sources": [],
            "data_dimensions_degraded": [],
        }
    }

    assert _apply_neutral_override(decision, state) is False
    assert decision.decision == DecisionType.RECOMMEND
    assert decision.position == 0.3


def test_apply_neutral_override_reads_report_from_tier2() -> None:
    """报告放在 tier2_data.pre_roundtable_evidence 时同样触发 (workflow 路径)."""
    decision = _base_decision()
    state = {
        "tier2_data": {
            "pre_roundtable_evidence": {
                "data_status": "insufficient",
                "neutral_sources": ["event"],
                "data_dimensions_degraded": ["新闻 0 条"],
            }
        }
    }

    assert _apply_neutral_override(decision, state) is True
    assert decision.decision == DecisionType.NEUTRAL
    assert "event" in decision.neutral_sources
