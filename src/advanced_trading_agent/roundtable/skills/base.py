"""Base dataclass for roundtable agent skills.

ADR-0018 / ADR-0023: 圆桌当前由 LangGraph supervisor 编排为
Plan-then-Execute 双轮 + Moderator 介入。
每个圆桌角色 (Market/Event/Analysis/Risk/Moderator) 有独立 skill 文件,
集中存放在 roundtable/skills/ 子包.

与 agents.specs.AgentSkillSpec 的区别:
- AgentSkillSpec 服务 ReAct agent (langchain create_agent 单轮 tool-calling)
- RoundtableSkill 服务 LangGraph supervisor 圆桌 (双轮报告/追问/终裁)
- RoundtableSkill 多了 thinking_template / report_template / respond_template /
  moderator_question_style 字段 (角色特定思考 + 双轮模板)

设计原则:
1. 沿用 AgentSkillSpec 的 6 段契约语义 (role_contract / input_contract /
   output_contract / boundary_rules / failure_modes / few_shot_examples),
   但不继承 — 独立 dataclass, 避免 weight/version/字段语义混淆.
2. 字段命名清晰: *_template 表示 f-string 模板, *_style 表示风格化指令
   (非 f-string, 由 LLM 自由表达).
3. frozen=True 保证 skill 注册后不可变, 测试可缓存.
4. version 字段从 1.0.0 起 (沿用 AGENTS.md §3.3 规约).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RoundtableSkill:
    """圆桌 agent 的 prompt + 双轮模板 + 思考模板.

    5 个字段组:
    1. 元信息 (key / display_name / version)
    2. 6 段契约 (沿用 AgentSkillSpec 语义)
    3. 角色特定思考 (thinking_template) — D 选项核心
    4. 双轮模板 (report_template + respond_template + moderator_question_style)
    5. Moderator 专用 (integrate_template + question_template + finalize_template +
       output_schema)
    """

    # === 1. 元信息 ===
    key: str
    display_name: str
    version: str = "1.0.0"

    # === 2. 6 段契约 (沿用 AgentSkillSpec 语义) ===
    role_contract: str = ""
    input_contract: str = ""
    output_contract: str = ""
    boundary_rules: tuple[str, ...] = ()
    failure_modes: tuple[str, ...] = ()
    reject_phrases: tuple[str, ...] = ()
    few_shot_examples: tuple[str, ...] = ()

    # === 3. 角色特定思考 (D 选项) ===
    thinking_template: str = ""

    # === 3.5 工作范式 (2026-08-08, ADR-0022): 工具核实规范 ===
    # 角色获得白名单工具后, 固化"第一轮报告前必须调工具核实数据"的范式;
    # 具体工具名由运行时 _tool_note 动态注入 (skill 不感知 registry)。
    tool_workflow: str = ""

    # === 4. 双轮模板 ===
    report_template: str = ""
    respond_template: str = ""
    moderator_question_style: str = ""

    # === 5. Moderator 专用 ===
    integrate_template: str = ""
    question_template: str = ""
    finalize_template: str = ""
    output_schema: str = ""

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly dump for audit + to_summary_dict()."""
        return {
            "key": self.key,
            "display_name": self.display_name,
            "version": self.version,
            "role_contract": self.role_contract,
            "input_contract": self.input_contract,
            "output_contract": self.output_contract,
            "boundary_rules": list(self.boundary_rules),
            "failure_modes": list(self.failure_modes),
            "reject_phrases": list(self.reject_phrases),
            "few_shot_examples": list(self.few_shot_examples),
            "thinking_template": self.thinking_template,
            "tool_workflow": self.tool_workflow,
            "report_template": self.report_template,
            "respond_template": self.respond_template,
            "moderator_question_style": self.moderator_question_style,
            "integrate_template": self.integrate_template,
            "question_template": self.question_template,
            "finalize_template": self.finalize_template,
            "output_schema": self.output_schema,
        }


def require_skill_fields(skill: RoundtableSkill) -> list[str]:
    """校验 skill 必填字段, 返回缺失字段名列表 (测试 + 运行时审计用).

    所有 4 角色 (market/event/analysis/risk) 必须有:
    - role_contract, input_contract, output_contract
    - boundary_rules, failure_modes, few_shot_examples
    - thinking_template, report_template, respond_template
    - moderator_question_style

    Moderator 必须有:
    - integrate_template, question_template, finalize_template
    - output_schema = "ModeratorOutput"
    """
    missing: list[str] = []
    is_moderator = skill.key == "moderator"

    if not skill.role_contract:
        missing.append("role_contract")
    if not skill.input_contract:
        missing.append("input_contract")
    if not skill.output_contract:
        missing.append("output_contract")
    if not skill.boundary_rules:
        missing.append("boundary_rules")
    if not skill.failure_modes:
        missing.append("failure_modes")
    if not skill.few_shot_examples:
        missing.append("few_shot_examples")

    if not is_moderator:
        # 4 角色必须有双轮模板
        if not skill.thinking_template:
            missing.append("thinking_template")
        if not skill.report_template:
            missing.append("report_template")
        if not skill.respond_template:
            missing.append("respond_template")
        if not skill.moderator_question_style:
            missing.append("moderator_question_style")
    else:
        # Moderator 必须有 3 个专用模板
        if not skill.integrate_template:
            missing.append("integrate_template")
        if not skill.question_template:
            missing.append("question_template")
        if not skill.finalize_template:
            missing.append("finalize_template")
        if skill.output_schema != "ModeratorOutput":
            missing.append(
                f"output_schema (expected 'ModeratorOutput', got '{skill.output_schema}')"
            )

    return missing
