"""Roundtable skill registry tests (ADR-0018 PR-1).

覆盖:
- 5 个 skill 必须注册 (market/event/analysis/risk/moderator)
- 每个 skill 必填字段非空 (6 段契约 + 思考模板 + 双轮模板)
- 4 角色有 thinking_template + report_template + respond_template + moderator_question_style
- Moderator 有 integrate_template + question_template + finalize_template
- Moderator.output_schema == "ModeratorOutput"
- 所有 skill version 必须是 1.0.0 起 (AGENTS.md §3.3)
- get_skill() 支持 display name 与 AutoGen speaker name 两种 key
- list_skill_keys() 顺序稳定
"""

from __future__ import annotations

import pytest

from advanced_trading_agent.roundtable.skills import (
    MODERATOR_SKILL,
    SKILLS,
    get_skill,
    list_skill_keys,
)
from advanced_trading_agent.roundtable.skills.base import (
    RoundtableSkill,
    require_skill_fields,
)


# ============================================================
# 1. Registry integrity
# ============================================================


EXPECTED_SKILL_KEYS = {
    "market",
    "event",
    "analysis",
    "risk",
    "moderator",
}


def test_5_skills_registered() -> None:
    """5 个 skill 必须注册 (4 角色 + Moderator)."""
    assert set(SKILLS.keys()) == EXPECTED_SKILL_KEYS, (
        f"expected {EXPECTED_SKILL_KEYS}, got {set(SKILLS.keys())}"
    )
    assert len(SKILLS) == 5


def test_skill_keys_are_unique() -> None:
    keys = list(SKILLS.keys())
    assert len(keys) == len(set(keys))


def test_list_skill_keys_returns_all_5() -> None:
    assert len(list_skill_keys()) == 5


def test_all_skills_are_roundtable_skill_instances() -> None:
    """每个注册项必须是 RoundtableSkill 实例 (非 None / 非 dict)."""
    for key, skill in SKILLS.items():
        assert isinstance(skill, RoundtableSkill), (
            f"{key} is {type(skill).__name__}, expected RoundtableSkill"
        )


# ============================================================
# 2. version check (AGENTS.md §3.3: 1.0.0 起)
# ============================================================


@pytest.mark.parametrize("key", sorted(EXPECTED_SKILL_KEYS))
def test_skill_version_is_1_0_0(key: str) -> None:
    """新 skill 从 1.0.0 起, 不允许 0.x; 允许向后兼容演进 (1.x.y, AGENTS.md §3.3)."""
    skill = get_skill(key)
    parts = skill.version.split(".")
    assert len(parts) == 3, f"{key} version must be semver x.y.z, got {skill.version!r}"
    major, minor, patch = parts
    assert major.isdigit() and minor.isdigit() and patch.isdigit(), (
        f"{key} version must be numeric semver, got {skill.version!r}"
    )
    assert (int(major), int(minor), int(patch)) >= (1, 0, 0), (
        f"{key} version should start from 1.0.0, got {skill.version}"
    )


# ============================================================
# 3. Field completeness (4 角色 vs Moderator 区别)
# ============================================================


ROLE_KEYS = {"market", "event", "analysis", "risk"}


@pytest.mark.parametrize("key", sorted(EXPECTED_SKILL_KEYS))
def test_skill_has_no_missing_required_fields(key: str) -> None:
    """每个 skill 必填字段不能缺失."""
    skill = get_skill(key)
    missing = require_skill_fields(skill)
    assert not missing, f"{key} missing required fields: {missing}"


@pytest.mark.parametrize("key", sorted(ROLE_KEYS))
def test_role_skill_has_thinking_template(key: str) -> None:
    """4 角色必须有 thinking_template (D 选项核心)."""
    skill = get_skill(key)
    assert skill.thinking_template.strip(), f"{key} has empty thinking_template"
    # 5 角色有特定步数; Risk 3 步, 其他 5 步
    if key == "risk":
        assert "3 步" in skill.thinking_template, (
            f"risk should have 3-step thinking_template, got: {skill.thinking_template[:100]}"
        )
    else:
        assert "5 步" in skill.thinking_template, (
            f"{key} should have 5-step thinking_template, got: {skill.thinking_template[:100]}"
        )


@pytest.mark.parametrize("key", sorted(ROLE_KEYS))
def test_role_skill_has_dual_round_templates(key: str) -> None:
    """4 角色必须有 report_template + respond_template (双轮)."""
    skill = get_skill(key)
    assert skill.report_template.strip(), f"{key} report_template empty"
    assert skill.respond_template.strip(), f"{key} respond_template empty"
    assert skill.moderator_question_style.strip(), (
        f"{key} moderator_question_style empty"
    )


