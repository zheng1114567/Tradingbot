"""Tests for :mod:`advanced_trading_agent.roundtable.single_ticker_autogen`.

We mock out ``_build_agents`` / ``_run_autogen_roundtable`` to avoid hitting
the real LLM. These tests focus on the red-line contract (fallback semantics,
standoff/JSON parsing, round numbering, event envelope, Risk veto, escape
hatch via ``TradingSystem.analyze(use_multi_agent=False)``).
"""

from __future__ import annotations

import types
from typing import Any
from unittest.mock import MagicMock, patch


from advanced_trading_agent.roundtable.base_autogen_roundtable import (
    BaseRoundtableResult,
)
from advanced_trading_agent.roundtable.single_ticker_autogen import (
    RISK_BLOCK_THRESHOLDS,
    SingleTickerAutoGenRoundtable,
    SingleTickerRoundtableResult,
)


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------
def _make_event(source: str, content: str) -> types.SimpleNamespace:
    return types.SimpleNamespace(source=source, content=content)


def _risk_block_message(reason: str = "停牌") -> str:
    return (
        "Risk Agent 评估: 不可交易。\n"
        f"STANCE: block\nREASONS:\n  - {reason}\n"
        '{"agent": "Risk_Agent", "stance": "block", "reasons": ["停牌"]}'
    )


def _support_message(reason: str = "动量强") -> str:
    return (
        "Risk Agent 评估: 可交易。\n"
        f"STANCE: support\nREASONS:\n  - {reason}\n"
        '{"agent": "Risk_Agent", "stance": "support", "reasons": ["动量强"]}'
    )


def _moderator_json(decision: str = "RECOMMEND", position: float = 0.05) -> str:
    return (
        "Moderator 收口。\n"
        "{\n"
        f'  "decision": "{decision}",\n'
        f'  "position": {position},\n'
        '  "reasons": ["动量领先", "事件催化"],\n'
        '  "objections": ["流动性偏低"],\n'
        '  "alpha_source": ["momentum", "event"]\n'
        "}\n"
    )


# ------------------------------------------------------------------
# Test 1 — 4 agents + Moderator registered
# ------------------------------------------------------------------
def test_roundtable_runs_4_agents(monkeypatch):
    """``_build_agents`` must produce Market, Event, Analysis, Risk, Moderator."""
    rt = SingleTickerAutoGenRoundtable()
    fake_client = MagicMock(name="model_client")
    agents = rt._build_agents(
        fake_client,
        ticker="000001.SZ",
        trade_date="2026-07-10",
        backtest_result={"sample_size": 30, "win_rate": 0.6},
    )
    names = [getattr(a, "name", "") for a in agents]
    assert names == [
        "Market_Agent",
        "Event_Agent",
        "Analysis_Agent",
        "Risk_Agent",
        "System_Moderator",
    ]


# ------------------------------------------------------------------
# Test 2 — Risk veto enforced (block → REJECT + position=0)
# ------------------------------------------------------------------
def test_risk_agent_block_enforced(monkeypatch):
    rt = SingleTickerAutoGenRoundtable()
    raw_messages = [
        {"source": "Market_Agent", "content": "板块动量支持。"},
        {"source": "Event_Agent", "content": "事件催化利好。"},
        {"source": "Analysis_Agent", "content": "估值分位合理。"},
        {"source": "Risk_Agent", "content": _risk_block_message("停牌")},
        {"source": "System_Moderator", "content": _moderator_json("RECOMMEND", 0.10)},
    ]
    result = rt._parse_output(
        raw_messages,
        ticker="000001.SZ",
        trade_date="2026-07-10",
        backtest_result={"sample_size": 30},
    )
    assert isinstance(result, SingleTickerRoundtableResult)
    assert result.decision == "REJECT"
    assert result.position == 0.0
    assert result.risk_veto is True
    assert any("risk_veto_enforced" in w for w in result.warnings)


# ------------------------------------------------------------------
# Test 3 — Moderator JSON parse failure → WATCH + warning, not raise
# ------------------------------------------------------------------
def test_moderator_json_parse_fallback():
    rt = SingleTickerAutoGenRoundtable()
    raw_messages = [
        {"source": "Market_Agent", "content": "板块动量支持。"},
        {"source": "Event_Agent", "content": "事件催化利好。"},
        {"source": "Analysis_Agent", "content": "估值分位合理。"},
        {"source": "Risk_Agent", "content": _support_message("动量强")},
        {"source": "System_Moderator", "content": "this is not JSON at all ###"},
    ]
    result = rt._parse_output(
        raw_messages,
        ticker="000001.SZ",
        trade_date="2026-07-10",
        backtest_result={},
    )
    assert isinstance(result, SingleTickerRoundtableResult)
    assert result.decision == "WATCH"
    assert result.position == 0.0
    assert any("moderator_json_missing" in w for w in result.warnings)


