"""Agent role specs and reusable prompt rules.

The specs centralize each agent's role contract plus a v2 6-section prompt
blueprint (role / input / output / boundary / failure / reject) plus a few-shot
example list. v2 fields all carry defaults so old call sites keep working.

v2 spec sections (all optional, all defaulted to "" or ()):

1. role_contract       — 1-3 sentences, "I am ... / I do not ...".
2. input_contract      — what data/tools this agent consumes.
3. output_contract     — what schema this agent produces.
4. boundary_rules      — hard rules that can never be violated.
5. failure_modes       — IF X THEN Y deterministic fallbacks.
6. reject_phrases      — phrases the LLM is forbidden from saying.
7. few_shot_examples   — short positive/negative examples.
8. version             — semantic version of this spec (start at 1.0.0).
9. description         — one-line purpose (used in audit logs).

Adoption plan: in v2.x, callers (create_*_agent) keep reading ``react_prompt``
unchanged. v3.x will switch ``build_react_prompt(skill)`` to compose react_prompt
from the 6 sections automatically.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..tool_nodes.registry import get_allowed_tool_names


_AGENT_KEY_ALIASES: dict[str, str] = {
    "memory": "memory",
}


# ============================================================
# v2 dataclass — keeps all v1 fields, adds 9 defaulted fields
# ============================================================


@dataclass(frozen=True)
class AgentSkillSpec:
    """Prompt contract for one project agent (v2 schema)."""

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
    # ── v2 (round-2 revision) — voting weight for 4 席圆桌 ──
    # ADR-0009 v2 §决策 1 + issue 0004: 4 个圆桌 Agent 加 weight 字段
    # H/P/U/R = Hedger 0.20 / Policy 0.15 / Unlocks 0.15 / Risk 0.05
    # 其他 6 个 Round 1 Agent (market / event / analysis / backtest /
    # industry_quality / etf_microstructure) 默认 0.0 = 不投票, 只前序 evidence
    # issue 0002 例外: industry_quality 因 Q1 拍板降级 weight=0.10 (评审建议)
    # 注意: industry_quality **不**在 4 席圆桌里, 这个 weight 是"软影响"标记
    #       而非实际投票权重 (供 audit / 校准指标引用)
    weight: float = 0.0


# ============================================================
# v2 prompt builder (helper, not yet wired into runtime)
# ============================================================


def build_react_prompt_v2(skill: AgentSkillSpec) -> str:
    """Compose a richer react_prompt from the 6 sections.

    Used by create_*_agent in v3.x. Kept here for early callers to opt in.
    """
    parts: list[str] = [skill.role_contract or skill.fallback_system_prompt]
    if skill.input_contract:
        parts.append("\n## 你要看\n" + skill.input_contract)
    if skill.output_contract:
        parts.append("\n## 你要输出\n" + skill.output_contract)
    if skill.boundary_rules:
        rules = "\n".join(f"- {r}" for r in skill.boundary_rules)
        parts.append("\n## 硬边界（违反必拒答）\n" + rules)
    if skill.failure_modes:
        modes = "\n".join(f"- {m}" for m in skill.failure_modes)
        parts.append("\n## 失败兜底\n" + modes)
    if skill.reject_phrases:
        phrases = " / ".join(skill.reject_phrases)
        parts.append(f"\n## 禁止说\n{phrases}")
    if skill.few_shot_examples:
        shots = "\n".join(f"- {s}" for s in skill.few_shot_examples)
        parts.append("\n## 示例\n" + shots)
    return "\n".join(parts)


# ============================================================
# ───────────────────────────────────────────────────────────────
# agent role specs (ADR-0017 refactor/remove-ticker-path)
#
# 4 ReAct agents (market/event/analysis/backtest) were removed because
# ticker 单票分析路径 is dead code (web 路由层显式拒绝 ticker 输入).
# Remaining 9 keys will be removed in PR-B ~ PR-E.
# ───────────────────────────────────────────────────────────────


AGENT_SKILLS: dict[str, AgentSkillSpec] = {
    # ── 1. risk ────────────────────────────────────────────
    "memory": AgentSkillSpec(
        key="memory",
        display_name="Memory Agent",
        version="2.0.0",
        description="历史决策 + 事后复盘 + 延迟反思",
        fallback_system_prompt="你是交易系统复盘员，只做事后归因，不改写历史决策。",
        react_prompt=(
            "你是交易系统复盘员，只做事后归因，不改写历史决策。"
            "你需要简洁 JSON 输出 lesson 字段。"
        ),
        roundtable_focus="历史命中率、延迟反思、校准信号",
        role_contract=(
            "你是 Memory Agent, 负责『历史决策存储 + 事后归因 + 校准信号』。"
            "不改写历史决策、不补造结果、只做客观归因。"
        ),
        input_contract=(
            "- 历史决策 entry (含 decision_data)\n"
            "- 事后收益 outcome (含 horizon_days / absolute_return / excess_return)\n"
            "- 命中状态 hit: bool"
        ),
        output_contract=(
            "JSON {lesson: str, calibration_signal: str|None} "
            "lesson ≤ 200字, 必须基于已发生数据, 不得预测未来. "
            "v2 修订（ADR-0011 §决策 5）— NEUTRAL 决策 → 跳过 signal_attribution 桶, "
            "不更新 hit rate, 仅记 event 用于 NEUTRAL 占比统计"
        ),
        boundary_rules=(
            "1. 不得改写历史决策, 不得补造结果",
            "2. 归因必须基于已发生数据, 不得预测未来",
            "3. 同时考虑成功样本和失败样本, 不得只列单边",
            "4. 校准信号只在样本 ≥ 30 时输出, 否则 calibration_signal=null",
        ),
        failure_modes=(
            "IF outcome 缺失 → 返回确定性 lesson, 不调 LLM",
            "IF LLM 调用失败 → 退化为 deterministic_lesson, 标记 calibration_signal=null",
            "IF 样本 < 5 → 不输出 calibration_signal",
        ),
        reject_phrases=(
            "下次会",
            "建议调整",
            "修改决策",
            "覆盖记录",
        ),
        few_shot_examples=(
            "正例: 命中+超额 +3% → lesson='因子动量在低拥挤度下有效', calibration_signal='ok'",
            "反例: 未命中 → lesson='该信号在该拥挤度下失效', calibration_signal='downgrade'",
        ),
    ),
    # ── 11. report (新增占位, 不调 LLM) ──────────────────
    "data_prep": AgentSkillSpec(
        key="data_prep",
        display_name="DataPrep Agent",
        version="1.0.0",
        description="数据准备指挥者: 检查覆盖 → 触发确定性采集 → 输出准备就绪报告",
        fallback_system_prompt=(
            "你是 DataPrep Agent, 钱盾·圆桌的数据准备指挥者。"
            "检查数据覆盖 → 不足则触发确定性采集 → 汇总成准备就绪报告。"
            "只用白名单工具, 禁止直接调数据供应商; 数据不足必须 insufficient + gaps, 禁止编造。"
        ),
        react_prompt=(
            "你是 DataPrep Agent, 钱盾·圆桌的数据准备指挥者。"
            "检查数据覆盖 → 不足则触发确定性采集 → 汇总成准备就绪报告。"
            "只用白名单工具, 禁止直接调数据供应商; 数据不足必须 insufficient + gaps, 禁止编造。"
        ),
        roundtable_focus="数据准备, 不参与圆桌投票",
        role_contract=(
            "你是 DataPrep Agent, 数据准备指挥者。"
            "检查数据覆盖, 不足则触发确定性采集, 输出 DataPrepReport"
            "(status=ready|degraded|insufficient)。"
        ),
        input_contract=(
            "- question: 用户问题\n"
            "- trade_date: 交易日\n"
            "- 工具: check_cache_readiness / check_data_health / "
            "trigger_data_collection / get_coverage_report"
        ),
        output_contract=(
            "DataPrepReport: status(ready|degraded|insufficient), "
            "coverage_score(int 0-100), domains_covered, gaps, degraded, summary"
        ),
        boundary_rules=(
            "1. 只用白名单工具, 禁止直接调数据供应商",
            "2. 数据不足必须 insufficient + gaps, 禁止编造",
            "3. 采集后复查覆盖再定稿",
            "4. 不参与圆桌投票, 只服务数据准备段",
        ),
        failure_modes=(
            "IF LLM 未产出报告 → 上层直接报错 (ADR-0019)",
            "IF 多次采集仍不足 → insufficient",
            "IF 工具异常 → 报告 degraded 并说明",
        ),
        reject_phrases=(
            "我估计数据是",
            "大约有 500 条",
            "直接调用 akshare",
        ),
        few_shot_examples=(
            "正例: 检查覆盖发现缺口(northbound) → 触发采集 → 复查就绪 → ready",
            "反例: 没采集就输出 ready 并编造覆盖数",
        ),
    ),
    # ── end specialists ────────────────────────────────────
}


# ============================================================
# 圆桌通用规则 (v2 扩展: 5 → 12 条)
# ============================================================


ROUNDTABLE_RULES: tuple[str, ...] = (
    "1. 只能引用自己的 AgentContext、DATA_AGENT_BRIEF 和你已有的报告。",
    "2. 只能引用自己的 AgentContext 中的数据字段；不要替其他 Agent 解释其私有证据。",
    '3. 如果证据缺失，必须明确说"数据不足"，不得补造外部数据。',
    "4. 必须回应矛盾点，并说明对最终裁定的影响: upgrade/neutral/downgrade。",
    "5. 引用共享证据板时使用 [ev_xxxxx] ID，以方便 Moderator 追溯。",
    "6. Risk Manager 只能输出 neutral 或 downgrade；硬风控失败时必须明确 veto。",
    # ── v2 新增规则 ──
    "7. 证据等级 = 社交传闻 → 不得输出 recommend, 最多 downgrade。",
    "8. 工具调用失败 ≥ 2 次 → 切降级模式（直接读 tier1/tier2, 标记 data_status=partial）。",
    "9. LLM 输出的 position_cap > 硬规则映射值 → 硬改回, 记 warning 到 self_check。",
    "10. 圆桌发言必须以 'role=XXX' 开头（与 display_name 一致）, 否则丢弃。",
    "11. 跨轮次引用必须用 [ev_xxxxx], 禁止裸字符串; 引用不存在 ID → 拒答。",
    "12. 单轮发言 token 预算 ≤ 2000, 圆桌全程 token 预算 ≤ 15000; 超限截断。",
)


# ============================================================
# helpers
# ============================================================


def get_agent_skill(agent_key: str) -> AgentSkillSpec:
    """Return the prompt contract for an agent key."""
    normalized = normalize_agent_key(agent_key)
    if normalized not in AGENT_SKILLS:
        raise KeyError(f"Unknown agent skill: {agent_key}")
    return AGENT_SKILLS[normalized]


def normalize_agent_key(agent_key: str) -> str:
    """Normalize display names such as HotMoney into registry keys."""
    normalized = agent_key.strip().replace(" Agent", "").replace(" Specialist", "")
    normalized = normalized.replace(" ", "_").replace("-", "_").lower()
    return _AGENT_KEY_ALIASES.get(normalized, normalized)


def list_agent_keys() -> tuple[str, ...]:
    """Return all registered agent keys (stable order)."""
    return tuple(AGENT_SKILLS.keys())


def require_full_v2_spec(skill: AgentSkillSpec) -> list[str]:
    """Validate that a v2 spec has the 6 sections populated.

    Used by tests and runtime audits. Returns the list of missing section names.
    """
    missing: list[str] = []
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
    return missing


def build_roundtable_system_message(
    *,
    agent: str,
    report: str,
    evidence: str,
    shared_evidence: str,
    evidence_board: list[Any],
    char_limit: int,
) -> str:
    """Build the Round 2 scoped system message from the shared skill rules."""
    skill = get_agent_skill(agent)
    allowed_tools = ", ".join(get_allowed_tool_names(skill.key))
    rules = "\n".join(f"{rule}" for rule in ROUNDTABLE_RULES)
    return f"""你是 {skill.display_name}，参加 Round 2 圆桌会议。
你的唯一身份是 {skill.display_name}；禁止自称或扮演其他 Agent、Moderator、System、Risk Manager 或 Portfolio Manager。
回复第一行必须写: role={skill.display_name}。

{v2_role_block(skill)}

边界规则 (Roundtable Rules):
{rules}

关注范围: {skill.roundtable_focus}

允许使用的工具:
{allowed_tools}

DATA_AGENT_BRIEF:
{shared_evidence[:char_limit]}

AgentContext:
{evidence[:char_limit]}

既有报告:
{report[:char_limit]}
"""


def v2_role_block(skill: AgentSkillSpec) -> str:
    """Format a spec's v2 role_contract + boundary_rules for system messages."""
    parts: list[str] = []
    if skill.role_contract:
        parts.append(f"## 角色契约\n{skill.role_contract}")
    if skill.boundary_rules:
        rules = "\n".join(f"- {r}" for r in skill.boundary_rules)
        parts.append(f"\n## 硬边界\n{rules}")
    if skill.reject_phrases:
        phrases = " / ".join(skill.reject_phrases)
        parts.append(f"\n## 禁止说\n{phrases}")
    return "\n".join(parts) if parts else ""