def test_moderator_skill_has_3_special_templates() -> None:
    """Moderator 必须有 integrate + question + finalize 三模板."""
    mod = MODERATOR_SKILL
    assert mod.integrate_template.strip(), "moderator integrate_template empty"
    assert mod.question_template.strip(), "moderator question_template empty"
    assert mod.finalize_template.strip(), "moderator finalize_template empty"


def test_moderator_output_schema() -> None:
    """Moderator.output_schema 必须指向 ModeratorOutput."""
    mod = MODERATOR_SKILL
    assert mod.output_schema == "ModeratorOutput", (
        f"moderator output_schema should be 'ModeratorOutput', got '{mod.output_schema}'"
    )


# ============================================================
# 4. get_skill() 多种 key 形式
# ============================================================


@pytest.mark.parametrize(
    "alias,expected",
    [
        ("market", "market"),
        ("Market", "market"),
        ("Market Agent", "market"),
        ("Market_Agent", "market"),
        ("event", "event"),
        ("Event Agent", "event"),
        ("Event_Agent", "event"),
        ("analysis", "analysis"),
        ("Analysis Agent", "analysis"),
        ("risk", "risk"),
        ("Risk Agent", "risk"),
        ("moderator", "moderator"),
        ("System_Moderator", "moderator"),
        ("Moderator", "moderator"),
    ],
)
def test_get_skill_alias(alias: str, expected: str) -> None:
    """get_skill 支持 display name / AutoGen speaker name / key."""
    skill = get_skill(alias)
    assert skill.key == expected


def test_get_skill_unknown_raises() -> None:
    with pytest.raises(KeyError, match="Unknown roundtable skill"):
        get_skill("nonexistent_agent")


# ============================================================
# 5. 6 段契约语义 (沿用 AgentSkillSpec)
# ============================================================


@pytest.mark.parametrize("key", sorted(EXPECTED_SKILL_KEYS))
def test_skill_has_6_section_contract(key: str) -> None:
    """每个 skill 必须有 6 段契约 (role/input/output/boundary/failure/few_shot)."""
    skill = get_skill(key)
    assert skill.role_contract.strip(), f"{key} role_contract empty"
    assert skill.input_contract.strip(), f"{key} input_contract empty"
    assert skill.output_contract.strip(), f"{key} output_contract empty"
    assert len(skill.boundary_rules) > 0, f"{key} boundary_rules empty"
    assert len(skill.failure_modes) > 0, f"{key} failure_modes empty"
    assert len(skill.few_shot_examples) > 0, f"{key} few_shot_examples empty"


# ============================================================
# 6. Boundary rules 内容合理性
# ============================================================


def test_market_skill_boundary_rules_in_position_cap_constraint() -> None:
    """Market boundary_rules 必须含 position_cap 硬约束 (与现有硬风控一致)."""
    market = get_skill("market")
    rules_text = " ".join(market.boundary_rules)
    assert "position_cap" in rules_text, (
        "market boundary_rules should mention position_cap constraint"
    )


def test_risk_skill_only_outputs_neutral_downgrade_veto() -> None:
    """Risk Agent 只能输出 neutral / downgrade / veto (AGENTS.md §3.4)."""
    risk = get_skill("risk")
    rules_text = " ".join(risk.boundary_rules)
    assert "neutral" in rules_text
    assert "downgrade" in rules_text
    assert "veto" in rules_text
    reject_text = " ".join(risk.reject_phrases)
    assert "建议买入" in reject_text or "买入" in reject_text


def test_event_skill_has_chain_quality_rule() -> None:
    """Event Agent 必须有 chain_quality 规则 (反伪链条)."""
    event = get_skill("event")
    rules_text = " ".join(event.boundary_rules)
    assert "chain_quality" in rules_text


def test_analysis_skill_fields_aligned_with_injection() -> None:
    """Analysis skill 声明的输入字段必须对齐注入层实际注入 (tier1.factors + tier2 动量).

    2026-08-12 修复: skill 此前声明 ``tier2.factors``, 但注入层实际给的是
    ``## tier1.factors`` (板块级因子) + ``## tier2 动量`` (候选 ETF 动量
    5/20/120 日涨幅) — Analysis 按名找 tier2.factors 找不到 → failure_modes
    「数据质量=poor」误触发。
    """
    analysis = get_skill("analysis")
    assert "tier1.factors" in analysis.input_contract
    assert "tier2 动量" in analysis.input_contract
    assert "tier2.factors" not in analysis.input_contract
    modes_text = " ".join(analysis.failure_modes)
    assert "tier1.factors 与 tier2 动量 均缺失" in modes_text, (
        f"failure_modes 缺失判定应对齐实际注入字段, got: {modes_text}"
    )
    assert "tier2.factors" not in modes_text


