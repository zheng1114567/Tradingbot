"""Roundtable vote aggregation with NEUTRAL priority.

The function returns a stable dict because existing callers and fixtures store
JSON-shaped audit payloads. It accepts either dict-like stances or Pydantic
stance objects enriched with an ``agent`` field by the caller.
"""

from __future__ import annotations

from typing import Any

STANCE_SCORE = {"upgrade": 1.0, "neutral": 0.0, "downgrade": -1.0}
DEFAULT_WEIGHTS = {
    "hedger": 0.20,
    "hot_money": 0.20,  # legacy key for Hedger
    "policy": 0.15,
    "unlock": 0.15,
    "unlocks": 0.15,
    "risk": 0.05,
}


def _canonical_agent(agent: str) -> str:
    normalized = agent.strip().lower().replace(" ", "_").replace("-", "_")
    aliases = {
        "hedger_agent": "hedger",
        "hotmoney": "hot_money",
        "hot_money_specialist": "hot_money",
        "policy_specialist": "policy",
        "unlock_specialist": "unlock",
        "unlocks": "unlock",
        "risk_manager": "risk",
    }
    return aliases.get(normalized, normalized)


def _get(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def _pressure(item: Any) -> str:
    value = _get(item, "pressure", _get(item, "stance", "neutral"))
    if hasattr(value, "value"):
        value = value.value
    text = str(value or "neutral").lower()
    if text in {"推荐", "看多", "bullish", "positive"}:
        return "upgrade"
    if text in {"拒绝", "看空", "bearish", "negative", "veto"}:
        return "downgrade"
    return text if text in STANCE_SCORE else "neutral"


def _confidence(item: Any) -> float:
    try:
        return max(0.0, min(1.0, float(_get(item, "confidence", 1.0) or 0.0)))
    except (TypeError, ValueError):
        return 0.0


def _data_status_for(agent: str, item: Any, tier2_data: dict[str, Any]) -> str:
    explicit = _get(item, "data_status")
    if explicit:
        return str(explicit)
    block = tier2_data.get(agent) or {}
    if isinstance(block, dict) and block.get("data_status"):
        return str(block["data_status"])
    key = f"{agent}_data_status"
    if tier2_data.get(key):
        return str(tier2_data[key])
    return ""


def _degraded_for(agent: str, item: Any, tier2_data: dict[str, Any]) -> list[str]:
    explicit = _get(item, "data_dimensions_degraded")
    if isinstance(explicit, list):
        return [str(x) for x in explicit]
    block = tier2_data.get(agent) or {}
    if isinstance(block, dict) and isinstance(
        block.get("data_dimensions_degraded"), list
    ):
        return [str(x) for x in block["data_dimensions_degraded"]]
    key = f"{agent}_data_dimensions_degraded"
    value = tier2_data.get(key)
    return [str(x) for x in value] if isinstance(value, list) else []


def _pre_roundtable_report(tier2_data: dict[str, Any]) -> dict[str, Any]:
    report = tier2_data.get("pre_roundtable_evidence")
    return report if isinstance(report, dict) else {}


def _neutral_result(
    neutral_sources: list[str],
    data_dimensions_degraded: list[str],
) -> dict[str, Any]:
    return {
        "weighted_score": 0.0,
        "normalized_score": 0.0,
        "consensus_pct": 0.0,
        "decision": "NEUTRAL",
        "top_contributors": [],
        "veto_sources": [],
        "neutral_sources": neutral_sources,
        "data_dimensions_degraded": data_dimensions_degraded,
    }


def aggregate_with_neutral_check(
    stance_list: list[Any],
    tier2_data: dict[str, Any],
    *,
    weights: dict[str, float] | None = None,
    min_consensus_pct: float = 0.60,
) -> dict[str, Any]:
    """Aggregate four-seat roundtable stances.

    NOTE (2026-08-05, ADR-0013): 本函数已是生产路径的唯一 NEUTRAL 强制实现 —
    ``system_agent._apply_neutral_override`` 在 post-LLM override phase 委托到这里
    (ADR-0011 §决策 4 的 spec 变成 runtime)。聚合触发 (pre_roundtable_evidence
    data_status=insufficient) 与逐席触发 (stance=neutral ∧ data_status=insufficient)
    都在这里生效; 逐席路径待 Round 1 agent 写出带 agent/data_status 的 stance 后激活。

    NEUTRAL has priority when any evidence source reports
    ``data_status=insufficient``. Otherwise the weighted vote uses H/P/U/R
    weights summing to 0.55 and maps normalized scores >= +0.20 to
    RECOMMEND, <= -0.20 to REJECT, and the middle band to WATCH.
    """
    tier2_data = tier2_data or {}
    effective_weights = dict(DEFAULT_WEIGHTS)
    if weights:
        for key, value in weights.items():
            effective_weights[_canonical_agent(key)] = float(value)

    neutral_sources: list[str] = []
    data_dimensions_degraded: list[str] = []

    pre_report = _pre_roundtable_report(tier2_data)
    if pre_report.get("data_status") == "insufficient":
        neutral_sources.extend(str(x) for x in pre_report.get("neutral_sources", []))
        data_dimensions_degraded.extend(
            str(x) for x in pre_report.get("data_dimensions_degraded", [])
        )

    for item in stance_list:
        agent = _canonical_agent(str(_get(item, "agent", _get(item, "agent_key", ""))))
        pressure = _pressure(item)
        data_status = _data_status_for(agent, item, tier2_data)
        if pressure == "neutral" and data_status == "insufficient":
            source = agent or "unknown"
            if source not in neutral_sources:
                neutral_sources.append(source)
            data_dimensions_degraded.extend(_degraded_for(agent, item, tier2_data))

    if neutral_sources:
        return _neutral_result(neutral_sources, data_dimensions_degraded)

    weighted_score = 0.0
    top_contributors: list[dict[str, Any]] = []
    directional: list[str] = []
    veto_sources: list[dict[str, Any]] = []

    for item in stance_list:
        raw_agent = str(_get(item, "agent", _get(item, "agent_key", "")))
        agent = _canonical_agent(raw_agent)
        if not agent:
            continue
        weight = effective_weights.get(agent)
        if weight is None:
            continue
        pressure = _pressure(item)
        confidence = _confidence(item)
        contribution = weight * STANCE_SCORE[pressure] * confidence
        weighted_score += contribution
        if pressure != "neutral":
            directional.append(pressure)
        contributor = {
            "agent": agent,
            "pressure": pressure,
            "confidence": confidence,
            "weight": weight,
            "contribution": contribution,
            "reasoning": str(_get(item, "reasoning", "")),
        }
        top_contributors.append(contributor)
        if pressure == "downgrade" or str(_get(item, "veto", "")).upper().endswith(
            "VETO"
        ):
            veto_sources.append(contributor)

    total_weight = sum(
        effective_weights[key] for key in ("hedger", "policy", "unlock", "risk")
    )
    normalized_score = weighted_score / total_weight if total_weight else 0.0
    if directional:
        up = directional.count("upgrade")
        down = directional.count("downgrade")
        consensus_pct = max(up, down) / len(directional)
    else:
        consensus_pct = 0.0

    if normalized_score >= 0.20 and consensus_pct >= min_consensus_pct:
        decision = "RECOMMEND"
    elif normalized_score <= -0.20 and consensus_pct >= min_consensus_pct:
        decision = "REJECT"
    else:
        decision = "WATCH"

    top_contributors.sort(key=lambda row: abs(float(row["contribution"])), reverse=True)
    return {
        "weighted_score": weighted_score,
        "normalized_score": normalized_score,
        "consensus_pct": consensus_pct,
        "decision": decision,
        "top_contributors": top_contributors,
        "veto_sources": veto_sources,
        "neutral_sources": [],
        "data_dimensions_degraded": [],
    }


def _default_weights() -> dict[str, float]:
    """Return default H/P/U/R weights for tests and docs."""
    return {
        "hedger": 0.20,
        "policy": 0.15,
        "unlock": 0.15,
        "risk": 0.05,
    }
