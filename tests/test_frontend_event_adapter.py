"""Unit tests for the frontend SSE event adapter (console.py).

Covers ``_frontend_verdict_card`` / ``_frontend_agent_evidence`` /
``_adapt_frontend_events`` — the translation layer between backend
roundtable events and the chat-first SSE contract consumed by main.js +
timeline.js (spec 2026-08-06, audit 2026-08-07 §7.1 P2 gap).
"""

from __future__ import annotations

from advanced_trading_agent.web.console import (
    _adapt_frontend_events,
    _frontend_agent_evidence,
    _frontend_verdict_card,
)


# --- _frontend_verdict_card: 真实 Moderator 终裁优先 ---


def test_verdict_card_reads_real_final_decision():
    """ADR-0018: metadata.final_decision/pressure 透传时优先于启发式."""
    ev = {
        "type": "verdict",
        "text": "## 裁定\n看好科创芯片。",
        "metadata": {"final_decision": "WATCH", "pressure": "neutral"},
    }
    card = _frontend_verdict_card(
        ev,
        etf_items=[],
        etf_warnings=[],
        stance_items=[],
        risk_veto=False,
        risk_veto_alts=[],
    )
    assert card["decision"] == "WATCH"
    assert card["pressure"] == "neutral"
    assert card["confidence"] == 0.75


def test_verdict_card_reads_reject_with_downgrade():
    ev = {
        "type": "verdict",
        "text": "风险过高",
        "metadata": {"final_decision": "REJECT", "pressure": "downgrade"},
    }
    card = _frontend_verdict_card(
        ev,
        etf_items=[{"code": "588000.SH"}],
        etf_warnings=[],
        stance_items=[],
        risk_veto=False,
        risk_veto_alts=[],
    )
    assert card["decision"] == "REJECT"
    assert card["pressure"] == "downgrade"
    assert card["confidence"] == 0.9


def test_verdict_card_falls_back_to_heuristic_without_metadata():
    """无真实终裁字段 (旧路径) → 回落启发式, 行为不变."""
    ev = {"type": "verdict", "text": "t", "metadata": {}}
    card = _frontend_verdict_card(
        ev,
        etf_items=[{"code": "588000.SH", "name": "科创"}],
        etf_warnings=[],
        stance_items=[],
        risk_veto=False,
        risk_veto_alts=[],
    )
    assert card["decision"] == "RECOMMEND"
    assert card["pressure"] == "upgrade"
    assert card["confidence"] == 0.75


def test_verdict_card_auditor_json_missing_never_recommends_from_items():
    """缺有效 Auditor JSON 时, ETF items 不能把裁定启发式抬成 RECOMMEND."""
    ev = {"type": "verdict", "text": "t", "metadata": {}}
    card = _frontend_verdict_card(
        ev,
        etf_items=[{"code": "588000.SH", "name": "科创"}],
        etf_warnings=["auditor_json_missing"],
        stance_items=[{"agent": "Market", "stance": "watch"}],
        risk_veto=False,
        risk_veto_alts=[],
    )
    assert card["decision"] == "NEUTRAL"
    assert card["pressure"] == "neutral"
    assert card["confidence"] == 0.5


def test_verdict_card_risk_veto_force_reject():
    ev = {"type": "verdict", "text": "t", "metadata": {}}
    card = _frontend_verdict_card(
        ev,
        etf_items=[],
        etf_warnings=[],
        stance_items=[],
        risk_veto=True,
        risk_veto_alts=[{"code": "159915.SZ", "name": "创业"}],
    )
    assert card["decision"] == "REJECT"
    assert card["pressure"] == "downgrade"
    assert [s["up"] for s in card["sources"]] == [False]


# --- _frontend_agent_evidence: role 归一化 ---


def test_agent_evidence_role_normalization():
    """Event_Agent 发言 → role=event; Auditor → analysis (moderator 另有名)."""
    ev = {
        "role": "Event_Agent",
        "text": "事件面: 政策利好",
        "ts": "2026-08-08T00:00:00Z",
    }
    out = _frontend_agent_evidence(ev)
    assert out["role"] == "event"
    assert out["stance"] == "NEUTRAL"
    assert "政策利好" in out["summary"]

    ev = {"role": "Moderator", "text": "汇总", "ts": ""}
    assert _frontend_agent_evidence(ev)["role"] == "moderator"
    ev = {"role": "Risk_Agent", "text": "风险", "ts": ""}
    assert _frontend_agent_evidence(ev)["role"] == "risk"


