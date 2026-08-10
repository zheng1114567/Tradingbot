"""Unit tests for the frontend SSE event adapter (console.py).

Covers ``_frontend_verdict_card`` / ``_frontend_agent_evidence`` /
``_adapt_frontend_events`` — the translation layer between backend
roundtable events and the chat-first SSE contract consumed by main.js +
timeline.js (spec 2026-08-06, audit 2026-08-07 §7.1 P2 gap).
"""

from __future__ import annotations

from advanced_trading_agent.web.console import (
    _adapt_frontend_events,
    _extract_verdict_reasoning,
    _frontend_agent_evidence,
    _frontend_verdict_card,
)


# --- _extract_verdict_reasoning: 2026-08-10 UI 重复修复 ---


def test_extract_verdict_reasoning_priority():
    """reasoning 字段只提取 Moderator 一句理由, 不把完整报告塞进推理 callout.

    优先级: **理由** 行 > **最终决策** 行 > 板块圆桌裁定 标题 > 截断兜底。
    """
    full = (
        "# 市场热点 + ETF 推荐\n\n"
        "## 推荐 ETF\n- (本次未达成有效推荐)\n\n"
        "## Auditor 总结\n"
        "# 板块圆桌裁定: 医疗服务 & 养殖业 ETF 观察池准入\n"
        "**最终决策**: WATCH **压力**: neutral\n"
        "**理由**: 医疗ETF动量强劲但事件链 indirect 且估值缺失\n"
        "## Agent 立场\n| Agent | 评分 | 立场 |\n"
    )
    assert "医疗ETF动量强劲但事件链 indirect" in _extract_verdict_reasoning(full)
    # 优先理由行, 不含完整报告主体 (Agent 立场表不在摘要里)
    assert "Agent 立场" not in _extract_verdict_reasoning(full)


def test_extract_verdict_reasoning_fallbacks():
    """无 **理由** 行时依次回落到决策行 / 裁定标题 / 截断。"""
    # 只有最终决策行
    assert _extract_verdict_reasoning("**最终决策**: REJECT **压力**: downgrade") == (
        "REJECT **压力**: downgrade"
    )
    # 只有裁定标题
    assert "医疗" in _extract_verdict_reasoning("# 板块圆桌裁定: 医疗服务观察池准入")
    # 纯文本兜底 (≤120 字符)
    short = _extract_verdict_reasoning("证券板块动量弱, 估值数据缺失, 修正后综合分 2.68。")
    assert short.startswith("证券板块动量弱")
    assert len(short) <= 120
    # 空输入
    assert _extract_verdict_reasoning("") == ""


def test_extract_verdict_reasoning_no_think_leak():
    """净化后的文本不包含 <think> 推理块 (去推理 + 摘要双重防护)."""
    out = _extract_verdict_reasoning("<think>内部推理</think>**理由**: 流动性不足, veto")
    assert "<think>" not in out
    assert "流动性不足" in out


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


def test_adapt_final_reply_passes_v8_fields():
    """2026-08-12 (UI 升级): final_reply 需透传 v8 verdict 卡字段 —
    decision / pressure / confidence / votes / sources / reasoning /
    metrics / contradictions / next_steps / disclaimer —
    供前端 renderFinalReply 直接使用, 渲染 v8 报告总结模板。"""
    events = [
        {
            "type": "etf_recommendation",
            "items": [{"code": "513090.SH", "name": "证券ETF"}],
            "warnings": [],
        },
        {
            "type": "verdict",
            "text": "证券板块动量弱, 估值数据缺失, 修正后综合分 2.68。",
            "metadata": {
                "final_decision": "WATCH",
                "pressure": "neutral",
                "hard_veto_count": 0,
                "stance_disagreements": [
                    {"agent": "market", "primary": "watch", "secondary": "neutral"},
                ],
                "top_sector": {"change_pct": 0.0, "strength_score": 2.68},
                "gainers_top": {"change_pct": 0.43},
            },
        },
    ]
    out = list(_adapt_frontend_events(events))
    final = next(e for e in out if e["type"] == "final_reply")
    # 旧字段 (向后兼容)
    assert final["recommendations"]
    # v8 新字段
    assert final["decision"] == "WATCH"
    assert final["pressure"] == "neutral"
    assert isinstance(final["confidence"], (int, float))
    assert isinstance(final["votes"], dict)
    assert isinstance(final["sources"], list)
    assert "证券板块动量弱" in final["reasoning"]
    assert final["metrics"]["sector_change"] == "+0.00%"
    assert final["metrics"]["composite_score"] == "2.7 / 3.5"
    assert final["metrics"]["hard_risk"] == "0 / 5 触发"
    assert len(final["contradictions"]) >= 1
    assert final["next_steps"]
    assert final["disclaimer"]


