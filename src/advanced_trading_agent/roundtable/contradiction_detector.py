"""Deterministic contradiction detector for the 4-seat H/P/U/R roundtable.

Round 2 revision issue 0004 replaces the old 8 Market/Event/Analysis/Backtest
patterns with 6 H/P/U/R patterns. The public ``detect`` method keeps the old
keyword parameters so ``system_agent`` can continue to call it while the graph
is migrated to explicit roundtable stances.
"""

from __future__ import annotations

from typing import Any

from .schemas import ContradictionRecord


PATTERNS: tuple[dict[str, Any], ...] = (
    {
        "id": "p1_hedger_policy_extreme",
        "description": "Hedger vs Policy 极端反向",
        "agents": ["Hedger", "Policy"],
        "severity": "high",
    },
    {
        "id": "p2_policy_unlocks_divergence",
        "description": "Policy vs Unlocks 政策与资金背离",
        "agents": ["Policy", "Unlocks"],
        "severity": "medium",
    },
    {
        "id": "p3_unlocks_risk_divergence",
        "description": "Unlocks vs Risk 资金与风险背离",
        "agents": ["Unlocks", "Risk"],
        "severity": "high",
    },
    {
        "id": "p4_hedger_risk_divergence",
        "description": "Hedger vs Risk 对冲与风险背离",
        "agents": ["Hedger", "Risk"],
        "severity": "high",
    },
    {
        "id": "p5_liquidity_valuation",
        "description": "流动性 vs 估值背离",
        "agents": ["Liquidity", "Valuation"],
        "severity": "medium",
    },
    {
        "id": "p6_time_horizon_mismatch",
        "description": "短期 vs 中期时序错位",
        "agents": ["ShortTerm", "MediumTerm"],
        "severity": "medium",
    },
)


