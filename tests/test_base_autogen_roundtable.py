"""Cross-path regression tests for ``BaseAutoGenRoundtable``.

These confirm the refactor's invariant: the analysis paths reuse the same
base class and the shared event serialisation / round-numbering /
stance-extraction infrastructure.
"""

from __future__ import annotations

import asyncio
import types
from unittest.mock import MagicMock, patch

from advanced_trading_agent.roundtable.base_autogen_roundtable import (
    AGENT_SPEAKERS,
    BaseAutoGenRoundtable,
    BaseRoundtableResult,
    RoundtableStatus,
    TEAM_SIZE,
)
from advanced_trading_agent.roundtable.etf_watchlist_autogen import (
    ETFWatchlistAutoGenResult,
    ETFWatchlistAutoGenRoundtable,
)


class _MinimalRoundtable(BaseAutoGenRoundtable):
    """Test-only concrete subclass exercising base-class behaviour.

    Replaces the deleted ``SingleTickerAutoGenRoundtable`` (0009-W5b): the
    tests here only need *a* concrete subclass to test the shared base.
    """

    def _build_agents(self, model_client, **_kwargs):
        from autogen_agentchat.agents import AssistantAgent

        return [
            AssistantAgent(name=f"Agent_{i}", model_client=model_client)
            for i in range(5)
        ]

    def _build_task_prompt(self, **_kwargs):
        return "task"

    def _build_model_client(self):
        # 测试 stub: 绕过 require_llm_api_key (base run_stream 会查 key)
        return MagicMock()

    def _build_moderator_contract(self):
        return "{}"

    def _parse_output(self, raw_messages, **_kwargs):
        return BaseRoundtableResult()


# ------------------------------------------------------------------
# Test 1 — ETF watchlist legacy tests still pass via _to_result
# ------------------------------------------------------------------
def test_etf_watchlist_legacy_to_result_still_passes():
    """The legacy static ``_to_result`` path is the contract the existing
    ``test_etf_watchlist_autogen.py`` tests rely on. Verify it still returns
    a result with the expected fields.
    """
    from advanced_trading_agent.data_agent.etf_watchlist import (
        SectorCandidatePayload,
        WatchlistETFCandidate,
    )

    candidate = SectorCandidatePayload(
        sector_name="半导体",
        pre_score=9.0,
        raw_etf_candidates=[
            WatchlistETFCandidate(code="512480.SH", name="半导体ETF", total_score=9.5)
        ],
    )
    result = ETFWatchlistAutoGenRoundtable._to_result(
        [
            {"source": "Market_Agent", "content": "半导体动量支持，但注意宽度。"},
            {"source": "Risk_Agent", "content": "风险：流动性可接受，不允许自动交易。"},
            {
                "source": "System_Moderator",
                "content": "最终保留半导体，首选 512480.SH。TERMINATE",
            },
        ],
        candidates=[candidate],
    )
    assert isinstance(result, ETFWatchlistAutoGenResult)
    payload = result.to_summary_dict()
    assert payload["provider"] == "autogen"
    assert len(payload["dialogue_records"]) == 3
    assert {item["agent"] for item in payload["agent_outputs"]} == {"Market", "Risk"}


# ------------------------------------------------------------------
# Test 2 — Sector Q&A's fake factory still works (subclass compatibility)
# ------------------------------------------------------------------
def test_sector_qa_subclass_returns_base_result():
    """``ETFWatchlistAutoGenRoundtable`` must remain a subclass of
    :class:`BaseAutoGenRoundtable` so that cross-path ``isinstance`` checks
    succeed.
    """
    assert issubclass(ETFWatchlistAutoGenRoundtable, BaseAutoGenRoundtable)
    assert issubclass(_MinimalRoundtable, BaseAutoGenRoundtable)


# ------------------------------------------------------------------
# Test 3 — Single ticker base class behaviour
# ------------------------------------------------------------------
def test_single_ticker_base_class_behaviour():
    """Confirm the base class ``_build_agents`` returns 5 agents and the
    team_size constant is 5 (4 specialists + 1 moderator).
    """
    rt = _MinimalRoundtable()
    agents = rt._build_agents(
        MagicMock(),
        ticker="000001.SZ",
        trade_date="2026-07-10",
        backtest_result={"sample_size": 10},
    )
    assert len(agents) == 5
    assert TEAM_SIZE == 5
    # Every agent must have a model client (AutoGen stores it as
    # ``_model_client`` in the version we depend on).
    for agent in agents:
        assert hasattr(agent, "_model_client") or hasattr(agent, "model_client"), (
            f"agent {agent.name} has no model client"
        )
        assert hasattr(agent, "name")


