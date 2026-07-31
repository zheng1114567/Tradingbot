"""
P0 prefactor — NEUTRAL 4-state decision path

Tracks:
- ADR-0011 §决策 1 (DecisionType 4 态) + §决策 2 (_DECISION_RANK) + §决策 3 (SystemDecision 字段)
- ADR-0008 v2 V3 规则 18-20（数据不足 NEUTRAL / CONSENSUS 排除 / 归因跳过）
- ADR-0009 v2 决策 6（NEUTRAL 优先路径 — 仅 schema 准备，不实现聚合函数）
- issue 0001 acceptance criteria 1-4

P0 边界（issue 0001 §"绝对不要做"）：
- 只动 schema / spec / config，**不**写 vote_aggregator.aggregate_with_neutral_check
- **不**碰 business 路径（system_agent._apply_*_override 不改造）
- **不**改 hard_risk
"""

from __future__ import annotations

from advanced_trading_agent.agents.schemas import DecisionType, SystemDecision
from advanced_trading_agent.agents.system_agent import _DECISION_RANK
from advanced_trading_agent.config import get_config


class TestNeutralRankAndFields:
    """Acceptance 1-3: 4 态 + rank 顺序 + 字段存在。"""

    def test_decision_type_has_four_states(self) -> None:
        members = {m.name for m in DecisionType}
        assert members == {"RECOMMEND", "NEUTRAL", "WATCH", "REJECT"}, (
            f"DecisionType must be 4 states, got {members}"
        )

    def test_decision_rank_order(self) -> None:
        # ADR-0011 §决策 2: RECOMMEND > NEUTRAL > WATCH > REJECT
        assert _DECISION_RANK[DecisionType.RECOMMEND] == 3
        assert _DECISION_RANK[DecisionType.NEUTRAL] == 2
        assert _DECISION_RANK[DecisionType.WATCH] == 1
        assert _DECISION_RANK[DecisionType.REJECT] == 0

    def test_decision_rank_is_strictly_ordered(self) -> None:
        # 中间无空隙 + 全枚举都被映射
        ranks = sorted(_DECISION_RANK.values())
        assert ranks == [0, 1, 2, 3]
        assert set(_DECISION_RANK.keys()) == set(DecisionType)

    def test_system_decision_has_neutral_sources_field(self) -> None:
        # ADR-0011 §决策 3: neutral_sources 字段存在, default_factory=list
        # 跨实例必须各自 list（不能共享一个全局 list）
        d1 = SystemDecision(
            decision=DecisionType.NEUTRAL,
            position=None,
            alpha_source=[],
            reasons=["数据不足"],
            objections=[],
            reasoning="mock",
        )
        d2 = SystemDecision(
            decision=DecisionType.NEUTRAL,
            position=None,
            alpha_source=[],
            reasons=["数据不足"],
            objections=[],
            reasoning="mock",
        )
        assert d1.neutral_sources == []
        assert d2.neutral_sources == []
        assert d1.neutral_sources is not d2.neutral_sources
        d1.neutral_sources.append("industry_quality")
        assert d2.neutral_sources == []  # d1 写入不污染 d2

    def test_system_decision_has_data_dimensions_degraded_field(self) -> None:
        d = SystemDecision(
            decision=DecisionType.NEUTRAL,
            position=None,
            alpha_source=[],
            reasons=["数据不足"],
            objections=[],
            reasoning="mock",
        )
        assert d.data_dimensions_degraded == []
        assert isinstance(d.data_dimensions_degraded, list)

    def test_neutral_sources_collect_agent_keys(self) -> None:
        # Schema 应能承载 ADR-0008 V3 规则 18 列出的 Agent key
        d = SystemDecision(
            decision=DecisionType.NEUTRAL,
            position=None,
            alpha_source=[],
            reasons=["数据不足"],
            objections=[],
            reasoning="mock",
            neutral_sources=["industry_quality", "policy"],
            data_dimensions_degraded=["申万 5 年 PE 分位", "policy 政策原文"],
        )
        assert d.neutral_sources == ["industry_quality", "policy"]
        assert d.data_dimensions_degraded == [
            "申万 5 年 PE 分位",
            "policy 政策原文",
        ]


class TestPositionNoneOnNeutral:
    """Acceptance: NEUTRAL 决策时 position=None (P0 schema 行为约束)。

    P0 边界：只验证 schema **能够**承载 position=None，不实现强制逻辑。
    强制逻辑属于 0005 S4（vote_aggregator + memory_agent 联动）的工作。
    """

    def test_neutral_decision_carries_position_none(self) -> None:
        d = SystemDecision(
            decision=DecisionType.NEUTRAL,
            position=None,  # ADR-0011 §决策 3 v2 修订: NEUTRAL 时强制 None
            alpha_source=[],
            reasons=["数据不足"],
            objections=[],
            reasoning="mock",
            neutral_sources=["industry_quality"],
        )
        assert d.decision == DecisionType.NEUTRAL
        assert d.position is None

    def test_recommend_decision_default_position_is_none(self) -> None:
        # 保留 retro-compat：未显式传 position 时默认 None
        d = SystemDecision(
            decision=DecisionType.RECOMMEND,
            alpha_source=["因子"],
            reasons=["测试"],
            objections=[],
            reasoning="mock",
        )
        assert d.position is None


class TestConfigNeutralFlags:
    """Acceptance 4: config.py 三个 NEUTRAL 开关可读。"""

    def test_roundtable_neutral_priority_is_true(self) -> None:
        cfg = get_config()
        assert cfg["roundtable_config"]["roundtable_neutral_priority"] is True

    def test_neutral_skip_attribution_is_true(self) -> None:
        cfg = get_config()
        assert cfg["roundtable_config"]["neutral_skip_attribution"] is True

    def test_decision_rubric_neutral_floor_is_zero(self) -> None:
        cfg = get_config()
        # rubric_thresholds 现有命名 — neutral_floor=0
        assert cfg["strategy_rules"]["rubric_thresholds"]["neutral_floor"] == 0
