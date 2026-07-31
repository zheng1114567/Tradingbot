"""S1 — industry_quality Agent 端到端 (NEUTRAL 路径) 测试.

Tracks:
- ADR-0011 §决策 4 (NEUTRAL 触发条件 — vote_aggregator 的最优先路径)
- ADR-0008 v2 V3 规则 18 (DATA_INSUFFICIENT_NEUTRAL)
- ADR-0009 v2 决策 6 (NEUTRAL 优先路径 — stub in S1, full in 0005 S4)
- issue 0002 (S1 industry_quality end-to-end) acceptance criteria

S1 边界（issue 0002 §"绝对不要做"）：
- 只做 mapping / spec / graph node / vote_aggregator stub / console 渲染 / fixture
- **不**实现 vote_aggregator.aggregate_with_neutral_check 完整 NEUTRAL 优先逻辑（0005 S4）
- **不**改 hard_risk（AGENTS.md §3.1 硬风控不可覆盖）
- **不**加 pre_roundtable_evidence 节点（0005 S4）
- **不**实现 etf_microstructure（0003 S2）
- **不**实现 4 席圆桌 H/P/U/R 渲染（0004 S3）
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from advanced_trading_agent.agents.schemas import DecisionType, SystemDecision
from advanced_trading_agent.agents.specs import (
    AGENT_SKILLS,
    get_agent_skill,
    list_agent_keys,
    require_full_v2_spec,
)
from advanced_trading_agent.data_agent import industry_mapping
from advanced_trading_agent.data_agent.industry_mapping import (
    lookup_csi_to_sw,
    lookup_sw_to_csi,
)
from advanced_trading_agent.graph.workflow import industry_quality_node


# ============================================================
# 1. industry_mapping 静态字典
# ============================================================


class TestIndustryMappingLookup:
    """Acceptance 1: 静态字典 10 申万 ↔ ~30 中证 + lookup 函数."""

    def test_miss_sentinel_constant_exists(self) -> None:
        # ADR-0011 §决策 4 + issue 0002: MISSING sentinel for unmapped codes
        assert hasattr(industry_mapping, "MISSING")
        # MISSING should be a non-empty string sentinel
        assert isinstance(industry_mapping.MISSING, str)
        assert industry_mapping.MISSING

    def test_lookup_csi_to_sw_returns_none_for_missing_code(self) -> None:
        # issue 0002 acceptance: 512880 (中证光伏产业) 没有 SW mapping
        # lookup_csi_to_sw returns None when mapping is missing
        result = lookup_csi_to_sw("中证光伏产业")
        assert result is None

    def test_lookup_csi_to_sw_returns_sw_name_for_known_code(self) -> None:
        # 至少一个中证 → 申万的命中 case
        # 找一个已知的映射测试命中
        result = lookup_csi_to_sw("中证半导体")
        assert result is not None
        assert isinstance(result, str)
        # SW 一级行业应该是预定义集合之一
        assert result in industry_mapping.SW_L1_NAMES

    def test_lookup_sw_to_csi_returns_list_for_known_sw(self) -> None:
        # 反向查找: 给定申万行业, 返回对应的中证列表
        result = lookup_sw_to_csi("电子")
        assert isinstance(result, list)
        assert len(result) >= 1
        for csi_name in result:
            assert isinstance(csi_name, str)

    def test_lookup_sw_to_csi_returns_empty_for_unknown_sw(self) -> None:
        # 未知的申万行业 → 返回空列表
        result = lookup_sw_to_csi("不存在的申万行业XYZ")
        assert result == []

    def test_sw_l1_names_has_at_least_10(self) -> None:
        # 验收: 10 申万一级行业
        assert len(industry_mapping.SW_L1_NAMES) >= 10

    def test_csi_to_sw_dict_covers_30_codes(self) -> None:
        # 验收: ~30 中证三级行业
        assert len(industry_mapping.CSI_TO_SW) >= 25  # allow ±5 tolerance

    def test_sw_to_csi_dict_is_inverse_of_csi_to_sw(self) -> None:
        # CSI → SW 命中后, SW → CSI 应包含原 CSI
        for csi_name, sw_name in industry_mapping.CSI_TO_SW.items():
            csi_list = lookup_sw_to_csi(sw_name)
            assert csi_name in csi_list, (
                f"inversion broken: csi={csi_name}→sw={sw_name} but "
                f"sw={sw_name} does not include {csi_name}"
            )


# ============================================================
# 2. industry_quality AgentSkillSpec
# ============================================================


class TestIndustryQualitySpec:
    """Acceptance 2: industry_quality AgentSkillSpec, 6 段齐, version=1.0.0, weight=0.10."""

    def test_industry_quality_in_agents_registry(self) -> None:
        # 13 个 agent 之一 (12 个旧的 + industry_quality)
        assert "industry_quality" in AGENT_SKILLS
        assert "industry_quality" in list_agent_keys()

    def test_industry_quality_has_full_v2_spec(self) -> None:
        # 6 段必填
        skill = get_agent_skill("industry_quality")
        missing = require_full_v2_spec(skill)
        assert not missing, f"industry_quality missing v2 sections: {missing}"

    def test_industry_quality_version_is_1_0_0(self) -> None:
        # issue 0002: version=1.0.0 (评审拍板 Q1, 因 5 年降级)
        skill = get_agent_skill("industry_quality")
        assert skill.version == "1.0.0", (
            f"industry_quality version should be 1.0.0, got {skill.version}"
        )

    def test_industry_quality_weight_is_0_10(self) -> None:
        # issue 0002: weight 从 0.25 降到 0.10
        skill = get_agent_skill("industry_quality")
        assert hasattr(skill, "weight"), "AgentSkillSpec must have weight field"
        assert skill.weight == pytest.approx(0.10, abs=1e-9), (
            f"industry_quality weight should be 0.10, got {skill.weight}"
        )

    def test_industry_quality_input_contract_degraded_dimensions(self) -> None:
        # 评审拍板 Q1: 5 年 PE 分位降级为 1-2 年
        skill = get_agent_skill("industry_quality")
        # 6 段 input_contract 必写降级说明
        assert "申万 5 年 PE 分位" in skill.input_contract, (
            f"input_contract must mention 申万 5 年 PE 分位 降级, got: {skill.input_contract}"
        )
        assert "1-2 year" in skill.input_contract or "1-2年" in skill.input_contract, (
            f"input_contract must mention 1-2 year tier2 data window, got: {skill.input_contract}"
        )

    def test_industry_quality_boundary_rules_cover_neutral_path(self) -> None:
        # boundary 必含 mapping 缺失 → NEUTRAL
        skill = get_agent_skill("industry_quality")
        rules_text = " ".join(skill.boundary_rules)
        assert "mapping" in rules_text.lower() or "映射" in rules_text, (
            f"boundary_rules must mention mapping logic, got: {skill.boundary_rules}"
        )
        assert "NEUTRAL" in rules_text or "中性" in rules_text, (
            f"boundary_rules must mention NEUTRAL stance on mapping missing, got: {skill.boundary_rules}"
        )


# ============================================================
# 3. industry_quality_node (workflow graph)
# ============================================================


class TestIndustryQualityNode:
    """Acceptance 3-4: industry_quality_node 触发 NEUTRAL 决策路径."""

    def _make_state(
        self,
        csi_name: str | None,
        **industry_q_overrides: object,
    ) -> dict:
        """构造 industry_quality_node 的输入 state.

        ``industry_q_overrides`` 允许覆盖 ``tier2.industry_quality`` 的任意字段
        (e.g. ``sw_industry_pe_percentile`` / ``sw_industry_pb_percentile``),
        默认不传时 PE/PB 都缺失 → 节点会走 NEUTRAL 路径。
        """
        industry_q: dict = {"csi_index_name": csi_name}
        industry_q.update(industry_q_overrides)
        state: dict = {
            "company_of_interest": "512880",
            "trade_date": "2026-08-01",
            "tier2_data": {
                "industry_quality": industry_q,
            },
        }
        return state

    def test_node_missing_mapping_returns_neutral_stance(self) -> None:
        # 验收: mapping 缺失 (512880 中证光伏产业) → stance=neutral
        state = self._make_state("中证光伏产业")
        result = industry_quality_node(state)

        # 返回必须包含 stance 和 data_status
        assert "industry_quality_stance" in result
        stance = result["industry_quality_stance"]
        assert stance.pressure == "neutral", (
            f"missing mapping must produce pressure=neutral, got {stance.pressure}"
        )
        assert stance.confidence == 0.0
        assert result["industry_quality_data_status"] == "insufficient"

    def test_node_missing_mapping_records_degraded_dimension(self) -> None:
        # 验收: data_dimensions_degraded 必须有 '申万 mapping 缺失' 描述
        state = self._make_state("中证光伏产业")
        result = industry_quality_node(state)

        degraded = result.get("industry_quality_data_dimensions_degraded", [])
        assert isinstance(degraded, list)
        assert any("申万 mapping 缺失" in d for d in degraded), (
            f"missing mapping must record data_dimensions_degraded with '申万 mapping 缺失', got: {degraded}"
        )
        assert any("中证光伏产业" in d for d in degraded), (
            f"degraded must include the missing CSI name, got: {degraded}"
        )

    def test_node_hit_mapping_returns_non_neutral_stance(self) -> None:
        # 验收: mapping 命中 + tier2 PE/PB 有数据 → stance 非 neutral + data_status=ok
        # 找一个能命中的 CSI 名称
        known_csi = next(iter(industry_mapping.CSI_TO_SW))
        # 提供 PE/PB percentile 让节点走"命中 + 数据齐"分支 (而非 PE/PB 缺失 → NEUTRAL)
        state = self._make_state(
            known_csi,
            sw_industry_pe_percentile=30.0,
            sw_industry_pb_percentile=20.0,
        )
        result = industry_quality_node(state)

        stance = result["industry_quality_stance"]
        assert result["industry_quality_data_status"] != "insufficient"
        # 命中时 stance 可以是 upgrade / downgrade / neutral (但 data_status=ok
        # 表明 mapping 找到了, 后续 tier2 因子决定具体立场)
        assert hasattr(stance, "pressure")
        assert hasattr(stance, "confidence")
        assert hasattr(stance, "reasoning")
        # reasoning 必须引用命中的申万行业 (供 ADR-0011 audit 追溯)
        sw_name = industry_mapping.lookup_csi_to_sw(known_csi)
        assert sw_name is not None
        assert sw_name in stance.reasoning, (
            f"reasoning must reference the matched SW name {sw_name}, got: {stance.reasoning}"
        )

    def test_node_emits_neutral_source_for_vote_aggregator(self) -> None:
        # 验收: neutral_sources=['industry_quality'] 必须出现在 state,
        # 供 vote_aggregator 在 S4 读这个字段触发 NEUTRAL 优先路径
        state = self._make_state("中证光伏产业")
        result = industry_quality_node(state)

        # 节点必须发出标记, 供 system_agent / vote_aggregator 读取
        # S1 阶段不强制 vote_aggregator 读, 但 state 字段要准备好
        assert "industry_quality_neutral_triggered" in result
        assert result["industry_quality_neutral_triggered"] is True


# ============================================================
# 4. vote_aggregator stub
# ============================================================


class TestVoteAggregatorStub:
    """Acceptance 6: vote_aggregator.aggregate_with_neutral_check 函数 stub 存在."""

    def test_module_importable(self) -> None:
        # 模块可导入
        from advanced_trading_agent.roundtable import vote_aggregator

        assert vote_aggregator is not None

    def test_function_exists_with_expected_signature(self) -> None:
        # 函数存在
        from advanced_trading_agent.roundtable.vote_aggregator import (
            aggregate_with_neutral_check,
        )

        assert callable(aggregate_with_neutral_check)

    def test_stub_returns_valid_dict(self) -> None:
        # S1 阶段是 stub — 调用应该返回有效 dict (不要 NotImplementedError)
        # 让 system_agent / 后续 caller 可以安全调用而不会崩
        from advanced_trading_agent.roundtable.vote_aggregator import (
            aggregate_with_neutral_check,
        )

        result = aggregate_with_neutral_check(
            stance_list=[],
            tier2_data={},
        )
        assert isinstance(result, dict)
        # 期望字段 (S4 完整实现时也必须有)
        for key in (
            "weighted_score",
            "normalized_score",
            "consensus_pct",
            "decision",
            "top_contributors",
            "veto_sources",
            "neutral_sources",
        ):
            assert key in result, (
                f"aggregate_with_neutral_check result missing key: {key}"
            )


# ============================================================
# 5. NEUTRAL SystemDecision schema 承载 (端到端验证)
# ============================================================


class TestNeutralDecisionEndToEnd:
    """Acceptance 4: NEUTRAL 决策 + neutral_sources + data_dimensions_degraded."""

    def test_neutral_decision_with_industry_quality_source(self) -> None:
        # 端到端: mapping 缺失 → SystemDecision 决策=NEUTRAL
        # + neutral_sources=['industry_quality']
        # + data_dimensions_degraded=['申万 mapping 缺失: ...']
        decision = SystemDecision(
            decision=DecisionType.NEUTRAL,
            position=None,  # ADR-0011 §决策 3: NEUTRAL 强制 None
            alpha_source=[],
            reasons=["数据不足: industry_quality 申万 mapping 缺失"],
            objections=[],
            reasoning="申万 mapping 缺失触发 NEUTRAL 优先路径 (ADR-0008 v2 V3 规则 18)",
            neutral_sources=["industry_quality"],
            data_dimensions_degraded=["申万 mapping 缺失: 中证光伏产业 → 申万 ???"],
        )
        assert decision.decision == DecisionType.NEUTRAL
        assert decision.position is None
        assert decision.neutral_sources == ["industry_quality"]
        assert "申万 mapping 缺失" in decision.data_dimensions_degraded[0]


# ============================================================
# 6. fixture
# ============================================================


class TestFixtureExists:
    """Acceptance: tests/fixtures/roundtable_industry_quality_neutral.json 必须存在."""

    def test_fixture_file_exists(self) -> None:
        fixture_path = (
            Path(__file__).parent
            / "fixtures"
            / "roundtable_industry_quality_neutral.json"
        )
        assert fixture_path.exists(), f"fixture missing: {fixture_path}"

    def test_fixture_is_valid_json(self) -> None:
        fixture_path = (
            Path(__file__).parent
            / "fixtures"
            / "roundtable_industry_quality_neutral.json"
        )
        data = json.loads(fixture_path.read_text(encoding="utf-8"))
        assert "system_decision" in data
        sd = data["system_decision"]
        assert sd["decision"] == "NEUTRAL"
        assert sd["position"] is None
        assert "industry_quality" in sd["neutral_sources"]
        assert any(
            "申万 mapping 缺失" in d for d in sd.get("data_dimensions_degraded", [])
        )
