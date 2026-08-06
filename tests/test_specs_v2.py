"""v2 spec 6-section validation.

Asserts that every agent in AGENT_SKILLS has the 6 v2 sections populated
(role_contract / input_contract / output_contract / boundary_rules /
failure_modes / few_shot_examples), with the exception of the two
non-LLM agents (report / approval) which carry version=0.0.0.

Run with:
    pytest tests/test_specs_v2.py -v
"""

from __future__ import annotations

import pytest

from advanced_trading_agent.agents.specs import (
    AGENT_SKILLS,
    ROUNDTABLE_RULES,
    AgentSkillSpec,
    build_react_prompt_v2,
    get_agent_skill,
    list_agent_keys,
    normalize_agent_key,
    require_full_v2_spec,
    v2_role_block,
)


# ============================================================
# 1. Registry integrity
# ============================================================


# ADR-0017 refactor/remove-ticker-path: 4 ReAct agents (market/event/
# analysis/backtest) removed in PR-A. Remaining 10 keys will be
# further reduced in PR-B ~ PR-E. EXPECTED_AGENT_KEYS is the snapshot
# after PR-A.
EXPECTED_AGENT_KEYS = {
    # scoring_rubric 4 (PR-C 删)
    "risk",
    "hot_money",
    "policy",
    "unlock",
    # system + 3 services (PR-B/PR-D 删)
    "system",
    "memory",
    "report",
    "approval",
    # Round 1 evidence 2 (PR-D 删)
    "industry_quality",
    "etf_microstructure",
    # ADR-0019: 数据准备 ReAct agent (Task 3)
    "data_prep",
}


def test_11_agents_registered_after_pr_a() -> None:
    """After PR-A (4 ReAct agents removed per ADR-0017), 10 keys remain.
    ADR-0019 Task 3 adds data_prep → 11. Further reductions in PR-B ~ PR-E.
    """
    assert set(AGENT_SKILLS.keys()) == EXPECTED_AGENT_KEYS, (
        f"expected {EXPECTED_AGENT_KEYS}, got {set(AGENT_SKILLS.keys())}"
    )
    assert len(AGENT_SKILLS) == 11


def test_agent_keys_are_unique() -> None:
    keys = list(AGENT_SKILLS.keys())
    assert len(keys) == len(set(keys))


def test_list_agent_keys_returns_all_11() -> None:
    assert len(list_agent_keys()) == 11


# ============================================================
# 2. v2 6-section coverage for LLM agents
# ============================================================


# ADR-0017 PR-A: 4 ReAct agent keys removed. 8 LLM keys remain
# (risk/hot_money/policy/unlock/system/memory + 2 evidence).
# ADR-0019 Task 3: +data_prep (LLM agent, 6 段 v1.0.0) → 9.
# NOTE: AutoGen 圆桌 的 Market/Event/Analysis/Risk 4 角色 prompt 是
# 硬编码在 etf_watchlist_autogen.py, 与本 registry 无关.
LLM_AGENT_KEYS = {
    "risk",
    "hot_money",
    "policy",
    "unlock",
    "system",
    "memory",
    # v2 round-2 revision (issue 0002 S1) — 5 年降级, version=1.0.0
    # (单独在 V2_SECTIONS_ONLY_KEYS 里要求 6 段; 不进 VERSION_2_PLUS_KEYS 因
    # 评审 Q1 拍板 version=1.0.0)
    "industry_quality",
    "etf_microstructure",
    # ADR-0019: 新 agent 从 1.0.0 起 (同 industry_quality), 不进 VERSION_2_PLUS_KEYS
    "data_prep",
}

# 子集: 排除新 evidence agents, 用于 test_llm_agent_version_is_2_or_above
# 理由: industry_quality 是新 agent, 评审 Q1 拍板从 1.0.0 起 (5 年降级)
# 而不是 2.0.0 (与 12 个旧 agent 区分); data_prep 同为新增, 从 1.0.0 起
VERSION_2_PLUS_KEYS = LLM_AGENT_KEYS - {
    "industry_quality",
    "etf_microstructure",
    "data_prep",
}
NON_LLM_AGENT_KEYS = {"report", "approval"}


@pytest.mark.parametrize("agent_key", sorted(LLM_AGENT_KEYS))
def test_llm_agent_has_full_v2_spec(agent_key: str) -> None:
    """Every LLM agent must have all 6 v2 sections populated."""
    skill = get_agent_skill(agent_key)
    missing = require_full_v2_spec(skill)
    assert not missing, f"{agent_key} missing v2 sections: {missing}"


@pytest.mark.parametrize("agent_key", sorted(VERSION_2_PLUS_KEYS))
def test_llm_agent_version_is_2_or_above(agent_key: str) -> None:
    skill = get_agent_skill(agent_key)
    major = int(skill.version.split(".")[0])
    assert major >= 2, f"{agent_key} version={skill.version} should be 2.x"


def test_industry_quality_version_is_1_0_0() -> None:
    """industry_quality 是新 agent, 评审 Q1 拍板从 1.0.0 起.

    单独测试避免污染 test_llm_agent_version_is_2_or_above 的强约束.
    """
    skill = get_agent_skill("industry_quality")
    assert skill.version == "1.0.0", (
        f"industry_quality version should be 1.0.0 (Q1 拍板), got {skill.version}"
    )


def test_etf_microstructure_version_is_1_0_0() -> None:
    """etf_microstructure 是 S2 新 evidence agent, 从 1.0.0 起."""
    skill = get_agent_skill("etf_microstructure")
    assert skill.version == "1.0.0"
    assert skill.weight == pytest.approx(0.20)