def test_agent_evidence_extracts_explicit_evidence_ids():
    ev = {
        "role": "Market_Agent",
        "text": "role=Market\n[ev_sector_001] 半导体评分 8.5; [ev_gainer_002] 龙一涨幅。",
        "ts": "",
    }
    out = _frontend_agent_evidence(ev)
    assert out["sources"] == ["ev_sector_001", "ev_gainer_002"]


def test_agent_evidence_has_role_fallback_source_when_model_omits_ids():
    ev = {"role": "Event_Agent", "text": "事件面暂无新闻数据", "ts": ""}
    out = _frontend_agent_evidence(ev)
    assert out["sources"] == ["ev_news_context"]


def test_agent_evidence_event_json_only_gets_readable_fallback():
    ev = {"role": "Event_Agent", "text": "{}", "ts": ""}
    out = _frontend_agent_evidence(ev)
    assert out["role"] == "event"
    assert "Event Agent" in out["summary"]
    assert "数据不足" in out["summary"]
    assert out["sources"] == ["ev_news_context"]


def test_agent_evidence_json_summary_is_preserved():
    ev = {
        "role": "Event_Agent",
        "text": '{"agent":"Event","stance":"neutral","summary":"无新闻支撑, 维持观察"}',
        "ts": "",
    }
    out = _frontend_agent_evidence(ev)
    assert out["summary"] == "无新闻支撑, 维持观察"


# --- _adapt_frontend_events: 事件流翻译 ---


def test_adapt_emits_conversation_started_once_then_agent_evidence():
    events = [
        {"type": "agent_speak", "role": "Market_Agent", "text": "市场面", "ts": "t1"},
        {"type": "agent_speak", "role": "Event_Agent", "text": "事件面", "ts": "t2"},
    ]
    out = list(_adapt_frontend_events(events))
    types = [e["type"] for e in out]
    assert types == [
        "conversation_started",
        "round_divider",
        "agent_evidence",
        "agent_evidence",
    ]
    assert out[2]["role"] == "market"
    assert out[3]["role"] == "event"
    assert out[3]["summary"] == "事件面"


def test_adapt_verdict_yields_verdict_then_final_reply():
    events = [
        {
            "type": "etf_recommendation",
            "items": [{"code": "588000.SH", "name": "科创芯片"}],
            "warnings": ["w1"],
        },
        {
            "type": "verdict",
            "text": "## 结论\n看多。",
            "metadata": {"final_decision": "RECOMMEND", "pressure": "upgrade"},
        },
    ]
    out = list(_adapt_frontend_events(events))
    verdict = next(e for e in out if e["type"] == "verdict")
    assert verdict["decision"] == "RECOMMEND"
    assert verdict["pressure"] == "upgrade"
    final = next(e for e in out if e["type"] == "final_reply")
    assert "科创芯片" in final["recommendations"]
    assert "w1" in final["risk_warnings"]


# --- 2026-08-08: round 标注修复 (双轮分段) ---


def test_adapt_rounds_advance_after_full_team_speaks():
    # Round 1: 5 个不同 agent 发言 → 全部 round=1
    agents = [
        "Market Agent",
        "Event Agent",
        "Analysis Agent",
        "Risk Agent",
        "Auditor Agent",
    ]
    events = [
        {
            "type": "agent_speak",
            "agent": a,
            "role": a,
            "text": f"发言 {a}",
            "ts": f"t{i}",
        }
        for i, a in enumerate(agents)
    ]
    # Round 2: Market 再次发言 → 应推进到 round=2
    events.append(
        {
            "type": "agent_speak",
            "agent": "Market Agent",
            "role": "Market Agent",
            "text": "二轮回应",
            "ts": "t9",
        }
    )
    out = list(_adapt_frontend_events(events))
    evs = [e for e in out if e["type"] == "agent_evidence"]
    assert len(evs) == 6
    assert all(e["round"] == 1 for e in evs[:5])
    assert evs[5]["round"] == 2  # 第二轮 Market 回应
    dividers = [e for e in out if e["type"] == "round_divider"]
    assert [d["round"] for d in dividers] == [1, 2]  # 两个 divider


