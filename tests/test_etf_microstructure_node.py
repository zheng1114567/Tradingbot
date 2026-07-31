"""S2 ETF microstructure evidence path tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from advanced_trading_agent.agents.etf_execution import (
    ETFExecutionReport,
    build_etf_execution_report,
)
from advanced_trading_agent.agents.specs import get_agent_skill, require_full_v2_spec
from advanced_trading_agent.graph.workflow import etf_microstructure_node
from advanced_trading_agent.roundtable.vote_aggregator import (
    aggregate_with_neutral_check,
)


def test_check_etf_execution_thresholds_insufficient() -> None:
    report = build_etf_execution_report(
        "159999",
        avg_daily_turnover_cny=20_000_000,
        fund_size_cny=60_000_000,
        tracking_error=0.002,
    )
    assert report.data_status == "insufficient"
    assert report.neutral_triggered is True
    assert "ETF 流动性 < 5000万" in report.data_dimensions_degraded
    assert "ETF 规模 < 1亿" in report.data_dimensions_degraded


def test_check_etf_execution_thresholds_ok() -> None:
    report = build_etf_execution_report(
        "510300",
        avg_daily_turnover_cny=300_000_000,
        fund_size_cny=8_000_000_000,
        tracking_error=0.002,
    )
    assert report.data_status == "ok"
    assert report.neutral_triggered is False
    assert report.data_dimensions_degraded == []


def test_check_etf_execution_tracking_error_degraded() -> None:
    report = build_etf_execution_report(
        "510300",
        avg_daily_turnover_cny=300_000_000,
        fund_size_cny=8_000_000_000,
        tracking_error=0.008,
    )
    assert report.data_status == "degraded"
    assert "ETF 跟踪误差 > 0.5%" in report.data_dimensions_degraded


def test_etf_microstructure_spec_exists() -> None:
    skill = get_agent_skill("etf_microstructure")
    assert skill.version == "1.0.0"
    assert skill.weight == pytest.approx(0.20)
    assert not require_full_v2_spec(skill)


def test_node_liquidity_insufficient_returns_neutral() -> None:
    result = etf_microstructure_node(
        {
            "company_of_interest": "159999",
            "trade_date": "2026-08-01",
            "tier2_data": {
                "etf_microstructure": {
                    "avg_daily_turnover_cny": 20_000_000,
                    "fund_size_cny": 60_000_000,
                    "tracking_error": 0.002,
                }
            },
        }
    )
    stance = result["etf_microstructure_stance"]
    assert stance.pressure == "neutral"
    assert result["etf_microstructure_data_status"] == "insufficient"
    assert result["etf_microstructure_neutral_triggered"] is True
    assert result["etf_microstructure_data_dimensions_degraded"] == [
        "ETF 流动性 < 5000万",
        "ETF 规模 < 1亿",
    ]


def test_node_execution_ok_does_not_trigger_neutral() -> None:
    result = etf_microstructure_node(
        {
            "company_of_interest": "510300",
            "trade_date": "2026-08-01",
            "tier2_data": {
                "etf_microstructure": {
                    "avg_daily_turnover_cny": 300_000_000,
                    "fund_size_cny": 8_000_000_000,
                    "tracking_error": 0.002,
                }
            },
        }
    )
    assert result["etf_microstructure_data_status"] == "ok"
    assert result["etf_microstructure_neutral_triggered"] is False
    assert result["etf_microstructure_data_dimensions_degraded"] == []


def test_vote_aggregator_neutral_priority_for_etf_microstructure() -> None:
    report = ETFExecutionReport(
        etf_code="159999",
        data_status="insufficient",
        reasons=["ETF 流动性与规模均低于执行门槛"],
        data_dimensions_degraded=["ETF 流动性 < 5000万", "ETF 规模 < 1亿"],
    )
    result = aggregate_with_neutral_check(
        [
            {
                "agent": "etf_microstructure",
                "pressure": "neutral",
                "confidence": 0.0,
                "data_status": report.data_status,
                "data_dimensions_degraded": report.data_dimensions_degraded,
            }
        ],
        tier2_data={},
    )
    assert result["decision"] == "NEUTRAL"
    assert result["neutral_sources"] == ["etf_microstructure"]
    assert result["data_dimensions_degraded"] == [
        "ETF 流动性 < 5000万",
        "ETF 规模 < 1亿",
    ]


def test_fixture_is_valid_json() -> None:
    path = (
        Path(__file__).parent
        / "fixtures"
        / "roundtable_etf_microstructure_neutral.json"
    )
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["system_decision"]["decision"] == "NEUTRAL"
    assert data["system_decision"]["neutral_sources"] == ["etf_microstructure"]
