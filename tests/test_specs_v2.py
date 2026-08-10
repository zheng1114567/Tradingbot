"""Tests for agents.specs AGENT_SKILLS registry (v2 schema).

2026-08-08: 幽灵 spec 清理 — 删除 hot_money/policy/unlock/system/report/
approval/industry_quality/etf_microstructure (无生产实现或挂在已删的
workflow.py 死图上)。registry 现在保留: 2 个生产 agent + 5 圆桌角色薄壳:
  - data_prep  (DataPrep ReAct agent, web 数据准备链路)
  - memory     (MemoryStore 存储 + 延迟反思)
  - market/event/analysis/risk/moderator (圆桌 5 角色薄壳 spec,
    业务 prompt 取自 roundtable/skills/ RoundtableSkill)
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
# 1. Registry integrity (2026-08-08: 只剩真实生产的 2 个)
# ============================================================

EXPECTED_AGENT_KEYS = {
    "data_prep",
    "memory",
    "market",
    "event",
    "analysis",
    "risk",
    "moderator",
    "reflection_audit",  # 2026-08-08 新增 — 反思审计 (用户主动触发, 不参与圆桌)
}


def test_registry_matches_production_agents() -> None:
    """registry 只保留真实运行且有实现的 agent."""
    assert set(AGENT_SKILLS.keys()) == EXPECTED_AGENT_KEYS, (
        f"expected {EXPECTED_AGENT_KEYS}, got {set(AGENT_SKILLS.keys())}"
    )
    assert len(AGENT_SKILLS) == 8


def test_agent_keys_are_unique() -> None:
    keys = list(AGENT_SKILLS.keys())
    assert len(keys) == len(set(keys))


def test_list_agent_keys_returns_production_set() -> None:
    assert set(list_agent_keys()) == EXPECTED_AGENT_KEYS


# ============================================================
# 2. v2 6-section coverage for LLM agents
# ============================================================

LLM_AGENT_KEYS = {
    "data_prep",
    "memory",
    "market",
    "event",
    "analysis",
    "risk",
    "moderator",
}
VERSION_2_PLUS_KEYS = {"memory"}  # data_prep 新增, 从 1.0.0 起
NON_LLM_AGENT_KEYS: set[str] = set()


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


def test_data_prep_version_is_1_0_0() -> None:
    """data_prep 是 ADR-0019 新增 agent, 从 1.0.0 起."""
    skill = get_agent_skill("data_prep")
    assert skill.version == "1.0.0"


@pytest.mark.parametrize("agent_key", sorted(LLM_AGENT_KEYS))
def test_llm_agent_react_prompt_not_empty(agent_key: str) -> None:
    skill = get_agent_skill(agent_key)
    assert skill.react_prompt.strip(), f"{agent_key} has empty react_prompt"
    assert skill.fallback_system_prompt.strip(), (
        f"{agent_key} has empty fallback_system_prompt"
    )


def test_moderator_spec_fail_fast_no_fallback() -> None:
    """Moderator spec 必须对齐 ADR-0019: invalid JSON fail-fast, 不造候选。"""
    skill = get_agent_skill("moderator")
    assert skill.version == "2.0.0"
    contract = "\n".join(skill.failure_modes + skill.boundary_rules)
    assert "RoundtableRunError" in contract
    assert "moderator_json_missing" in contract
    banned = ("fallback=true", "兜底全部 ETF", "best-effort")
    assert not any(term in contract for term in banned)


# ============================================================
# 3. Backward compatibility (v1 callers still work)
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
    minimal: AgentSkillSpec = AgentSkillSpec(
        key="test",
        display_name="Test",
        fallback_system_prompt="p",
        react_prompt="r",
    )
    assert minimal.version == "1.0.0"
    assert minimal.boundary_rules == ()


# ============================================================
# 4. Roundtable rules v2 (独立于 AGENT_SKILLS 的规则表)
# ============================================================


def test_roundtable_rules_has_12_entries() -> None:
    """v2 expanded from 6 to 12 rules."""
    assert len(ROUNDTABLE_RULES) >= 12


def test_roundtable_rules_all_strings() -> None:
    for rule in ROUNDTABLE_RULES:
        assert isinstance(rule, str)
        assert rule.strip()


# ============================================================
# 5. Aliases (只剩 memory; 幽灵别名已删)
# ============================================================


@pytest.mark.parametrize(
    "alias,expected",
    [
        ("Memory", "memory"),
        ("memory", "memory"),
        ("unknown_agent", "unknown_agent"),
    ],
)
def test_normalize_agent_key(alias: str, expected: str) -> None:
    assert normalize_agent_key(alias) == expected


# ============================================================
# 6. v2 prompt builder (helper, not yet runtime-wired)
# ============================================================


def test_build_react_prompt_v2_includes_sections() -> None:
    skill = get_agent_skill("data_prep")
    composed = build_react_prompt_v2(skill)
    assert "## 你要看" in composed or "数据" in composed
    assert "## 你要输出" in composed
    assert "## 硬边界" in composed
    assert "## 失败兜底" in composed
    assert "## 禁止说" in composed
    assert "## 示例" in composed


def test_v2_role_block_present() -> None:
    skill = get_agent_skill("data_prep")
    block = v2_role_block(skill)
    assert "## 角色契约" in block
    assert "## 硬边界" in block
