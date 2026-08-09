"""Skill-driven system_message tests (ADR-0018 PR-2a).

覆盖:
- roundtable_engine._compose_system_message 输出含 skill 必填字段
- etf_watchlist_autogen._build_agents 创建 5 个 AssistantAgent
- market_hotspot._worker_specs 返回 5 个 worker spec (market/event/analysis/risk/moderator)
- 子类 system_context 与 extra_contract 正确注入
- skill 缺失字段时 _compose_system_message 仍可用 (降级)
"""

from __future__ import annotations


# ============================================================
# 1. _compose_system_message 输出验证
# ============================================================


def _make_roundtable_subclass():
    """Build a minimal subclass instance for testing _compose_system_message."""
    # Avoid importing the full autogen stack; we only need the helper.
    from advanced_trading_agent.roundtable.roundtable_engine import (
        BaseRoundtableEngine,
    )

    class _Stub(BaseRoundtableEngine):
        def __init__(self):
            pass  # skip BaseRoundtableEngine __init__ (LLM client init)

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


def test_market_hotspot_builds_5_agents() -> None:
    """market_hotspot._worker_specs 必须返回 5 个 worker spec
    (market/event/analysis/risk/moderator), 每个 spec 含
    agent_name/skill_key/view/sys; moderator 的 max_tokens 语义 = 8192.

    (2026-08-08: LangGraph 引擎已废弃 _build_agents, 改用 _worker_specs.)
    """
    from advanced_trading_agent.roundtable.market_hotspot import (
        MarketHotspotRoundtable,
    )

    rt = MarketHotspotRoundtable()
    specs = rt._worker_specs(
        question="光伏板块怎么样",
        trade_date="2026-08-05",
        top_sectors=[{"sector": "光伏"}],
        gainers=[],
        etf_pool=[],
    )
    # 5 个 worker spec; 附带 "_key" 缓存标记 (引擎内部实现, 非 worker)
    worker_keys = set(specs) - {"_key"}
    assert worker_keys == {"market", "event", "analysis", "risk", "moderator"}
    for key in worker_keys:
        spec = specs[key]
        assert spec["agent_name"], f"{key} spec missing agent_name"
        assert spec["skill_key"], f"{key} spec missing skill_key"
        assert spec["view"], f"{key} spec missing view"
        assert spec["sys"], f"{key} spec missing sys"
    # moderator 语义: Auditor_Agent 兼任, max_tokens 更高
    assert specs["moderator"]["agent_name"] == "Auditor_Agent"
    assert specs["moderator"]["skill_key"] == "moderator"
    assert rt._worker_max_tokens("moderator") == 8192
    assert rt._worker_max_tokens("market") == 4096


def test_market_hotspot_worker_prompts_do_not_reintroduce_conflicting_output_rules() -> None:
    """Worker user prompts must defer to versioned skill templates."""
    from advanced_trading_agent.roundtable.market_hotspot import MarketHotspotRoundtable

    rt = MarketHotspotRoundtable()
    state = {
        "question": "半导体板块怎么样",
        "trade_date": "2026-08-08",
        "top_sectors": [{"sector": "半导体", "score": 8}],
        "gainers": [],
        "etf_pool": [{"code": "512480.SH", "name": "半导体ETF", "sector": "半导体"}],
        "reports": {"market": "第一轮报告"},
        "moderator_questions": "Market: 请补充",
    }
    _, round1 = rt._worker_prompt("market", state)
    _, round2 = rt._round2_prompt("market", state)
    assert "正文 ≤200 字" not in round1
    assert "只返回‘数据不足’" in round1
    assert "末尾 Markdown 总结表" not in round2
    assert "respond_template" in round2


def test_market_hotspot_tier1_tier2_views_injected() -> None:
    """_worker_specs 的 market view 注入 tier1.sentiment/tier1.capital,
    analysis view 注入 tier2 动量 (ADR-0027 注入层补数据).

    诊断: worker 按 skill input_contract 找 tier1.sentiment / tier1.capital /
    tier2 字段, 但旧 _worker_specs 视图只有 Top 板块/涨幅榜/ETF 候选池 →
    找不到字段 → 误报缺失 → ADR-0011 NEUTRAL 空推。本测试锁定注入。
    (缓存有无数据都成立 — 空数据也渲染显式缺失标记, 不阻断。)"""
    from advanced_trading_agent.roundtable.market_hotspot import (
        MarketHotspotRoundtable,
    )

    rt = MarketHotspotRoundtable()
    specs = rt._worker_specs(
        question="半导体板块怎么样",
        trade_date="2026-08-08",
        top_sectors=[{"sector": "半导体", "score": 8}],
        gainers=[],
        etf_pool=[{"code": "512480.SH", "name": "半导体ETF", "sector": "半导体"}],
    )
    market_view = specs["market"]["view"]
    assert "## tier1.sentiment" in market_view, "market view 缺 tier1.sentiment 块"
    assert "## tier1.capital" in market_view, "market view 缺 tier1.capital 块"
    analysis_view = specs["analysis"]["view"]
    assert "tier2" in analysis_view or "动量" in analysis_view, (
        "analysis view 缺 tier2 动量块"
    )


# ============================================================
# 4. system_message 含 thinking_template (D 选项核心)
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