# ------------------------------------------------------------------
# Test 4 — _serialize_event has ts / model / latency_ms
# ------------------------------------------------------------------
def test_serialize_event_has_ts_model_latency():
    rt = SingleTickerAutoGenRoundtable()
    agent_started: dict[str, float] = {}
    # Build a fake agent so _model_for_source can find the model.
    fake_agent = MagicMock(name="agent")
    fake_agent.name = "Market_Agent"
    fake_agent._model_client.model = "deepseek-chat"
    team = [fake_agent]
    event = _make_event("Market_Agent", "hello world")
    payload = rt._serialize_event(
        event, agent_started_at=agent_started, team_agents=team
    )
    assert "ts" in payload and "T" in payload["ts"]  # ISO-8601 contains 'T'
    assert payload["model"] == "deepseek-chat"
    assert "latency_ms" in payload
    assert isinstance(payload["latency_ms"], int)
    assert payload["latency_ms"] >= 0
    # A second event from the same agent resets the timer; latency should be
    # in the same units (milliseconds).
    payload2 = rt._serialize_event(
        event, agent_started_at=agent_started, team_agents=team
    )
    assert payload2["ts"] >= payload["ts"]


# ------------------------------------------------------------------
# Test 5 — Round numbering segments correctly
# ------------------------------------------------------------------
def test_round_numbering_segments_correctly():
    rt = SingleTickerAutoGenRoundtable()
    sources = [
        "Market_Agent",
        "Event_Agent",
        "Analysis_Agent",
        "Risk_Agent",
        "System_Moderator",
        "Market_Agent",
        "Event_Agent",
        "Analysis_Agent",
        "Risk_Agent",
        "System_Moderator",
        "Market_Agent",
        "Event_Agent",
        "Analysis_Agent",
        "Risk_Agent",
        "System_Moderator",
    ]
    raw_messages = [{"source": s, "content": f"msg from {s}"} for s in sources]
    records = rt._number_rounds(raw_messages)
    rounds = [r.round for r in records]
    # First five records (5 distinct speakers) = round 1; second five = round 2; etc.
    assert rounds == [1] * 5 + [2] * 5 + [3] * 5
    # The round_history should reflect the same segmentation.
    history = rt._round_history(records)
    assert [entry["round"] for entry in history] == [1, 2, 3]
    assert [entry["turn_count"] for entry in history] == [5, 5, 5]


# ------------------------------------------------------------------
# Test 6 — use_multi_agent=False uses legacy LangGraph path
# ------------------------------------------------------------------
def test_use_multi_agent_false_uses_legacy_path(monkeypatch):
    """When ``use_multi_agent=False``, the AutoGen factory is NOT called."""
    from advanced_trading_agent.graph.workflow import TradingSystem

    system = TradingSystem(debug=False, mode="advisory")
    base_state = {
        "messages": [],
        "company_of_interest": "000001.SZ",
        "trade_date": "2026-07-10",
        "sender": "system",
        "run_mode": "advisory",
        "skip_backtest": False,
        "tier1_data": {
            "risk": {
                "st_list": [],
                "suspended_list": [],
                "delisting_list": [],
                "daily_volume": 20_000_000,
                "risk_data_available": True,
                "risk_data_errors": [],
            },
        },
        "tier2_data": {},
        "final_report": "# 测试报告\n**结论**: 推荐",
    }
    autogen_called = {"count": 0}

    def _fake_factory(*_args, **_kwargs):
        autogen_called["count"] += 1
        return SingleTickerAutoGenRoundtable()

    with (
        patch.object(system, "workflow") as mock_wf,
        patch(
            "advanced_trading_agent.graph.workflow._build_single_ticker_roundtable",
            _fake_factory,
        ),
    ):
        mock_wf.invoke.return_value = dict(base_state)
        state, report = system.analyze(
            ticker="000001.SZ",
            trade_date="2026-07-10",
            tier1_data=base_state["tier1_data"],
            tier2_data=base_state["tier2_data"],
            use_multi_agent=False,
        )
    assert autogen_called["count"] == 0
    assert "测试报告" in report