@pytest.mark.parametrize("key", sorted(ROLE_KEYS))
def test_output_contract_no_tool_json_block_teaching(key: str) -> None:
    """output_contract 不得再教 worker 在报告末尾输出工具请求 JSON 块.

    2026-08-12 修复 (P0-1): 引擎 _node_worker 只消费 LLM 原生 tool_calls,
    从不解析工具请求 JSON 块; 且该块与 stance 块在「报告末尾」位置冲突
    (ADR-0011 NEUTRAL 判定失效风险)。改为教 worker 用原生 function calling
    通道。
    """
    skill = get_skill(key)
    assert "工具请求 JSON 块" not in skill.output_contract
    assert "框架会执行" not in skill.output_contract
    assert "原生 function calling" in skill.output_contract


# ============================================================
# 6.5 tool_workflow 场景强制 (ADR-0027)
# ============================================================


TOOL_WORKFLOW_EXPECTATIONS = {
    "market": {
        # 2026-08-09: 必采清单 +0.1 (1.6.0 → 1.7.0)
        "version": "1.7.0",
        "tools": ("get_capital_flow", "get_sector_rotation", "get_sector_rank"),
    },
    "event": {
        # 2026-08-09: 必采清单 +0.1 (1.8.0 → 1.9.0)
        "version": "1.9.0",
        "tools": ("search_news", "web_search"),
    },
    "analysis": {
        # 2026-08-09: 必采清单 +0.1 (1.7.0 → 1.8.0)
        "version": "1.8.0",
        "tools": ("get_daily_bars", "web_search"),
    },
    "risk": {
        # 2026-08-09: 必采清单 +0.1 (1.8.0 → 1.9.0)
        "version": "1.9.0",
        "tools": ("get_etf_spot_detail", "web_search"),
    },
}


@pytest.mark.parametrize("key", sorted(TOOL_WORKFLOW_EXPECTATIONS))
def test_role_skill_tool_workflow_scene_forced(key: str) -> None:
    """4 角色 tool_workflow 必须按场景强制模式写 (ADR-0027 + v1.5.0 event 升级):
    when(什么场景触发) → what(调什么工具) → how(参数) → fallback(核实不到怎么办),
    含『必须』强制语 + 各自白名单工具名 + 兜底语义。
    event v1.5.0 升级为「强制前置」 (写报告前必调, 不调扣分) — label 允许
    “场景强制” (旧) 或 “强制前置” (新) 二者之一, 均代表 ADR-0027 强制语义。"""
    skill = get_skill(key)
    label_ok = ("场景强制" in skill.tool_workflow) or (
        "强制前置" in skill.tool_workflow
    )
    assert label_ok, (
        f"{key} tool_workflow 应标注 ADR-0027 强制语义"
        f" (「场景强制」或「强制前置」): {skill.tool_workflow[:80]}"
    )
    assert "必须" in skill.tool_workflow, (
        f"{key} tool_workflow 缺少强制语『必须』: {skill.tool_workflow[:80]}"
    )
    for tool in TOOL_WORKFLOW_EXPECTATIONS[key]["tools"]:
        assert tool in skill.tool_workflow, f"{key} tool_workflow 应含白名单工具 {tool}"
    # fallback 语义: 核实不到才兜底, 不编造
    assert "兜底" in skill.tool_workflow or "核实不到" in skill.tool_workflow, (
        f"{key} tool_workflow 应含『核实不到→兜底』fallback 语义"
    )


@pytest.mark.parametrize("key", sorted(TOOL_WORKFLOW_EXPECTATIONS))
def test_role_skill_version_bump_for_0027(key: str) -> None:
    """skill version 必须与 registry 期望一致 (AGENTS.md §3.3 改 prompt 必升版本).

    2026-08-12: output_contract/input_contract 修复后再 +0.1
    (analysis 1.7.0 / event 1.8.0 / market 1.6.0 / risk 1.8.0).
    2026-08-09: 必采清单 (输出格式规范化) 再 +0.1
    (analysis 1.8.0 / event 1.9.0 / market 1.7.0 / risk 1.9.0).
    """
    skill = get_skill(key)
    expected = TOOL_WORKFLOW_EXPECTATIONS[key]["version"]
    assert skill.version == expected, (
        f"{key} version 应升到 {expected} (tool_workflow 破坏性重写), "
        f"got {skill.version}"
    )


# ============================================================
# 7. to_dict 完整性 (JSON-friendly)
# ============================================================


