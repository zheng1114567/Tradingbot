"""AgentSkillSpec v2 — 6 段 spec 模板.

把本文件复制为新 Agent 的 spec 草稿，逐段填好后注册到
`src/advanced_trading_agent/agents/specs.py::AGENT_SKILLS`。
本文件只是模板：单独 import 会得到占位符 AgentSkillSpec 实例 `_TEMPLATE`，
方便单元测试和静态检查；不要在生产代码里 import 这个文件。

参考：
- [AGENTS.md](../../AGENTS.md) § 3.3 Agent 必须有 spec
- [specs.py](../../src/advanced_trading_agent/agents/specs.py) AgentSkillSpec v2 dataclass
- [harness/workflows/new_agent.md](../workflows/new_agent.md) 7 步加新 Agent

填表规则：
- v1 字段（key / display_name / fallback_system_prompt / react_prompt /
  roundtable_focus）必须填，否则旧调用点会失败。
- v2 字段（role_contract / input_contract / output_contract /
  boundary_rules / failure_modes / reject_phrases / few_shot_examples /
  version / description）v2.x 全部可选，但 `require_full_v2_spec()` 校验
  时若想通过必须都填——参考 v3.x 的强制策略。
- version 起步 1.0.0，破坏性变更 +1.0，向后兼容 +0.1。
- boundary_rules 编号从 1 开始，每条都是「硬规则」不可被 LLM 覆写。
- failure_modes 用 `IF ... THEN ...` 句式，明确兜底动作。
- reject_phrases 是禁止 LLM 输出的短语列表（圆桌会过滤）。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class AgentSkillSpec:
    """Prompt contract for one project agent (v2 schema).

    Copy this dataclass definition into `agents/specs.py` and instantiate
    one spec per agent. The 6 required sections follow the v2 blueprint.
    """

    # ── v1 fields (kept for back-compat) ────────────────────
    key: str
    display_name: str
    fallback_system_prompt: str
    react_prompt: str
    roundtable_focus: str = ""

    # ── v2 fields (all defaulted, never break old callers) ──
    version: str = "1.0.0"
    description: str = ""
    role_contract: str = ""
    input_contract: str = ""
    output_contract: str = ""
    boundary_rules: tuple[str, ...] = field(default_factory=tuple)
    failure_modes: tuple[str, ...] = field(default_factory=tuple)
    reject_phrases: tuple[str, ...] = field(default_factory=tuple)
    few_shot_examples: tuple[str, ...] = field(default_factory=tuple)


# ============================================================
# 模板实例 — 仅供复制参考，不要注册到 AGENT_SKILLS
# ============================================================


_TEMPLATE = AgentSkillSpec(
    # ── v1 必填 ──
    key="example_agent",
    display_name="Example Agent",
    fallback_system_prompt=(
        "你是 [领域] [职责]。在 [硬约束] 下输出 [产物]。"
    ),
    react_prompt=(
        "你是 [领域] [职责]。先调用 [工具] 拉取数据，"
        "再按 [硬规则] 输出结构化结论。"
    ),
    roundtable_focus="[关注维度 1] / [关注维度 2] / [关注维度 3]",
    # ── v2 6 段 ──
    version="1.0.0",
    description="一句话说明这个 Agent 的目的（用于审计日志）",
    role_contract=(
        "1. 我是 [Agent 名]，只做 [职责范围]。\n"
        "2. 我不做 [其他 Agent 职责]、不补造数据、不下买入建议。"
    ),
    input_contract=(
        "- tier1.<x>: 字段含义\n"
        "- tier2.<y>: 字段含义\n"
        "- 工具: tool_a / tool_b / tool_c"
    ),
    output_contract=(
        "ExampleReport schema: 字段 1 (类型 + 取值范围), "
        "字段 2 (类型 + 取值范围), reasoning: ≤200字"
    ),
    boundary_rules=(
        "1. [硬规则 1 — 不可被 LLM 覆写]",
        "2. [硬规则 2 — 数据缺失时如何处理]",
        "3. [硬规则 3 — 跨 Agent 边界]",
        "4. [硬规则 4 — 输出格式约束]",
    ),
    failure_modes=(
        "IF tier1.<x> 缺失 → 用 tier2.<y> 兜底, 标记 data_status=partial",
        "IF 工具调用全部失败 → 只读缓存, 降级到中性结论",
        "IF LLM 输出违反 boundary_rules → 硬改回, 记 warning",
    ),
    reject_phrases=(
        "建议买入",
        "目标价",
        "确定利好",
    ),
    few_shot_examples=(
        "正例: [输入] → [期望输出]",
        "反例: [边界场景] → [强制降级输出]",
    ),
)


__all__ = ["AgentSkillSpec"]