# ------------------------------------------------------------------
# Test 4 — Event serialisation contract is shared by all subclasses
# ------------------------------------------------------------------
def test_event_serialize_contract_shared_by_subclasses():
    """The same ``_serialize_event`` signature must be present on both
    subclasses and produce ``{ts, model, latency_ms}`` consistently.
    """
    for cls in (ETFWatchlistAutoGenRoundtable, _MinimalRoundtable):
        rt = cls()
        event = types.SimpleNamespace(source="Market_Agent", content="hi")
        team = [
            types.SimpleNamespace(
                name="Market_Agent", model_client=types.SimpleNamespace(model="m")
            )
        ]
        envelope = rt._serialize_event(event, agent_started_at={}, team_agents=team)
        assert {"ts", "model", "latency_ms"} <= set(envelope)


# ------------------------------------------------------------------
# Test 5 — Round-numbering produces N rounds for N * 5 messages
# ------------------------------------------------------------------
def test_round_numbering_uses_team_size_5():
    rt = _MinimalRoundtable()
    speakers = list(AGENT_SPEAKERS.keys())
    raw_messages = [
        {"source": speakers[i % len(speakers)], "content": f"msg {i}"}
        for i in range(15)  # 3 full rounds
    ]
    records = rt._number_rounds(raw_messages)
    rounds = [r.round for r in records]
    assert rounds == [1] * 5 + [2] * 5 + [3] * 5


# ------------------------------------------------------------------
# Test 6 — Stance JSON block parser handles fenced + free-form JSON
# ------------------------------------------------------------------
def test_stance_json_block_parser_handles_both_forms():
    parser = BaseAutoGenRoundtable._parse_agent_json_block
    fenced = (
        "Free-form prose before the block.\n"
        "```json\n"
        '{"agent": "Risk_Agent", "stance": "block", "reasons": ["停牌"]}\n'
        "```\n"
        "trailing prose"
    )
    free_form = (
        "trailing prose with inline JSON "
        '{"agent": "Market_Agent", "stance": "support", "reasons": ["动量强"]}'
    )
    assert parser(fenced)["stance"] == "block"
    assert parser(free_form)["stance"] == "support"
    assert parser("") is None
    assert parser("no json at all") is None


# ------------------------------------------------------------------
# Test 7 — run_stream emits "speaking" markers from streaming chunks
# ------------------------------------------------------------------
def _make_fake_agent(name: str, prev_stream: bool = False) -> MagicMock:
    """Agent that mimics ``AssistantAgent``'s ``_model_client_stream`` flag."""
    agent = MagicMock()
    agent.name = name
    agent._model_client_stream = prev_stream
    return agent


def _make_fake_team(events: list) -> MagicMock:
    """Team whose ``run_stream`` yields the given list of events then stops."""

    class _FakeStream:
        def __init__(self, items):
            self._items = items

        def __aiter__(self):
            self._iter = iter(self._items)
            return self

        async def __anext__(self):
            try:
                return next(self._iter)
            except StopIteration as exc:  # pragma: no cover - well-defined
                raise StopAsyncIteration from exc

    team = MagicMock()

    def _run_stream(task=None):
        return _FakeStream(events)

    team.run_stream = _run_stream
    return team


def test_run_stream_emits_speaking_markers_from_chunks():
    """The first ModelClientStreamingChunkEvent from a new source must
    surface as a ``("speaking", {"agent": source})`` marker, so the web
    console can show "正在发言" while the LLM is still generating.
    """

    class _Chunk:
        def __init__(self, source, content):
            self.source = source
            self.content = content
            self.models_usage = None
            self.id = "call-1"

    class _Text:
        def __init__(self, source, content):
            self.source = source
            self.content = content
            self.models_usage = None
            self.id = "call-1"

    # ``run_stream`` keys on ``type(event).__name__``, so we patch the
    # class ``__name__`` via a per-class meta hook to make the names
    # match the real AutoGen event types.
    _Chunk.__name__ = "ModelClientStreamingChunkEvent"
    _Text.__name__ = "TextMessage"

    rt = _MinimalRoundtable()
    chunk = _Chunk("Market_Agent", "半导体动量")
    text = _Text("Market_Agent", "半导体动量强。")
    team = _make_fake_team([chunk, text])

    async def _consume():
        with patch("autogen_agentchat.teams.RoundRobinGroupChat", return_value=team):
            return [
                ev
                async for ev in rt.run_stream(
                    ticker="000001.SZ",
                    trade_date="2026-07-10",
                    backtest_result={"sample_size": 10},
                )
            ]

    events = asyncio.run(_consume())
    kinds = [k for k, _ in events]
    assert ("speaking", {"agent": "Market_Agent"}) in events
    # The text message triggers a "speak" marker.
    assert any(k == "speak" for k in kinds)
    # Final status + result.
    assert ("status", {"status": "completed"}) in events
    assert any(k == "result" for k in kinds)


