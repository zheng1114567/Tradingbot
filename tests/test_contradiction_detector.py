"""S3-B contradiction detector tests for the H/P/U/R 6-pattern set."""

from __future__ import annotations

from advanced_trading_agent.roundtable.contradiction_detector import (
    PATTERNS,
    ContradictionDetector,
)


def _stance(agent: str, pressure: str, confidence: float = 1.0) -> dict[str, object]:
    return {
        "agent": agent,
        "pressure": pressure,
        "confidence": confidence,
        "reasoning": f"{agent} {pressure}",
    }


def _ids(records: list[object]) -> set[str]:
    return {getattr(record, "id") for record in records}


def test_pattern_catalog_is_six_hpur_patterns() -> None:
    assert [pattern["id"] for pattern in PATTERNS] == [
        "p1_hedger_policy_extreme",
        "p2_policy_unlocks_divergence",
        "p3_unlocks_risk_divergence",
        "p4_hedger_risk_divergence",
        "p5_liquidity_valuation",
        "p6_time_horizon_mismatch",
    ]


def test_p1_hedger_policy_extreme_opposition() -> None:
    records = ContradictionDetector().detect(
        roundtable_stances=[
            _stance("hedger", "upgrade", 0.8),
            _stance("policy", "downgrade", 0.7),
        ],
    )
    assert "p1_hedger_policy_extreme" in _ids(records)


def test_p2_policy_unlocks_divergence() -> None:
    records = ContradictionDetector().detect(
        roundtable_stances=[
            _stance("policy", "upgrade", 0.6),
            _stance("unlock", "downgrade", 0.6),
        ],
    )
    assert "p2_policy_unlocks_divergence" in _ids(records)


def test_p3_unlocks_risk_divergence() -> None:
    records = ContradictionDetector().detect(
        roundtable_stances=[
            _stance("unlock", "upgrade", 0.6),
            _stance("risk", "downgrade", 0.6),
        ],
    )
    assert "p3_unlocks_risk_divergence" in _ids(records)


def test_p4_hedger_risk_divergence() -> None:
    records = ContradictionDetector().detect(
        roundtable_stances=[
            _stance("hedger", "upgrade", 0.6),
            _stance("risk", "downgrade", 0.6),
        ],
    )
    assert "p4_hedger_risk_divergence" in _ids(records)


def test_p5_liquidity_valuation_divergence() -> None:
    records = ContradictionDetector().detect(
        tier2_data={
            "liquidity": {"status": "weak"},
            "valuation": {"status": "high"},
        },
    )
    assert "p5_liquidity_valuation" in _ids(records)


def test_p6_time_horizon_mismatch() -> None:
    records = ContradictionDetector().detect(
        tier2_data={
            "time_horizon": {
                "short_term": "upgrade",
                "medium_term": "downgrade",
            }
        },
    )
    assert "p6_time_horizon_mismatch" in _ids(records)