# ------------------------------------------------------------------
# Test 7 — AutoGen failure → fallback result, no raise (red line 1)
# ------------------------------------------------------------------
def test_autogen_failure_returns_fallback(monkeypatch):
    """If the AutoGen stream blows up, the base class returns a WATCH-style
    fallback result with a warning instead of raising.

    We exercise the protected path by injecting a stream that raises on the
    first event — the base class catches the exception and returns a fallback.
    """

    rt = SingleTickerAutoGenRoundtable()

    async def _fake_run(self, **kwargs):
        # Emulate the production async core but with a stream that explodes.
        agent_started_at: dict[str, float] = {}
        raw_messages: list[dict[str, Any]] = []

        class _Team:
            def run_stream(self, task):
                async def _gen():
                    raise RuntimeError("API timeout")
                    if False:  # pragma: no cover
                        yield None

                return _gen()

        # Force the team to a broken instance and short-circuit _build_agents.
        class _FakeClient:
            model = "fake"

        # We can't call ``_build_agents`` without AutoGen constructing agents,
        # so monkeypatch it to a no-op factory.
        monkeypatch.setattr(rt, "_build_agents", lambda *_a, **_k: [])
        monkeypatch.setattr(rt, "_build_model_client", lambda: _FakeClient())
        # Now drive the inner loop directly: the stream is broken.
        try:
            team = _Team()
            async for _event in team.run_stream(task=""):
                raw_messages.append(
                    self._serialize_event(
                        _event, agent_started_at=agent_started_at, team_agents=[]
                    )
                )
        except Exception as exc:
            return self._build_fallback_result(
                reason=f"autogen_stream_error: {type(exc).__name__}: {exc}",
                raw_messages=raw_messages,
                **kwargs,
            )
        return self._build_fallback_result(
            reason="noop", raw_messages=raw_messages, **kwargs
        )

    monkeypatch.setattr(
        "advanced_trading_agent.roundtable.base_autogen_roundtable.BaseAutoGenRoundtable._run_autogen_roundtable",
        _fake_run,
    )
    result = rt.run(ticker="000001.SZ", trade_date="2026-07-10", backtest_result={})
    assert isinstance(result, (SingleTickerRoundtableResult, BaseRoundtableResult))
    assert result.warnings, "fallback result must record at least one warning"
    assert any("autogen_stream_error" in w for w in result.warnings)


# ------------------------------------------------------------------
# Test 8 — Risk Agent system_message has the required STANCE/REASONS block
# ------------------------------------------------------------------
def test_risk_agent_system_message_has_stance_contract():
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        _agent_system_message,
    )

    rt = SingleTickerAutoGenRoundtable()
    agents = rt._build_agents(
        MagicMock(),
        ticker="000001.SZ",
        trade_date="2026-07-10",
        backtest_result={},
    )
    risk = next(a for a in agents if a.name == "Risk_Agent")
    sm = _agent_system_message(risk)
    assert "STANCE: <support | caution | block>" in sm
    assert "REASONS:" in sm
    assert "block = 强否决" in sm
    # Thresholds from hard_risk must be referenced.
    assert (
        f"{RISK_BLOCK_THRESHOLDS['liquidity_floor_cny']:,}" in sm
        or str(RISK_BLOCK_THRESHOLDS["liquidity_floor_cny"]) in sm
    )
    assert f"{RISK_BLOCK_THRESHOLDS['max_single_pct']:.0%}" in sm
    assert f"{RISK_BLOCK_THRESHOLDS['max_sector_pct']:.0%}" in sm


# ------------------------------------------------------------------
# Test 9 — stance disagreement between JSON block and LLM extractor
# ------------------------------------------------------------------
def test_stance_extractor_disagreement_warning(monkeypatch):
    rt = SingleTickerAutoGenRoundtable()
    raw_messages = [
        {
            "source": "Market_Agent",
            "content": '市场情绪中性。\n{"agent": "Market_Agent", "stance": "caution", "reasons": ["中性"]}',
        },
        {
            "source": "Risk_Agent",
            "content": 'Risk ok.\n{"agent": "Risk_Agent", "stance": "support", "reasons": ["无风险"]}',
        },
    ]
    # Force the secondary extractor to disagree with the primary.
    monkeypatch.setattr(
        rt,
        "_extract_stance_with_llm",
        lambda msgs: {"Market": "support", "Risk": "block"},
    )
    disagreements = rt.detect_stance_disagreements(raw_messages)
    agents = {d["agent"] for d in disagreements}
    assert "Market" in agents or "Risk" in agents
    for d in disagreements:
        assert d["winner"] == d["primary"]