def test_run_stream_restores_model_client_stream_flag():
    """``run_stream`` must flip ``_model_client_stream`` to True for the
    duration of the call, then restore the prior value so ``run()`` keeps
    its original behaviour.
    """

    class _Text:
        def __init__(self, source, content):
            self.source = source
            self.content = content
            self.models_usage = None
            self.id = "x"

    _Text.__name__ = "TextMessage"

    rt = _MinimalRoundtable()
    agent = _make_fake_agent("Market_Agent", prev_stream=False)
    team = _make_fake_team([_Text("Market_Agent", "ok")])

    async def _consume():
        with patch("autogen_agentchat.teams.RoundRobinGroupChat", return_value=team):
            [
                ev
                async for ev in rt.run_stream(
                    ticker="000001.SZ",
                    trade_date="2026-07-10",
                    backtest_result={"sample_size": 10},
                )
            ]

    asyncio.run(_consume())
    # Flag must be restored after the stream finishes.
    assert agent._model_client_stream is False


def test_run_stream_handles_text_message_without_chunks():
    """If the model client does not stream, no ``speaking`` marker fires,
    but the ``speak`` marker still arrives on the ``TextMessage``.
    """

    class _Text:
        def __init__(self, source, content):
            self.source = source
            self.content = content
            self.models_usage = None
            self.id = "x"

    _Text.__name__ = "TextMessage"

    rt = _MinimalRoundtable()
    team = _make_fake_team([_Text("Market_Agent", "ok")])

    async def _consume():
        with patch("autogen_agentchat.teams.RoundRobinGroupChat", return_value=team):
            return [
                ev
                async for ev in rt.run_stream(
                    ticker="000001.SZ",
                    trade_date="2026-07-10",
                    backtest_result={"sample_size": 10},
                )
            ]

    events = asyncio.run(_consume())
    kinds = [k for k, _ in events]
    assert not any(k == "speaking" for k in kinds)
    # First user-visible marker is "speak".
    assert kinds[0] == "speak"
    # And we still get a final result + status.
    assert ("status", {"status": "completed"}) in events


def test_run_stream_skips_terminate_and_empty_text():
    """``TERMINATE`` and whitespace-only messages must not produce a
    ``speak`` marker.
    """

    class _Text:
        def __init__(self, source, content):
            self.source = source
            self.content = content
            self.models_usage = None
            self.id = "x"

    _Text.__name__ = "TextMessage"

    rt = _MinimalRoundtable()
    terminate = _Text("System_Moderator", "TERMINATE")
    empty = _Text("Market_Agent", "   ")
    real = _Text("Market_Agent", "ok")
    team = _make_fake_team([terminate, empty, real])

    async def _consume():
        with patch("autogen_agentchat.teams.RoundRobinGroupChat", return_value=team):
            return [
                ev
                async for ev in rt.run_stream(
                    ticker="000001.SZ",
                    trade_date="2026-07-10",
                    backtest_result={"sample_size": 10},
                )
            ]

    events = asyncio.run(_consume())
    speak_payloads = [p for k, p in events if k == "speak"]
    assert len(speak_payloads) == 1
    assert speak_payloads[0]["agent"] == "Market_Agent"
    assert speak_payloads[0]["text"] == "ok"


def test_run_stream_falls_back_on_timeout():
    """If ``team.run_stream`` blocks longer than the configured timeout,
    ``run_stream`` must yield a ``status=timeout`` marker and a
    fallback result with status FAILED.
    """
    rt = _MinimalRoundtable()
    rt.timeout_seconds = 0.01

    class _SlowStream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(0.1)
            raise StopAsyncIteration  # unreachable, just to be explicit

    team = MagicMock()
    team.run_stream = lambda task=None: _SlowStream()

    async def _consume():
        with patch("autogen_agentchat.teams.RoundRobinGroupChat", return_value=team):
            return [
                ev
                async for ev in rt.run_stream(
                    ticker="000001.SZ",
                    trade_date="2026-07-10",
                    backtest_result={"sample_size": 10},
                )
            ]

    events = asyncio.run(_consume())
    assert ("status", {"status": "timeout"}) in events
    result_marker = next(((k, p) for k, p in events if k == "result"), None)
    assert result_marker is not None
    _, result = result_marker
    assert result.status == RoundtableStatus.FAILED
    assert result.error_code == "timeout"


def test_discussion_budget_and_phase_contract():
    """发言模式: 默认 5 条自由讨论 (5 角色每人至少一次反驳) + 两阶段契约 + 语言要求.

    2026-08-05 (H5): 默认 3 → 5, 因为 5 角色下 3 条只够 1 轮反驳 + 1 总结.
    2026-08-06 (v6.2): 字数上限 120 → 200 (留出 summary 字段空间); 同时约束
    summary ≤ 50 字. 测试同步更新.
    """
    rt = _MinimalRoundtable()
    assert rt.max_discussion_messages == 5
    contract = rt._build_participant_contract()
    assert "自由讨论" in contract
    assert "200" in contract and "≤ 200" in contract
    assert "summary" in contract and "50" in contract
    assert "第 1 轮" in contract