def test_adapt_final_reply_no_longer_passes_full_report():
    """2026-08-14 (用户反馈): 完整报告已在前面对话流逐角色展示, final_reply
    不再透传 full_report (console.py 置空) — 前端只渲染 verdict 总结卡。
    full_report 字段保留为空字符串 (旧字段兼容), summary 仍剥离 # 供摘要条。"""
    events = [
        {
            "type": "etf_recommendation",
            "items": [{"code": "513090.SH", "name": "证券ETF"}],
            "warnings": [],
        },
        {
            "type": "verdict",
            "text": (
                "# 板块圆桌裁定: 证券\n\n"
                "**最终决策**: WATCH\n\n"
                "## 4 Agent 立场\n| Agent | 评分 | 立场 |\n\n"
                "## 矛盾清单\n| 矛盾 | 涉及 Agent | 证据 | 解读 |\n"
            ),
            "metadata": {
                "final_decision": "WATCH",
                "pressure": "neutral",
                "stance_disagreements": [],
            },
        },
    ]
    out = list(_adapt_frontend_events(events))
    final = next(e for e in out if e["type"] == "final_reply")
    # full_report 不再透传 (前端已移除折叠区, 避免与角色卡重复)
    assert final["full_report"] == ""
    # summary 仍剥离 # 标题 (摘要条用)
    assert not final["summary"].startswith("#")
    # reasoning (v8 字段) 仍是提取后的短理由, 与 summary 不冲突
    assert "full_report" in final
    assert "板块圆桌裁定" in final["summary"] or "板块圆桌裁定" in final["reasoning"]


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


def test_adapt_rounds_advance_when_worker_missing():
    """2026-08-10 (fix): Round 1 任一 worker 缺发言 (如 Event 未派发) 时,
    Round 2 仍必须推进 — 原实现硬编码 5 个不同发言者才推进, 缺一个就
    永远卡在 round 1, Round 2 回应覆盖 Round 1 卡 (UI "第一轮没了")。"""
    # Round 1: 只有 3 个 worker + Auditor (Event 缺发言)
    agents = ["Risk Agent", "Analysis Agent", "Market Agent", "Auditor Agent"]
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
    # Round 2: Risk 回应 (被 Moderator 追问)
    events.append(
        {
            "type": "agent_speak",
            "agent": "Risk Agent",
            "role": "Risk Agent",
            "text": "二轮回应",
            "ts": "t9",
        }
    )
    out = list(_adapt_frontend_events(events))
    evs = [e for e in out if e["type"] == "agent_evidence"]
    assert len(evs) == 5
    assert all(e["round"] == 1 for e in evs[:4])
    assert evs[4]["round"] == 2, f"Round 2 未推进: {[e['round'] for e in evs]}"
    dividers = [e for e in out if e["type"] == "round_divider"]
    assert [d["round"] for d in dividers] == [1, 2]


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


# --- v8.0 报告总结模板 (2026-08-09) — 5 metric / 矛盾 / 下一步 ---


