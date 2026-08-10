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
        # 2026-08-10: 结论段措辞修正 (数据不足触发结论必须说明) +0.1
        # 2026-08-10: 结论段显式化 (## 结论 打头) + 小节顺序固定 +0.1
        # 2026-08-10: 数据口径段无冲突时省略 +0.1
        # 2026-08-13: 数据代理口径 + 完整报告契约对齐 +0.1
        # 2026-08-10: 报告强制推荐板块 (仿 TradingAgents) +0.1
        "version": "1.15.0",
        "tools": ("get_capital_flow", "get_sector_rotation", "get_sector_rank"),
    },
    "event": {
        # 2026-08-10: 结论段措辞修正 (数据不足触发结论必须说明) +0.1
        # 2026-08-10: 结论段显式化 + 小节顺序固定 +0.1
        # 2026-08-10: 无事件支撑不得硬圈板块 + 禁止自创规则引用 +0.1
        # 2026-08-13: 反幻觉 (Moderator 追问不得编造数字圆场) +0.1
        # 2026-08-10: 报告强制事件驱动结论 (仿 TradingAgents) +0.1
        "version": "1.18.0",
        "tools": ("search_news", "web_search"),
    },
    "analysis": {
        # 2026-08-10: 估值缺失权重不变 (禁自创上调动量) +0.1
        # 2026-08-10: 结论段措辞修正 (数据不足触发结论必须说明) +0.1
        # 2026-08-10: 结论段显式化 + 拥挤度禁自创区间 +0.1
        # 2026-08-10: 禁止自创规则引用 + 数字自检 +0.1
        # 2026-08-13: 数据不足仍完整输出 +0.1
        # 2026-08-10: 报告强制推荐 ETF (仿 TradingAgents) +0.1
        "version": "1.17.0",
        "tools": ("get_daily_bars", "web_search"),
    },
    "risk": {
        # 2026-08-10: 结论段措辞修正 (数据不足触发结论必须说明) +0.1
        # 2026-08-10: 结论段显式化 + 硬边界禁附条款编号 +0.1
        # 2026-08-10: 硬风控阈值原文 + 数字自检 (禁自创阈值) +0.1
        # 2026-08-13: 只允许 neutral/downgrade/veto (禁止 WATCH 越界) +0.1
        # 2026-08-10: 报告强制风控结论 (仿 TradingAgents) +0.1
        "version": "1.18.0",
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


@pytest.mark.parametrize("key", sorted(ROLE_KEYS))
def test_role_report_template_defaults_to_evidence_table(key: str) -> None:
    """角色报告默认用证据表, 避免按「动量/估值/拥挤度」机械分段枚举。"""
    skill = get_skill(key)
    assert "| 判断项 | 结论 | 关键证据 | 解读 | 对立场影响 |" in skill.report_template
    assert "默认输出为表格版" in skill.output_contract
    assert "不要按因子逐段机械枚举" in skill.report_template


@pytest.mark.parametrize("key", sorted(ROLE_KEYS))
def test_role_report_template_avoids_factor_heading_checklist(key: str) -> None:
    """报告模板不能继续诱导 LLM 输出丑陋的逐项标题清单。"""
    skill = get_skill(key)
    banned_fragments = (
        "### 情绪面",
        "### 资金面",
        "### 动量与趋势",
        "### 估值与拥挤度",
        "### 事件映射",
        "### 传导与定价",
        "### 流动性与折溢价",
        "### 估值与政策风险",
    )
    for fragment in banned_fragments:
        assert fragment not in skill.report_template, (
            f"{key} report_template should not contain checklist heading {fragment!r}"
        )


@pytest.mark.parametrize("key", sorted(ROLE_KEYS))
def test_role_respond_template_defaults_to_response_table(key: str) -> None:
    """第二轮回应也必须表格化, 避免回到散文追问解释。"""
    skill = get_skill(key)
    assert "| 追问 | 回答 | 数据/口径 | 是否修正 |" in skill.respond_template
    assert "不修正/修正" in skill.respond_template
    assert "[2-3句回应 Moderator 提问" not in skill.respond_template


def test_worker_prompts_request_table_first_for_both_rounds() -> None:
    """运行时 user prompt 也必须要求两轮表格优先, 不与 skill 冲突。"""
    from advanced_trading_agent.roundtable.market_hotspot import MarketHotspotRoundtable

    rt = MarketHotspotRoundtable()
    state = {
        "question": "证券板块怎么样",
        "trade_date": "2026-08-07",
        "top_sectors": [{"sector": "证券", "score": 3.6}],
        "gainers": [],
        "etf_pool": [{"code": "513090.SH", "name": "香港证券ETF", "sector": "证券"}],
        "reports": {"analysis": "第一轮报告"},
        "moderator_questions": "Analysis: 请说明宽度=0口径",
    }
    _, round1 = rt._worker_prompt("analysis", state)
    _, round2 = rt._round2_prompt("analysis", state)
    assert "表格版" in round1
    assert "证据表" in round1
    assert "语义化小标题组织领域分析" not in round1
    assert "回应表" in round2
    assert "| 追问 | 回答 | 数据/口径 | 是否修正 |" in round2


def test_roundtable_output_style_enforces_table_first_report() -> None:
    """全局排版规则必须要求结论先行 + 表格优先, 而不是一句一行的小节枚举。"""
    from advanced_trading_agent.roundtable.roundtable_engine import _OUTPUT_FORMAT_STYLE

    # 2026-08-10: 结论段显式化 — 第一段必须是 ## 结论, 禁止数据不足/触发条件开头
    assert "第一段必须是结论" in _OUTPUT_FORMAT_STYLE
    assert "## 结论" in _OUTPUT_FORMAT_STYLE
    assert "小节顺序固定" in _OUTPUT_FORMAT_STYLE
    assert "证据表" in _OUTPUT_FORMAT_STYLE
    assert "不要按因子逐段机械枚举" in _OUTPUT_FORMAT_STYLE


@pytest.mark.parametrize("key", sorted(ROLE_KEYS))
def test_role_report_template_enforces_pipe_table_syntax(key: str) -> None:
    """报告模板必须强制标准竖线表格: 竖线分隔列、完整分隔行、表格前后空行。"""
    skill = get_skill(key)
    assert "| 判断项 | 结论 | 关键证据 | 解读 | 对立场影响 |" in skill.report_template
    assert "|---|---|---|---|---|" in skill.report_template
    assert "禁止空格分隔列" in skill.report_template
    assert "表格前后各空一行" in skill.report_template


def test_roundtable_output_style_enforces_pipe_table_syntax() -> None:
    """全局排版规则必须强制: 每行以 | 开头结尾、分隔行完整、表格前后空行。"""
    from advanced_trading_agent.roundtable.roundtable_engine import _OUTPUT_FORMAT_STYLE

    assert "标准竖线语法" in _OUTPUT_FORMAT_STYLE
    assert "禁止用空格/多个空格分隔列" in _OUTPUT_FORMAT_STYLE
    assert "分隔行必须完整书写" in _OUTPUT_FORMAT_STYLE
    assert "表格前后各空一行" in _OUTPUT_FORMAT_STYLE


def test_roundtable_thin_specs_do_not_promote_step_enumeration() -> None:
    """agents.specs 薄壳也不能保留 Step/5步结构, 避免审计展示和实际 skill 冲突。"""
    from advanced_trading_agent.agents.specs import AGENT_SKILLS

    for key in ("market", "event", "analysis", "risk"):
        spec = AGENT_SKILLS[key]
        combined = "\n".join(
            [spec.react_prompt, spec.output_contract, spec.description]
        )
        assert "Step 1" not in combined
        assert "5 步结构" not in combined
        assert "3 步结构" not in combined
        assert "证据表" in spec.output_contract


def test_skills_output_contract_has_must_collect() -> None:
    """4 个 sub Agent 的 output_contract 必须含「必采清单」 — 强制数据点 +
    [数据缺失: xxx] 标注 (参考 TradingAgents-astock)。"""
    for key in ("market", "event", "analysis", "risk"):
        skill = get_skill(key)
        assert "必采清单" in skill.output_contract, f"{key} 缺必采清单"
        assert "[数据缺失: xxx]" in skill.output_contract, f"{key} 缺缺失标注"
        # 每个 agent 至少 4 个必采数据点
        lines = [
            line for line in skill.output_contract.splitlines() if line.startswith("- ")
        ]
        assert len(lines) >= 4, f"{key} 必采数据点 < 4: {lines}"


def test_moderator_finalize_has_conflict_table_and_next_steps() -> None:
    """Moderator finalize_template 必须含「矛盾清单」表 +「下一步」小节。

    立场表需支持动态参与 Agent，不能硬编码 4 Agent，避免 2-worker 路由时
    终裁编造未派发角色的评分。
    """
    tpl = MODERATOR_SKILL.finalize_template
    assert "矛盾清单" in tpl
    assert "| 矛盾 | 涉及 Agent | 证据 | 解读 |" in tpl
    assert "下一步" in tpl
    assert "Agent 立场" in tpl
    assert "4 Agent 立场" not in tpl
    assert "展开完整对话" not in tpl
    # 顺序: 立场表 → 矛盾清单 → 下一步 → 提问与回应
    pos_table = tpl.index("Agent 立场")
    pos_conflict = tpl.index("矛盾清单")
    pos_next = tpl.index("下一步")
    assert pos_table < pos_conflict < pos_next, "立场表/矛盾清单/下一步顺序错误"


def test_moderator_failure_modes_are_fail_fast() -> None:
    """Moderator skill failure contract must forbid prose/candidate fallback."""
    modes = "\n".join(MODERATOR_SKILL.failure_modes)
    assert MODERATOR_SKILL.version == "2.3.0"
    assert "RoundtableRunError" in modes
    assert "moderator_json_missing" in modes
    assert "fallback" not in modes.lower()
    assert "best-effort" not in modes
    assert "兜底全部 ETF" not in modes


# ============================================================
# 9. 反幻觉 + 空 speak (2026-08-13 probe 发现)
# ============================================================


@pytest.mark.parametrize("key", sorted(ROLE_KEYS))
def test_role_skill_bans_fabricated_metadata(key: str) -> None:
    """边界规则必须禁止编造数据源字段名/表名/时间戳/样本数 (probe 发现
    LLM 在追问下编造 pe_ttm_percentile / 17:32 / 0.32% 权重等)."""
    skill = get_skill(key)
    rules = " ".join(skill.boundary_rules)
    assert "禁止编造" in rules, f"{key} boundary_rules 缺反幻觉约束"
    assert "数据缺失" in rules, f"{key} boundary_rules 缺 [数据缺失] 兜底"


def test_analysis_skill_requires_consistent_arithmetic() -> None:
    """Analysis 必须强制综合分演算一致 (probe: 0.9+1.5+2.4=4.8 却写 4.2)."""
    analysis = get_skill("analysis")
    rules = " ".join(analysis.boundary_rules)
    assert "综合分必须逐项列明乘法与求和过程" in rules
    assert "禁止出现" in rules and "自相矛盾" in rules


def test_risk_skill_bans_analyst_stances() -> None:
    """Risk 只能 neutral/downgrade/veto — 禁止 WATCH/INCLUDE/EXCLUDE 越界."""
    risk = get_skill("risk")
    rules = " ".join(risk.boundary_rules)
    assert "只有 neutral/downgrade/veto 三种立场" in rules
    assert "WATCH" in rules and "INCLUDE" in rules, "应点名禁止的越界立场词"
    assert "不得输出 upgrade" in rules


def test_event_skill_bans_fabricated_numbers_on_challenge() -> None:
    """Moderator 追问时不得编造精确数字圆场 (权重%/页码/日期)."""
    event = get_skill("event")
    rules = " ".join(event.boundary_rules)
    assert "未查到" in rules and "数据缺失" in rules
    assert "编造精确数字圆场" in rules
    assert "web_search 返回'未找到结果'" in rules
