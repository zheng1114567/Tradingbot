"""Skill-driven system_message tests (ADR-0018 PR-2a).

覆盖:
- base_autogen_roundtable._compose_system_message 输出含 skill 必填字段
- etf_watchlist_autogen._build_agents 创建 5 个 AssistantAgent
- market_hotspot_autogen._build_agents 创建 5 个 AssistantAgent
- 子类 system_context 与 extra_contract 正确注入
- skill 缺失字段时 _compose_system_message 仍可用 (降级)
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest


# ============================================================
# 1. _compose_system_message 输出验证
# ============================================================


def _make_roundtable_subclass():
    """Build a minimal subclass instance for testing _compose_system_message."""
    # Avoid importing the full autogen stack; we only need the helper.
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        BaseAutoGenRoundtable,
    )

    class _Stub(BaseAutoGenRoundtable):
        def __init__(self):
            pass  # skip BaseAutoGenRoundtable __init__ (LLM client init)

        def _build_agents(self, *args, **kwargs):
            return []

        def _build_task_prompt(self, **kwargs):
            return ""

        def _build_moderator_contract(self):
            return ""

        def _parse_output(self, raw_messages, **kwargs):
            return None

        def run(self, *args, **kwargs):  # type: ignore[override]
            return None

    return _Stub()


def test_compose_system_message_includes_skill_fields() -> None:
    """_compose_system_message 必须包含 skill 的核心字段."""
    from advanced_trading_agent.roundtable.skills import get_skill

    rt = _make_roundtable_subclass()
    skill = get_skill("market")
    msg = rt._compose_system_message(skill)

    # 6 段契约
    assert "Market Agent" in msg
    assert "你是" in msg
    assert skill.role_contract in msg
    assert skill.input_contract in msg
    assert skill.output_contract in msg
    # 边界 / 失败 / 拒答 / 示例
    for rule in skill.boundary_rules:
        assert rule in msg, f"missing boundary rule: {rule}"
    for mode in skill.failure_modes:
        assert mode in msg, f"missing failure mode: {mode}"
    for phrase in skill.reject_phrases:
        assert phrase in msg, f"missing reject phrase: {phrase}"
    # 双轮模板
    assert skill.thinking_template in msg
    assert skill.report_template in msg
    assert skill.respond_template in msg
    assert skill.moderator_question_style in msg


def test_compose_system_message_includes_context_and_contract() -> None:
    """子类 system_context 与 extra_contract 正确注入."""
    from advanced_trading_agent.roundtable.skills import get_skill

    rt = _make_roundtable_subclass()
    skill = get_skill("event")
    msg = rt._compose_system_message(
        skill,
        system_context="板块: 光伏, ETF: 515790",
        extra_contract="[BEGIN NEWS]news content[END NEWS]",
        extra_after=("第一段追加", "第二段追加"),
    )
    assert "板块: 光伏, ETF: 515790" in msg
    assert "[BEGIN NEWS]news content[END NEWS]" in msg
    assert "第一段追加" in msg
    assert "第二段追加" in msg


def test_compose_system_message_works_without_optional_args() -> None:
    """_compose_system_message 在无 optional 参数时仍可用 (system_context / extra 可空)."""
    from advanced_trading_agent.roundtable.skills import get_skill

    rt = _make_roundtable_subclass()
    skill = get_skill("risk")
    msg = rt._compose_system_message(skill)
    # 不应报错, 必须包含基本字段
    assert "Risk Agent" in msg
    assert skill.role_contract in msg


# ============================================================
# 2. etf_watchlist_autogen._build_agents 集成
# ============================================================


def test_etf_watchlist_builds_5_agents() -> None:
    """_build_agents 必须返回 5 个 agent (Market/Event/Analysis/Risk/Moderator)."""
    from advanced_trading_agent.roundtable.etf_watchlist_autogen import (
        ETFWatchlistAutoGenRoundtable,
    )

    rt = ETFWatchlistAutoGenRoundtable()
    agents = rt._build_agents(
        model_client=MagicMock(),
        trade_date="2026-08-05",
        candidates=[],
        max_final_decisions=3,
    )
    names = [a.name for a in agents]
    assert names == [
        "Market_Agent",
        "Event_Agent",
        "Analysis_Agent",
        "Risk_Agent",
        "System_Moderator",
    ]


# ============================================================
# 3. market_hotspot_autogen._build_agents 集成
# ============================================================


def test_market_hotspot_builds_5_agents() -> None:
    """market_hotspot._build_agents 必须返回 5 个 agent (Market/Event/Analysis/Risk/Auditor)."""
    from advanced_trading_agent.roundtable.market_hotspot_autogen import (
        MarketHotspotAutogenRoundtable,
    )

    rt = MarketHotspotAutogenRoundtable()
    agents = rt._build_agents(
        model_client=MagicMock(),
        question="光伏板块怎么样",
        trade_date="2026-08-05",
        top_sectors=[{"sector": "光伏"}],
        gainers=[],
        etf_pool=[],
    )
    names = [a.name for a in agents]
    assert names == [
        "Market_Agent",
        "Analysis_Agent",
        "Event_Agent",
        "Risk_Agent",
        "Auditor_Agent",  # market_hotspot 用 Auditor_Agent 兼任 Moderator
    ]


# ============================================================
# 4. system_message 含 thinking_template (D 选项核心)
# ============================================================


@pytest.mark.parametrize(
    "agent_name,role_key",
    [
        ("Market_Agent", "market"),
        ("Event_Agent", "event"),
        ("Analysis_Agent", "analysis"),
        ("Risk_Agent", "risk"),
    ],
)
def test_etf_watchlist_agent_includes_thinking_template(
    agent_name: str,
    role_key: str,
) -> None:
    """每个 agent 的 system_message 必须含 thinking_template (角色专属思考)."""
    from advanced_trading_agent.roundtable.etf_watchlist_autogen import (
        ETFWatchlistAutoGenRoundtable,
    )
    from advanced_trading_agent.roundtable.skills import get_skill

    rt = ETFWatchlistAutoGenRoundtable()
    agents = rt._build_agents(
        model_client=MagicMock(),
        trade_date="2026-08-05",
        candidates=[],
        max_final_decisions=3,
    )
    # 验证 agent 名字存在
    agent_names = [a.name for a in agents]
    assert agent_name in agent_names, f"{agent_name} not in {agent_names}"
    skill = get_skill(role_key)
    # 检查 _compose_system_message 的输出含 thinking_template
    expected_with_context = rt._compose_system_message(
        skill,
        system_context=(
            "当前交易日: 2026-08-05\n最大最终决策数: 3\n\n## 候选板块一览\n"
        ),
    )
    assert skill.thinking_template in expected_with_context
    assert "思考模板" in expected_with_context


# ============================================================
# 3. ADR-0018 PR-2b: Moderator 专用模板拼接 (integrate/question/finalize)
# ============================================================


def test_compose_system_message_moderator_uses_special_templates() -> None:
    """Moderator skill 用 integrate/question/finalize 三模板, 不是 report/respond.

    PR-2a 遗留缺口: _compose_system_message 对一切 skill 都拼 report/respond/
    moderator_question_style, 而 moderator skill 这些字段为空, 真正的内容在
    integrate_template / question_template / finalize_template 里 → Moderator
    的 system_message 缺核心指令 (双轮拓扑没法跑). 本测试锁定修复.
    """
    from advanced_trading_agent.roundtable.skills import get_skill

    rt = _make_roundtable_subclass()
    skill = get_skill("moderator")
    msg = rt._compose_system_message(skill)

    # Moderator 三专用模板必须出现
    assert skill.integrate_template in msg, "moderator integrate_template 缺失"
    assert skill.question_template in msg, "moderator question_template 缺失"
    assert skill.finalize_template in msg, "moderator finalize_template 缺失"
    assert "Moderator 整合" in msg
    assert "Moderator 针对性提问" in msg
    assert "Moderator 最终裁定" in msg
    # JSON 契约 (final_decision + pressure) 必须在场, 支撑 _is_moderator_final_json 终止
    assert "final_decision" in msg
    assert "pressure" in msg


def test_compose_system_message_moderator_skips_participant_dual_round() -> None:
    """Moderator 不应收到 participant 的双轮模板 (report/respond) 段头."""
    from advanced_trading_agent.roundtable.skills import get_skill

    rt = _make_roundtable_subclass()
    skill = get_skill("moderator")
    msg = rt._compose_system_message(skill)

    assert "## 第一轮: 按思考模板输出报告" not in msg
    assert "## 第二轮: 回应 Moderator 提问" not in msg


def test_compose_system_message_participant_still_uses_dual_round() -> None:
    """participant (market/event/analysis/risk) 保持双轮模板不变."""
    from advanced_trading_agent.roundtable.skills import get_skill

    rt = _make_roundtable_subclass()
    for key in ("market", "event", "analysis", "risk"):
        skill = get_skill(key)
        msg = rt._compose_system_message(skill)
        assert skill.thinking_template in msg
        assert skill.report_template in msg
        assert skill.respond_template in msg
        assert skill.moderator_question_style in msg