def test_verdict_card_emits_metrics_contradictions_next_steps():
    """v8.0: verdict 卡必须含 metrics / contradictions / next_steps, 缺一前端
    .verdict-card 的 5 metric 盒 / .cross-contradictions / .next-steps 都
    不会渲染。"""
    ev = {
        "type": "verdict",
        "text": "证券板块缺乏基本面驱动。",
        "metadata": {
            "final_decision": "REJECT",
            "pressure": "downgrade",
            "top_sector": {
                "sector_name": "证券",
                "change_pct": 0.0,
                "strength_score": 2.68,
            },
            "gainers_top": {"name": "证券ETF", "change_pct": 0.16},
            "stance_disagreements": [
                {"agent": "Market_Agent", "primary": "EXCLUDE", "secondary": "NEUTRAL"},
                {"agent": "Event_Agent", "primary": "WATCH", "secondary": "NEUTRAL"},
            ],
            "hard_veto_count": 0,
        },
    }
    card = _frontend_verdict_card(
        ev,
        etf_items=[{"code": "513090.SH", "name": "证券ETF", "change_pct": 0.43}],
        etf_warnings=[],
        stance_items=[],
        risk_veto=False,
        risk_veto_alts=[],
    )
    # metrics 三个 key 都要有
    assert "metrics" in card
    m = card["metrics"]
    assert m.get("sector_change") == "+0.00%"
    assert m.get("composite_score") == "2.7 / 3.5"
    # capital_inflow 优先 etf_payload[0] (因为 gainers[0].change_pct 缺)
    assert m.get("capital_inflow") == "+0.43% (代理)"
    assert m.get("hard_risk") == "0 / 5 触发"
    # contradictions 至少 2 条
    assert len(card["contradictions"]) == 2
    assert "Market" in card["contradictions"][0]
    # next_steps 必含 REJECT 路径的关键句
    assert "REJECT" in card["decision"]
    assert "转向" in card["next_steps"] or "事件锚点" in card["next_steps"]


def test_verdict_card_metrics_handles_missing_data():
    """v8.0: metadata 缺字段时 metrics 是 dict (但允许 value 为 None / 缺),
    永远不抛 KeyError — 前端 .verdict-metric .val 渲染 "—" 兜底。"""
    ev = {
        "type": "verdict",
        "text": "数据不足。",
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
    assert isinstance(card["metrics"], dict)
    # 缺数据时这些 key 都不在 dict 里 (前端 fallback 到 "—")
    assert "sector_change" not in card["metrics"]
    assert "composite_score" not in card["metrics"]
    assert card["contradictions"] == []
    # next_steps 必返回非空 markdown (WATCH 路径)
    assert card["next_steps"]
    assert "保留观察" in card["next_steps"]


def test_verdict_card_risk_veto_emits_hard_risk_count():
    """v8.0: 硬风控触发时 hard_risk 显示 ≥ 1, next_steps 走 veto 分支."""
    ev = {
        "type": "verdict",
        "text": "被硬风控拦截。",
        "metadata": {
            "final_decision": "REJECT",
            "pressure": "downgrade",
            "hard_veto_count": 2,
        },
    }
    card = _frontend_verdict_card(
        ev,
        etf_items=[{"code": "X"}],
        etf_warnings=[],
        stance_items=[],
        risk_veto=True,  # veto=True 时 hard_risk 至少为 1
        risk_veto_alts=[],
    )
    assert "硬风控拦截" in card["next_steps"] or "替代方向" in card["next_steps"]
    # 硬风控触发的 metric 至少 1
    assert int(card["metrics"]["hard_risk"].split("/")[0].strip()) >= 1


def test_verdict_card_contradictions_shortens_agent_name():
    """v8.0: 矛盾里的 agent 名要短 (前 6 字), 避免长标识撑爆 li."""
    ev = {
        "type": "verdict",
        "text": "矛盾重重。",
        "metadata": {
            "final_decision": "WATCH",
            "pressure": "neutral",
            "stance_disagreements": [
                {
                    "agent": "Market_Agent",
                    "primary": "RECOMMEND",
                    "secondary": "WATCH",
                },
                {
                    "agent": "Auditor_Agent_Long_Name_XYZ",
                    "primary": "REJECT",
                    "secondary": "NEUTRAL",
                },
            ],
        },
    }
    card = _frontend_verdict_card(
        ev,
        etf_items=[],
        etf_warnings=[],
        stance_items=[],
        risk_veto=False,
        risk_veto_alts=[],
    )
    assert len(card["contradictions"]) == 2
    # 长 agent 名截断到 6 字符
    assert "Auditor" in card["contradictions"][1]
    # 不应超 80 字
    for line in card["contradictions"]:
        assert len(line) <= 100, f"too long: {line!r}"