def test_to_dict_contains_all_fields() -> None:
    """to_dict 必须含所有字段 (供 audit / to_summary_dict 使用)."""
    skill = get_skill("market")
    d = skill.to_dict()
    expected_keys = {
        "key",
        "display_name",
        "version",
        "role_contract",
        "input_contract",
        "output_contract",
        "boundary_rules",
        "failure_modes",
        "reject_phrases",
        "few_shot_examples",
        "thinking_template",
        "tool_workflow",
        "report_template",
        "respond_template",
        "moderator_question_style",
        "integrate_template",
        "question_template",
        "finalize_template",
        "output_schema",
    }
    assert set(d.keys()) == expected_keys, (
        f"missing: {expected_keys - set(d.keys())}, "
        f"extra: {set(d.keys()) - expected_keys}"
    )


# ============================================================
# 8. 与现有 specs.py 无交叉 (独立性)
# ============================================================


def test_skills_independent_from_agents_specs() -> None:
    """roundtable/skills/ 与 agents/specs.py 的 dataclass 不同 (RoundtableSkill vs AgentSkillSpec).

    2026-08-08 用户决策: 5 圆桌角色在两个 registry 同时存在 (薄壳 spec + 厚 skill)
    — specs.py 提供审计/文档展示, skills/ 提供实际业务逻辑。
    字段集不同 (RoundtableSkill 多 tool_workflow / report_template / 等);
    同名 key 是有意为之, 不算"未隔离"。

    这里只验证: (a) 两个 registry key 集合一致 (薄壳覆盖厚);
    (b) 调用 get_agent_skill() 不抛 KeyError (已注册)。
    """
    from advanced_trading_agent.agents.specs import AGENT_SKILLS, get_agent_skill

    roundtable_keys = set(SKILLS.keys())
    agent_keys = set(AGENT_SKILLS.keys())
    # (a) key 集合一致 (5 圆桌角色在两边都注册)
    assert roundtable_keys <= agent_keys, (
        f"skills/ 里的 key 必须在 specs.py 也有薄壳: "
        f"missing={roundtable_keys - agent_keys}"
    )
    # (b) get_agent_skill 不抛 KeyError
    for k in roundtable_keys:
        get_agent_skill(k)  # 不会 KeyError
    # (c) 字段差异保证: RoundtableSkill 有 tool_workflow, AgentSkillSpec 没有
    from advanced_trading_agent.roundtable.skills.base import RoundtableSkill
    from advanced_trading_agent.agents.specs import AgentSkillSpec

    skill_fields = {f.name for f in RoundtableSkill.__dataclass_fields__.values()}
    spec_fields = {f.name for f in AgentSkillSpec.__dataclass_fields__.values()}
    skill_only = skill_fields - spec_fields
    assert "tool_workflow" in skill_only, (
        f"RoundtableSkill 必须含 tool_workflow 字段以承载工具规范; "
        f"差异字段: {skill_only}"
    )


# ============================================================
# 8. 必采清单 + Moderator 报告结构 (2026-08-09, 输出格式规范化)
# ============================================================


def test_skills_output_contract_has_must_collect() -> None:
    """4 个 sub Agent 的 output_contract 必须含「必采清单」 — 强制数据点 +
    [数据缺失: xxx] 标注 (参考 TradingAgents-astock)。"""
    for key in ("market", "event", "analysis", "risk"):
        skill = get_skill(key)
        assert "必采清单" in skill.output_contract, f"{key} 缺必采清单"
        assert "[数据缺失: xxx]" in skill.output_contract, f"{key} 缺缺失标注"
        # 每个 agent 至少 4 个必采数据点
        lines = [line for line in skill.output_contract.splitlines() if line.startswith("- ")]
        assert len(lines) >= 4, f"{key} 必采数据点 < 4: {lines}"


def test_moderator_finalize_has_conflict_table_and_next_steps() -> None:
    """Moderator finalize_template 必须含「矛盾清单」表 +「下一步」小节 —
    System 完整报告的 6 段结构 (裁定/摘要/立场表/矛盾/下一步/JSON)。"""
    tpl = MODERATOR_SKILL.finalize_template
    assert "矛盾清单" in tpl
    assert "| 矛盾 | 涉及 Agent | 证据 | 解读 |" in tpl
    assert "下一步" in tpl
    # 顺序: 立场表 → 矛盾清单 → 下一步 → 提问与回应
    pos_table = tpl.index("4 Agent 立场")
    pos_conflict = tpl.index("矛盾清单")
    pos_next = tpl.index("下一步")
    assert pos_table < pos_conflict < pos_next, "立场表/矛盾清单/下一步顺序错误"