def test_adapt_token_stream_attaches_round():
    events = [
        {"type": "agent_token", "agent": "Market Agent", "text": "市"},
        {"type": "agent_token", "agent": "Market Agent", "text": "场"},
        {
            "type": "agent_speak",
            "agent": "Market Agent",
            "role": "Market Agent",
            "text": "市场",
            "ts": "t1",
        },
        {"type": "agent_token", "agent": "Event Agent", "text": "事"},
        {
            "type": "agent_speak",
            "agent": "Event Agent",
            "role": "Event Agent",
            "text": "事件",
            "ts": "t2",
        },
    ]
    out = list(_adapt_frontend_events(events))
    toks = [e for e in out if e["type"] == "agent_token"]
    assert all(e["round"] == 1 for e in toks)  # 第一轮 token 均 round=1
    evs = [e for e in out if e["type"] == "agent_evidence"]
    assert evs[0]["round"] == 1


def test_adapt_interleaved_tokens_do_not_spam_dividers():
    # 并行 worker 的 token 交错出现: 轮次只由 agent_speak 推进,
    # token 不触发 round_divider (曾实测刷屏 200+ 次 round=2)。
    agents = ["Market Agent", "Event Agent", "Analysis Agent", "Risk Agent", "Auditor Agent"]
    events: list[dict] = []
    for i, a in enumerate(agents):
        events += [
            {"type": "agent_token", "agent": a, "text": "x"},
            {"type": "agent_token", "agent": a, "text": "y"},
            {"type": "agent_speak", "agent": a, "role": a, "text": f"发言{i}", "ts": f"t{i}"},
        ]
    # Round 2: Market 再次完整发言
    events.append(
        {"type": "agent_token", "agent": "Market Agent", "text": "z"}
    )
    events.append(
        {"type": "agent_speak", "agent": "Market Agent", "role": "Market Agent", "text": "二轮", "ts": "t9"}
    )
    out = list(_adapt_frontend_events(events))
    dividers = [e for e in out if e["type"] == "round_divider"]
    assert [d["round"] for d in dividers] == [1, 2]  # 恰好两个, 不刷屏
    evs = [e for e in out if e["type"] == "agent_evidence"]
    assert evs[0]["round"] == 1 and evs[-1]["round"] == 2


def test_adapt_error_passthrough():
    out = list(_adapt_frontend_events([{"type": "error", "message": "boom"}]))
    assert out[-1] == {"type": "error", "message": "boom"}
    # 未知事件静默丢弃 (agent_done / intent_meta 等不进前端)
    out = list(_adapt_frontend_events([{"type": "agent_done", "agent": "x"}]))
    assert out == []


def test_adapt_skips_machine_json_speak():
    # 2026-08-08: 结构化终裁 JSON (机读) 不渲染 agent_evidence —
    # 双通道下避免两条 Moderator 终裁 (长报告 + JSON summary 重复)。
    events = [
        {"type": "agent_speak", "agent": "Market Agent", "role": "Market Agent", "text": "第一轮", "ts": "t1"},
        {
            "type": "agent_speak",
            "agent": "Auditor Agent",
            "role": "Auditor Agent",
            "text": '{"summary": "机读"}',
            "ts": "t2",
            "machine_json": True,  # 结构化终裁
        },
    ]
    out = list(_adapt_frontend_events(events))
    evs = [e for e in out if e["type"] == "agent_evidence"]
    assert len(evs) == 1
    assert evs[0]["role"] == "market"  # machine_json 的 Auditor 被跳过
    assert all(e["type"] != "agent_evidence" or "机读" not in e.get("summary", "") for e in out)


def test_adapt_maps_build_cache_progress_to_data_prep():
    """数据未采集好时, build_cache_progress → data_prep_progress (前端显示“正在采集数据”)."""
    out = list(
        _adapt_frontend_events(
            [{"type": "build_cache_progress", "msg": "补齐板块缓存中"}]
        )
    )
    assert out[0]["type"] == "conversation_started"
    progress = next(e for e in out if e["type"] == "data_prep_progress")
    assert "正在采集数据" in progress["message"]
    assert "板块缓存" in progress["message"]

    # 无 msg 时仍给出占位提示
    out = list(_adapt_frontend_events([{"type": "build_cache_progress"}]))
    progress = next(e for e in out if e["type"] == "data_prep_progress")
    assert "正在采集数据" in progress["message"]


def test_adapt_maps_tool_call_to_tool_activity():
    """ADR-0027: worker 工具请求事件 (tool_call) → tool_activity, calls 透传."""
    ev = {
        "type": "tool_call",
        "agent": "Market_Agent",
        "calls": [{"tool": "get_sector_rank", "status": "call"}],
    }
    out = list(_adapt_frontend_events([ev]))
    assert out[0]["type"] == "conversation_started"
    activity = next(e for e in out if e["type"] == "tool_activity")
    assert activity["agent"] == "market"
    assert activity["calls"] == [{"tool": "get_sector_rank", "status": "call"}]