@pytest.mark.parametrize("agent_key", sorted(LLM_AGENT_KEYS))
def test_llm_agent_react_prompt_not_empty(agent_key: str) -> None:
    skill = get_agent_skill(agent_key)
    assert skill.react_prompt.strip(), f"{agent_key} has empty react_prompt"
    assert skill.fallback_system_prompt.strip(), (
        f"{agent_key} has empty fallback_system_prompt"
    )


# ============================================================
# 3. Non-LLM agents (report / approval) keep placeholder
# ============================================================


@pytest.mark.parametrize("agent_key", sorted(NON_LLM_AGENT_KEYS))
def test_non_llm_agent_version_is_0(agent_key: str) -> None:
    skill = get_agent_skill(agent_key)
    assert skill.version == "0.0.0", (
        f"{agent_key} is non-LLM and must keep version=0.0.0"
    )


def test_report_has_role_contract() -> None:
    """Even non-LLM agents should document their role in role_contract."""
    skill = get_agent_skill("report")
    assert "Report" in skill.role_contract or "报告" in skill.role_contract


def test_approval_has_role_contract() -> None:
    skill = get_agent_skill("approval")
    assert "Approval" in skill.role_contract or "审批" in skill.role_contract


# ============================================================
# 4. Backward compatibility (v1 callers still work)
# ============================================================


def test_v1_fields_still_accessible() -> None:
    """Old call sites read these fields; they must remain on every spec."""
    for key, skill in AGENT_SKILLS.items():
        assert isinstance(skill.key, str) and skill.key == key
        assert isinstance(skill.display_name, str) and skill.display_name
        assert isinstance(skill.fallback_system_prompt, str)
        assert isinstance(skill.react_prompt, str)
        assert isinstance(skill.roundtable_focus, str)


def test_v1_kwargs_construction_works() -> None:
    """Old construction with just the v1 fields must still pass."""
    # pylint: disable=unexpected-keyword-arg
    minimal: AgentSkillSpec = AgentSkillSpec(
        key="test",
        display_name="Test",
        fallback_system_prompt="p",
        react_prompt="r",
    )
    assert minimal.version == "1.0.0"
    assert minimal.boundary_rules == ()


# ============================================================
# 5. Roundtable rules v2
# ============================================================


def test_roundtable_rules_has_12_entries() -> None:
    """v2 expanded from 6 to 12 rules."""
    assert len(ROUNDTABLE_RULES) >= 12


def test_roundtable_rules_all_strings() -> None:
    for rule in ROUNDTABLE_RULES:
        assert isinstance(rule, str)
        assert rule.strip()


# ============================================================
# 6. Aliases
# ============================================================


@pytest.mark.parametrize(
    "alias,expected",
    [
        ("HotMoney", "hot_money"),
        ("Hedger", "hot_money"),
        ("hedger_agent", "hot_money"),
        ("hot_money", "hot_money"),
        ("hotmoney", "hot_money"),
        ("Unlocks", "unlock"),
        ("RiskManager", "risk"),
        ("risk_manager", "risk"),
        ("Risk Agent", "risk"),
        ("Market Agent", "market"),
        ("System", "system"),
        ("Memory", "memory"),
        ("Report", "report"),
        ("Approval", "approval"),
    ],
)
def test_normalize_agent_key(alias: str, expected: str) -> None:
    assert normalize_agent_key(alias) == expected


# ============================================================
# 7. v2 prompt builder (helper, not yet runtime-wired)
# ============================================================


def test_build_react_prompt_v2_includes_sections() -> None:
    # ADR-0017 PR-A: market key removed. Use risk (still registered).
    skill = get_agent_skill("risk")
    composed = build_react_prompt_v2(skill)
    assert "## 你要看" in composed or "硬风控" in composed or "tier1" in composed
    assert "## 你要输出" in composed or "RiskVerdict" in composed
    assert "## 硬边界" in composed
    assert "## 失败兜底" in composed
    assert "## 禁止说" in composed
    assert "## 示例" in composed


def test_v2_role_block_present() -> None:
    skill = get_agent_skill("risk")
    block = v2_role_block(skill)
    assert "## 角色契约" in block
    assert "## 硬边界" in block
    assert "Risk" in block or "风险" in block


# ============================================================
# 8. Self-check: each LLM agent has reject_phrases
# ============================================================


@pytest.mark.parametrize("agent_key", sorted(LLM_AGENT_KEYS))
def test_llm_agent_has_reject_phrases(agent_key: str) -> None:
    skill = get_agent_skill(agent_key)
    # 至少 1 个拒绝词
    assert len(skill.reject_phrases) >= 1, (
        f"{agent_key} must list at least 1 reject phrase"
    )


# ============================================================
# 9. Risk Manager specific guardrails
# ============================================================


def test_risk_manager_output_is_constrained() -> None:
    """Risk Manager must only output neutral/downgrade/veto (≥1 rule)."""
    skill = get_agent_skill("risk")
    has_output_constraint = any(
        "neutral" in rule or "downgrade" in rule or "veto" in rule
        for rule in skill.boundary_rules
    )
    assert has_output_constraint, (
        f"risk spec must have ≥1 boundary rule referencing "
        f"neutral/downgrade/veto; got: {skill.boundary_rules}"
    )


def test_system_agent_cannot_override_hard_risk() -> None:
    """System Agent must respect hard risk."""
    skill = get_agent_skill("system")
    assert any(
        "硬风控" in rule or "hard" in rule.lower() for rule in skill.boundary_rules
    ), "system agent must have a hard-risk rule"
    assert any("HARD_VETO" in mode or "硬" in mode for mode in skill.failure_modes)
