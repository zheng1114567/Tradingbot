"""S4 pre-roundtable evidence node and NEUTRAL priority tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from advanced_trading_agent.agents.schemas import (
    DecisionType,
    RiskVerdict,
    SystemDecision,
)
from advanced_trading_agent.agents.system_agent import create_system_agent
from advanced_trading_agent.graph.workflow import pre_roundtable_evidence_node
from advanced_trading_agent.roundtable.vote_aggregator import (
    aggregate_with_neutral_check,
)
from advanced_trading_agent.tool_nodes.pre_roundtable_evidence import (
    collect_pre_roundtable_evidence,
)
from advanced_trading_agent.tool_nodes.registry import get_allowed_tool_names


class RecommendLLM:
    def chat(self, *args: Any, **kwargs: Any) -> SystemDecision:
        return SystemDecision(
            decision=DecisionType.RECOMMEND,
            position=0.05,
            alpha_source=["mock"],
            horizon_days=5,
            reasons=["LLM 推荐"],
            objections=[],
            risk_verdict=RiskVerdict.PASS,
            reasoning="mock recommend",
        )


def _base_state(**overrides: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "company_of_interest": "510300",
        "trade_date": "2026-08-01",
        "tier1_data": {
            "risk": {
                "daily_volume": 100_000_000,
                "proposed_position": 0.05,
                "current_position": 0,
                "current_sector_position": 0,
                "is_limit_up": False,
                "is_limit_down": False,
            }
        },
        "tier2_data": {},
        "risk_check_1": {"verdict": "PASS", "reasons": []},
        "risk_check_2": {"verdict": "PASS", "reasons": []},
        "risk_check_3": {"verdict": "PASS", "reasons": []},
        "round2_state": {"final_pressure": "neutral"},
        "round2_summary": "",
        "memory_context": "",
    }
    state.update(overrides)
    return state


def test_collect_all_ok() -> None:
    report = collect_pre_roundtable_evidence(
        _base_state(
            industry_quality_data_status="ok",
            etf_microstructure_data_status="ok",
        )
    )

    assert report.data_status == "ok"
    assert report.neutral_sources == []
    assert report.data_dimensions_degraded == []


def test_collect_industry_insufficient() -> None:
    report = collect_pre_roundtable_evidence(
        _base_state(
            industry_quality_data_status="insufficient",
            industry_quality_data_dimensions_degraded=["申万 mapping 缺失"],
            etf_microstructure_data_status="ok",
        )
    )

    assert report.data_status == "insufficient"
    assert report.neutral_sources == ["industry_quality"]
    assert report.data_dimensions_degraded == ["申万 mapping 缺失"]


def test_collect_etf_insufficient() -> None:
    report = collect_pre_roundtable_evidence(
        _base_state(
            industry_quality_data_status="ok",
            etf_microstructure_data_status="insufficient",
            etf_microstructure_data_dimensions_degraded=["ETF 流动性 < 5000万"],
        )
    )

    assert report.data_status == "insufficient"
    assert report.neutral_sources == ["etf_microstructure"]
    assert report.data_dimensions_degraded == ["ETF 流动性 < 5000万"]


def test_collect_both_insufficient() -> None:
    report = collect_pre_roundtable_evidence(
        _base_state(
            industry_quality_data_status="insufficient",
            industry_quality_data_dimensions_degraded=["申万 mapping 缺失"],
            etf_microstructure_data_status="insufficient",
            etf_microstructure_data_dimensions_degraded=["ETF 规模 < 1亿"],
        )
    )

    assert report.data_status == "insufficient"
    assert report.neutral_sources == ["industry_quality", "etf_microstructure"]
    assert report.data_dimensions_degraded == ["申万 mapping 缺失", "ETF 规模 < 1亿"]


# ── 2026-08-05 M6: 覆盖新增 4 个 Round 1 source (market/event/analysis/backtest) ──
# 之前只 cover industry_quality + etf_microstructure, 导致 ADR-0011 §规则 18
# 的 NEUTRAL 触发面被收窄 — 这 4 个 source 各自 insufficient 也要能触发.


def test_collect_market_insufficient() -> None:
    report = collect_pre_roundtable_evidence(
        _base_state(
            market_data_status="insufficient",
            market_data_dimensions_degraded=["指数收盘价缺失"],
            industry_quality_data_status="ok",
            etf_microstructure_data_status="ok",
        )
    )

    assert report.data_status == "insufficient"
    assert "market" in report.neutral_sources
    assert "指数收盘价缺失" in report.data_dimensions_degraded


def test_collect_event_insufficient() -> None:
    report = collect_pre_roundtable_evidence(
        _base_state(
            event_data_status="insufficient",
            event_data_dimensions_degraded=["新闻 0 条"],
            industry_quality_data_status="ok",
            etf_microstructure_data_status="ok",
        )
    )

    assert report.data_status == "insufficient"
    assert "event" in report.neutral_sources


def test_collect_analysis_insufficient() -> None:
    report = collect_pre_roundtable_evidence(
        _base_state(
            analysis_data_status="insufficient",
            analysis_data_dimensions_degraded=["因子计算抛异常"],
            industry_quality_data_status="ok",
            etf_microstructure_data_status="ok",
        )
    )

    assert report.data_status == "insufficient"
    assert "analysis" in report.neutral_sources


def test_collect_backtest_insufficient() -> None:
    report = collect_pre_roundtable_evidence(
        _base_state(
            backtest_data_status="insufficient",
            backtest_data_dimensions_degraded=["样本 < 30"],
            industry_quality_data_status="ok",
            etf_microstructure_data_status="ok",
        )
    )

    assert report.data_status == "insufficient"
    assert "backtest" in report.neutral_sources


def test_collect_all_six_insufficient() -> None:
    """边界: 6 个 source 全部 insufficient → 全部进 neutral_sources, data_status=insufficient."""
    report = collect_pre_roundtable_evidence(
        _base_state(
            market_data_status="insufficient",
            event_data_status="insufficient",
            analysis_data_status="insufficient",
            backtest_data_status="insufficient",
            industry_quality_data_status="insufficient",
            etf_microstructure_data_status="insufficient",
        )
    )

    assert report.data_status == "insufficient"
    assert set(report.neutral_sources) == {
        "market",
        "event",
        "analysis",
        "backtest",
        "industry_quality",
        "etf_microstructure",
    }


def test_workflow_node_writes_tier2_pre_roundtable_evidence() -> None:
    result = pre_roundtable_evidence_node(
        _base_state(
            industry_quality_data_status="insufficient",
            industry_quality_data_dimensions_degraded=["申万 mapping 缺失"],
        )
    )

    payload = result["tier2_data"]["pre_roundtable_evidence"]
    assert payload["data_status"] == "insufficient"
    assert payload["neutral_sources"] == ["industry_quality"]
    assert result["pre_roundtable_evidence_report"] == payload


def test_vote_aggregator_all_ok_can_recommend() -> None:
    result = aggregate_with_neutral_check(
        [
            {"agent": "hedger", "pressure": "upgrade", "confidence": 1.0},
            {"agent": "policy", "pressure": "upgrade", "confidence": 1.0},
            {"agent": "unlock", "pressure": "upgrade", "confidence": 1.0},
            {"agent": "risk", "pressure": "upgrade", "confidence": 1.0},
        ],
        tier2_data={"pre_roundtable_evidence": {"data_status": "ok"}},
    )

    assert result["decision"] == "RECOMMEND"


def test_system_agent_forces_neutral_from_pre_roundtable_evidence() -> None:
    final_node = create_system_agent(RecommendLLM())["final"]
    state = _base_state(
        tier2_data={
            "pre_roundtable_evidence": {
                "data_status": "insufficient",
                "neutral_sources": ["industry_quality"],
                "data_dimensions_degraded": ["申万 mapping 缺失"],
            }
        }
    )

    result = final_node(state)
    decision = result["system_decision_obj"]

    assert decision.decision == DecisionType.NEUTRAL
    assert decision.position is None
    assert decision.alpha_source == []
    assert decision.neutral_sources == ["industry_quality"]
    assert decision.data_dimensions_degraded == ["申万 mapping 缺失"]


def test_registry_exposes_pre_roundtable_evidence_tool() -> None:
    assert "pre_roundtable_evidence" in get_allowed_tool_names("system")


def test_fixture_is_valid_json() -> None:
    path = (
        Path(__file__).parent / "fixtures" / "roundtable_pre_roundtable_evidence.json"
    )
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["system_decision"]["decision"] == "NEUTRAL"
    assert data["pre_roundtable_evidence"]["neutral_sources"] == ["industry_quality"]
