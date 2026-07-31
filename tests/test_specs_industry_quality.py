"""S1-A — industry_quality AgentSkillSpec 完整性单测.

Tracks:
- issue 0002 S1 (industry_quality end-to-end) acceptance 2
  ("agents/specs.py 有 industry_quality AgentSkillSpec, 6 段齐, version=1.0.0, weight=0.10")
- AGENTS.md §3.3 (Agent 必须有 spec — 6 段必填)
- Q1 拍板 (评审报告): 5 年 PE 分位降级为 1-2 年分位 → weight 0.25 → 0.10

S1-A scope（issue 0002 §"绝对不要做" + 本任务 §范围）：
- 只测 industry_quality 这一条 spec 的存在性 / 6 段完整性 / version + weight / 降级说明
- 不测其他 12 个 agent (那是 specs 通用测试的范围)
- 不测 industry_quality_node / vote_aggregator (那些在 test_industry_quality_node.py 里)

不回滚成本:
- 删这个文件即可, 不影响 specs.py
"""

from __future__ import annotations

import pytest

from advanced_trading_agent.agents.specs import (
    AGENT_SKILLS,
    get_agent_skill,
    require_full_v2_spec,
)


# ============================================================
# 1. spec 存在性 (issue 0002 acceptance 2: registry 里有 industry_quality)
# ============================================================


class TestIndustryQualitySpecExists:
    """Acceptance: industry_quality 在 specs registry 里能找到."""

    def test_industry_quality_spec_exists(self) -> None:
        # 验收: 在 AGENT_SKILLS dict 里有 industry_quality
        assert "industry_quality" in AGENT_SKILLS, (
            f"industry_quality must be in AGENT_SKILLS, got keys: {list(AGENT_SKILLS.keys())}"
        )
        # get_agent_skill 不抛 KeyError
        skill = get_agent_skill("industry_quality")
        assert skill.key == "industry_quality"
        assert skill.display_name  # 非空


# ============================================================
# 2. 6 段完整性 (AGENTS.md §3.3 + issue 0002 acceptance 2)
# ============================================================


class TestIndustryQualitySpecSixSections:
    """Acceptance: 6 段必填 (role / input / output / boundary / failure / reject) 都有."""

    def test_industry_quality_spec_six_sections(self) -> None:
        skill = get_agent_skill("industry_quality")
        # require_full_v2_spec 返回缺失段列表, 空 = 完整
        missing = require_full_v2_spec(skill)
        assert not missing, (
            f"industry_quality must have all 6 v2 sections, missing: {missing}"
        )

        # 显式断言 6 段都不为空字符串 (双保险, 防 require_full_v2_spec 漂移)
        assert skill.role_contract, "role_contract must be non-empty"
        assert skill.input_contract, "input_contract must be non-empty"
        assert skill.boundary_rules, "boundary_rules must be non-empty tuple"
        assert skill.failure_modes, "failure_modes must be non-empty tuple"
        assert skill.reject_phrases, "reject_phrases must be non-empty tuple"

    def test_boundary_rules_cover_neutral_path(self) -> None:
        # 硬规则 1: mapping 缺失 → NEUTRAL (issue 0002 评审 P0-1)
        skill = get_agent_skill("industry_quality")
        rules_text = " ".join(skill.boundary_rules)
        assert "mapping" in rules_text.lower() or "映射" in rules_text, (
            f"boundary_rules must mention mapping logic, got: {skill.boundary_rules}"
        )
        assert "NEUTRAL" in rules_text or "中性" in rules_text, (
            f"boundary_rules must mention NEUTRAL stance on mapping missing, got: {skill.boundary_rules}"
        )


# ============================================================
# 3. version + weight (issue 0002 acceptance 2)
# ============================================================


class TestIndustryQualitySpecVersion:
    """Acceptance: version=1.0.0 (新 agent), weight=0.10 (Q1 降级后评审建议)."""

    def test_industry_quality_spec_version(self) -> None:
        skill = get_agent_skill("industry_quality")
        # 新 agent 从 1.0.0 起; 后续破坏性 +1.0, 兼容 +0.1 (AGENTS.md §3.3)
        assert skill.version == "1.0.0", (
            f"industry_quality version must be 1.0.0, got {skill.version!r}"
        )
        # Q1 拍板降级: weight 从 0.25 降到 0.10 (评审建议, 1-2y 样本统计意义弱)
        assert hasattr(skill, "weight"), (
            "AgentSkillSpec must have weight field (ADR-0009 v2)"
        )
        assert skill.weight == pytest.approx(0.10, abs=1e-9), (
            f"industry_quality weight must be 0.10 (Q1 downgrade), got {skill.weight!r}"
        )


# ============================================================
# 4. input_contract 必含 5 年降级说明 (Q1 拍板 B 决议)
# ============================================================


class TestIndustryQualitySpecDowngradeNote:
    """Acceptance: input_contract 必含 5 年降级 + 1-2 year tier2 window (评审 Q1 拍板)."""

    def test_input_contract_mentions_downgrade(self) -> None:
        skill = get_agent_skill("industry_quality")
        # Q1 拍板 B: 5 年 PE 分位降级为 1-2 年分位 (akshare 拿不到 5 年 percentile)
        assert "申万 5 年 PE 分位" in skill.input_contract, (
            f"input_contract must mention 申万 5 年 PE 分位 降级, got: {skill.input_contract!r}"
        )
        # tier2 data window 必须是 1-2 year (不是 5 year)
        assert "1-2 year" in skill.input_contract or "1-2年" in skill.input_contract, (
            f"input_contract must specify 1-2 year tier2 window, got: {skill.input_contract!r}"
        )
