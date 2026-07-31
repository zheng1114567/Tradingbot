"""S3-A vote aggregation tests for the H/P/U/R roundtable."""

from __future__ import annotations

import pytest

from advanced_trading_agent.roundtable.vote_aggregator import (
    _default_weights,
    aggregate_with_neutral_check,
)


def _stance(agent: str, pressure: str, confidence: float = 1.0) -> dict[str, object]:
    return {
        "agent": agent,
        "pressure": pressure,
        "confidence": confidence,
        "reasoning": f"{agent} {pressure}",
    }


def test_default_weights_sum_to_0_55() -> None:
    assert sum(_default_weights().values()) == pytest.approx(0.55)


def test_four_seats_unanimous_upgrade_recommends() -> None:
    result = aggregate_with_neutral_check(
        [
            _stance("hedger", "upgrade"),
            _stance("policy", "upgrade"),
            _stance("unlock", "upgrade"),
            _stance("risk", "upgrade"),
        ],
        tier2_data={},
    )

    assert result["decision"] == "RECOMMEND"
    assert result["weighted_score"] == pytest.approx(0.55)
    assert result["normalized_score"] == pytest.approx(1.0)
    assert result["consensus_pct"] == pytest.approx(1.0)


def test_four_seats_unanimous_downgrade_rejects() -> None:
    result = aggregate_with_neutral_check(
        [
            _stance("hedger", "downgrade"),
            _stance("policy", "downgrade"),
            _stance("unlock", "downgrade"),
            _stance("risk", "downgrade"),
        ],
        tier2_data={},
    )

    assert result["decision"] == "REJECT"
    assert result["weighted_score"] == pytest.approx(-0.55)
    assert result["normalized_score"] == pytest.approx(-1.0)


def test_four_seat_divergence_stays_watch() -> None:
    result = aggregate_with_neutral_check(
        [
            _stance("hedger", "upgrade"),
            _stance("policy", "downgrade"),
            _stance("unlock", "upgrade"),
            _stance("risk", "downgrade"),
        ],
        tier2_data={},
    )

    assert result["decision"] == "WATCH"
    assert result["consensus_pct"] == pytest.approx(0.5)


def test_neutral_insufficient_priority_skips_weighted_vote() -> None:
    result = aggregate_with_neutral_check(
        [
            _stance("hedger", "upgrade"),
            {
                "agent": "industry_quality",
                "pressure": "neutral",
                "confidence": 0.0,
                "data_status": "insufficient",
                "data_dimensions_degraded": ["申万 mapping 缺失"],
            },
        ],
        tier2_data={},
    )

    assert result["decision"] == "NEUTRAL"
    assert result["weighted_score"] == 0.0
    assert result["neutral_sources"] == ["industry_quality"]
    assert result["data_dimensions_degraded"] == ["申万 mapping 缺失"]


def test_pre_roundtable_evidence_insufficient_has_neutral_priority() -> None:
    result = aggregate_with_neutral_check(
        [_stance("hedger", "upgrade"), _stance("policy", "upgrade")],
        tier2_data={
            "pre_roundtable_evidence": {
                "data_status": "insufficient",
                "neutral_sources": ["etf_microstructure"],
                "data_dimensions_degraded": ["ETF 流动性 < 5000万"],
            }
        },
    )

    assert result["decision"] == "NEUTRAL"
    assert result["neutral_sources"] == ["etf_microstructure"]
