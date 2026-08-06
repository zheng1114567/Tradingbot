"""确认 gate 会话状态测试 (spec 2026-08-06 §5/§8).

覆盖:
- 会话创建 / mark_ready / is_ready 状态机
- confirm 幂等 + 未就绪/未知 token 拒绝
- run_roundtable 准备段: data_report + confirmation_requested 后停止 (不跑圆桌)
- run_roundtable 续流段: 带 session_token → confirmation_accepted + 圆桌事件
"""

from __future__ import annotations

import unittest.mock as mock

from advanced_trading_agent.web import console as c


def _reset_sessions():
    with c._DATA_PREP_LOCK:
        c._DATA_PREP_SESSIONS.clear()


def test_create_session_and_mark_ready():
    _reset_sessions()
    token = c._create_data_prep_session(trade_date="2026-08-06")
    assert token and token in c._DATA_PREP_SESSIONS
    assert c._is_data_ready(token) is False

    c._mark_data_ready(token, {"coverage_score": 92})
    assert c._is_data_ready(token) is True
    assert c._DATA_PREP_SESSIONS[token]["coverage"]["coverage_score"] == 92


def test_confirm_is_idempotent():
    _reset_sessions()
    token = c._create_data_prep_session(trade_date="2026-08-06")
    c._mark_data_ready(token, {})
    assert c.confirm_data_prep(token) is True   # 第一次确认成功
    assert c.confirm_data_prep(token) is True   # 幂等, 不报错


def test_confirm_unknown_token_returns_false():
    _reset_sessions()
    assert c.confirm_data_prep("no-such-token") is False


def test_confirm_requires_ready_state():
    """未 mark_ready 的 session 确认失败 (数据没准备好不许进圆桌)."""
    _reset_sessions()
    token = c._create_data_prep_session(trade_date="2026-08-06")
    assert c.confirm_data_prep(token) is False


# ── SSE 时序: 准备段 → confirmation_requested 后停止 ──────────────


def _patch_roundtable_env(monkeypatch):
    """mock 掉 key / llm overrides / 缓存进度流 / 扫描, 让 run_roundtable
    只走纯逻辑路径 (市场热点意图分类是纯规则, 无需 LLM)."""
    monkeypatch.setattr(c, "require_llm_api_key", lambda *a, **k: ("test-key", "TEST"))
    monkeypatch.setattr(c, "_apply_llm_overrides", lambda *a, **k: (lambda: None))
    monkeypatch.setattr(c, "_stream_build_cache_progress", lambda td: iter(()))
    monkeypatch.setattr(c, "_scan_market_hotspots", lambda td: (object(), {}))
    monkeypatch.setattr(
        c,
        "_market_data_quality_snapshot",
        lambda *a, **k: {"coverage_score": 90, "items": [], "remediation": []},
    )
    monkeypatch.setattr(c, "_format_data_quality_audit", lambda s: "audit")
    monkeypatch.setattr(c, "_evidence_kpi_from_data_items", lambda items: [])


class _FakePrep:
    def prepare(self, question, trade_date=None, domains=None):
        from advanced_trading_agent.agents.data_prep_agent import DataPrepReport

        return (
            DataPrepReport(
                status="ready",
                coverage_score=90,
                domains_covered=["行情"],
                gaps=[],
                degraded=[],
                summary="就绪",
            ),
            [],
        )


def test_run_roundtable_prep_emits_confirmation_and_stops(monkeypatch):
    """准备段: 数据事件后必须发 confirmation_requested 且不再发圆桌事件."""
    _reset_sessions()
    _patch_roundtable_env(monkeypatch)
    with mock.patch(
        "advanced_trading_agent.agents.data_prep_agent.DataPrepReactAgent",
        lambda: _FakePrep(),
    ):
        events = list(c.run_roundtable("市场热点", trade_date="2026-08-06"))
    types = [ev.get("type") for ev in events]
    assert "confirmation_requested" in types
    idx = types.index("confirmation_requested")
    # 确认点之后不允许出现圆桌事件
    assert "verdict" not in types[idx:]
    assert "agent_speak" not in types[idx:]
    assert types[-1] == "confirmation_requested"
    # 会话已建且带 coverage (ready 报告)
    token = events[idx]["session_token"]
    assert c._is_data_ready(token) is True


def test_run_roundtable_prep_insufficient_not_marked_ready(monkeypatch):
    """status=insufficient 的报告 → 会话创建但 data_ready=False (确认会被拒)."""
    _reset_sessions()
    _patch_roundtable_env(monkeypatch)

    class _FakePrepInsufficient:
        def prepare(self, question, trade_date=None, domains=None):
            from advanced_trading_agent.agents.data_prep_agent import DataPrepReport

            return (
                DataPrepReport(
                    status="insufficient",
                    coverage_score=40,
                    domains_covered=[],
                    gaps=["新闻", "资金流"],
                    degraded=[],
                    summary="数据不足",
                ),
                [],
            )

    with mock.patch(
        "advanced_trading_agent.agents.data_prep_agent.DataPrepReactAgent",
        lambda: _FakePrepInsufficient(),
    ):
        events = list(c.run_roundtable("市场热点", trade_date="2026-08-06"))
    types = [ev.get("type") for ev in events]
    idx = types.index("confirmation_requested")
    token = events[idx]["session_token"]
    assert c._is_data_ready(token) is False
    assert c.confirm_data_prep(token) is False


# ── SSE 时序: 续流段 → confirmation_accepted + 圆桌事件 ──────────


def test_run_roundtable_resume_with_confirmed_token(monkeypatch):
    """确认后带 session_token 续流 → confirmation_accepted + 圆桌事件."""
    _reset_sessions()
    _patch_roundtable_env(monkeypatch)
    token = c._create_data_prep_session("2026-08-06")
    c._mark_data_ready(token, {"data_context": "ctx", "data_items": []})

    fake_roundtable_events = iter(
        [
            {"type": "agent_speak", "agent": "Market_Agent", "text": "hi"},
            {"type": "verdict", "text": "结论"},
        ]
    )
    monkeypatch.setattr(
        c, "_run_market_hotspot_roundtable_with_events", lambda *a, **k: fake_roundtable_events
    )

    events = list(
        c.run_roundtable("市场热点", trade_date="2026-08-06", session_token=token)
    )
    types = [ev.get("type") for ev in events]
    assert "confirmation_accepted" in types
    assert "agent_speak" in types
    assert "verdict" in types


def test_run_roundtable_resume_rejects_unconfirmed_token(monkeypatch):
    """未确认/过期的 token 续流 → error 事件, 不跑圆桌."""
    _reset_sessions()
    _patch_roundtable_env(monkeypatch)
    token = c._create_data_prep_session("2026-08-06")  # 未 mark_ready

    monkeypatch.setattr(
        c, "_run_market_hotspot_roundtable_with_events", lambda *a, **k: iter(())
    )

    events = list(
        c.run_roundtable("市场热点", trade_date="2026-08-06", session_token=token)
    )
    types = [ev.get("type") for ev in events]
    assert types[-1] == "error"
    assert "verdict" not in types