def _get(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def _canonical_agent(agent: str) -> str:
    text = agent.strip().lower().replace(" ", "_").replace("-", "_")
    aliases = {
        "hedger_agent": "hedger",
        "hotmoney": "hedger",
        "hot_money": "hedger",
        "hot_money_specialist": "hedger",
        "policy_specialist": "policy",
        "unlock": "unlocks",
        "unlock_specialist": "unlocks",
        "risk_manager": "risk",
    }
    return aliases.get(text, text)


def _pressure(item: Any) -> str:
    value = _get(item, "pressure", _get(item, "stance", "neutral"))
    if hasattr(value, "value"):
        value = value.value
    text = str(value or "neutral").lower()
    if text in {"推荐", "看多", "bullish", "positive", "long"}:
        return "upgrade"
    if text in {"拒绝", "看空", "bearish", "negative", "short", "veto"}:
        return "downgrade"
    return text if text in {"upgrade", "neutral", "downgrade"} else "neutral"


def _confidence(item: Any) -> float:
    try:
        return max(0.0, min(1.0, float(_get(item, "confidence", 1.0) or 0.0)))
    except (TypeError, ValueError):
        return 0.0


def _stance_map(stances: list[Any] | None) -> dict[str, Any]:
    mapped: dict[str, Any] = {}
    for stance in stances or []:
        agent = _canonical_agent(
            str(_get(stance, "agent", _get(stance, "agent_key", "")))
        )
        if agent:
            mapped[agent] = stance
    return mapped


def _opposed(a: Any | None, b: Any | None, *, min_confidence: float = 0.0) -> bool:
    if a is None or b is None:
        return False
    pa = _pressure(a)
    pb = _pressure(b)
    if "neutral" in {pa, pb}:
        return False
    return (
        pa != pb
        and _confidence(a) >= min_confidence
        and _confidence(b) >= min_confidence
    )


def _record(pattern_id: str, detail: str = "") -> ContradictionRecord:
    pattern = next(p for p in PATTERNS if p["id"] == pattern_id)
    description = pattern["description"]
    if detail:
        description = f"{description}: {detail}"
    agents = [str(x) for x in pattern["agents"]]
    return ContradictionRecord(
        id=str(pattern["id"]),
        description=description,
        agents_involved=agents,
        detection_method="pattern",
        severity=str(pattern["severity"]),  # type: ignore[arg-type]
        evidence_pair=(f"ev_{agents[0].lower()}", f"ev_{agents[1].lower()}"),
    )


def _tier2_text(tier2_data: dict[str, Any], *paths: str) -> str:
    values: list[str] = []
    for path in paths:
        current: Any = tier2_data
        for part in path.split("."):
            if not isinstance(current, dict):
                current = None
                break
            current = current.get(part)
        if current is not None:
            values.append(str(current))
    return " ".join(values).lower()


class ContradictionDetector:
    """Detect the 6 accepted H/P/U/R contradiction patterns."""

    def detect(
        self,
        market_rpt: Any | None = None,
        event_rpt: Any | None = None,
        analysis_rpt: Any | None = None,
        backtest_rpt: Any | None = None,
        memory_recall: Any | None = None,
        llm: Any | None = None,
        roundtable_stances: list[Any] | None = None,
        tier2_data: dict[str, Any] | None = None,
    ) -> list[ContradictionRecord]:
        """Run deterministic pattern matching.

        The legacy report arguments are accepted for compatibility. New code
        should pass ``roundtable_stances`` and ``tier2_data``.
        """
        del analysis_rpt, backtest_rpt, memory_recall, llm

        records: list[ContradictionRecord] = []
        stances = _stance_map(roundtable_stances)
        tier2 = tier2_data or {}

        self._check_p1(stances, records)
        self._check_p2(stances, records)
        self._check_p3(stances, records)
        self._check_p4(stances, records)
        self._check_p5(tier2, market_rpt, event_rpt, records)
        self._check_p6(tier2, records)
        return records

    def _check_p1(
        self, stances: dict[str, Any], records: list[ContradictionRecord]
    ) -> None:
        if _opposed(stances.get("hedger"), stances.get("policy"), min_confidence=0.5):
            records.append(_record("p1_hedger_policy_extreme"))

    def _check_p2(
        self, stances: dict[str, Any], records: list[ContradictionRecord]
    ) -> None:
        if _opposed(stances.get("policy"), stances.get("unlocks")):
            records.append(_record("p2_policy_unlocks_divergence"))

    def _check_p3(
        self, stances: dict[str, Any], records: list[ContradictionRecord]
    ) -> None:
        if _opposed(stances.get("unlocks"), stances.get("risk")):
            records.append(_record("p3_unlocks_risk_divergence"))

    def _check_p4(
        self, stances: dict[str, Any], records: list[ContradictionRecord]
    ) -> None:
        if _opposed(stances.get("hedger"), stances.get("risk")):
            records.append(_record("p4_hedger_risk_divergence"))

    def _check_p5(
        self,
        tier2_data: dict[str, Any],
        market_rpt: Any | None,
        event_rpt: Any | None,
        records: list[ContradictionRecord],
    ) -> None:
        liquidity_text = _tier2_text(
            tier2_data,
            "liquidity.status",
            "liquidity.signal",
            "liquidity_pressure",
            "capital_flow.status",
        )
        valuation_text = _tier2_text(
            tier2_data,
            "valuation.status",
            "valuation.signal",
            "valuation_pressure",
        )
        weak_liquidity = any(
            x in liquidity_text for x in ("weak", "low", "不足", "背离")
        )
        expensive = any(
            x in valuation_text for x in ("expensive", "high", "高估", "高位")
        )

        if not weak_liquidity and market_rpt is not None:
            capital = str(getattr(market_rpt, "capital_confirmation", ""))
            weak_liquidity = capital in {"资金背离", "资金不足"}
        if not expensive and event_rpt is not None:
            # Compatibility bridge for existing system_agent tests: a bullish
            # event under weak capital conditions is treated as the same P5
            # liquidity-vs-valuation contradiction family.
            expensive = str(getattr(event_rpt, "direction", "")) == "利好"

        if weak_liquidity and expensive:
            records.append(_record("p5_liquidity_valuation"))

    def _check_p6(
        self, tier2_data: dict[str, Any], records: list[ContradictionRecord]
    ) -> None:
        short_term = _tier2_text(
            tier2_data,
            "time_horizon.short_term",
            "time_horizon.short_term_pressure",
            "short_term_pressure",
        )
        medium_term = _tier2_text(
            tier2_data,
            "time_horizon.medium_term",
            "time_horizon.medium_term_pressure",
            "medium_term_pressure",
        )
        short_up = any(x in short_term for x in ("upgrade", "bullish", "看多", "短多"))
        short_down = any(
            x in short_term for x in ("downgrade", "bearish", "看空", "短空")
        )
        medium_up = any(
            x in medium_term for x in ("upgrade", "bullish", "看多", "中多")
        )
        medium_down = any(
            x in medium_term for x in ("downgrade", "bearish", "看空", "中空")
        )
        if (short_up and medium_down) or (short_down and medium_up):
            records.append(_record("p6_time_horizon_mismatch"))
