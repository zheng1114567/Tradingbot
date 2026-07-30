"""Cross-path regression tests for ``BaseAutoGenRoundtable``.

These confirm the refactor's invariant: the three analysis paths (single
ticker, single sector, batch ETF watchlist) reuse the same base class and
the shared event serialisation / round-numbering / stance-extraction
infrastructure.
"""
from __future__ import annotations

import types
from unittest.mock import MagicMock

from advanced_trading_agent.roundtable.base_autogen_roundtable import (
    AGENT_SPEAKERS,
    BaseAutoGenRoundtable,
    BaseRoundtableResult,
    TEAM_SIZE,
)
from advanced_trading_agent.roundtable.etf_watchlist_autogen import (
    ETFWatchlistAutoGenResult,
    ETFWatchlistAutoGenRoundtable,
)
from advanced_trading_agent.roundtable.single_ticker_autogen import (
    SingleTickerAutoGenRoundtable,
)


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
            {"source": "System_Moderator", "content": "最终保留半导体，首选 512480.SH。TERMINATE"},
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
    assert issubclass(SingleTickerAutoGenRoundtable, BaseAutoGenRoundtable)


# ------------------------------------------------------------------
# Test 3 — Single ticker base class behaviour
# ------------------------------------------------------------------
def test_single_ticker_base_class_behaviour():
    """Confirm the base class ``_build_agents`` returns 5 agents and the
    team_size constant is 5 (4 specialists + 1 moderator).
    """
    rt = SingleTickerAutoGenRoundtable()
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
        assert (
            hasattr(agent, "_model_client")
            or hasattr(agent, "model_client")
        ), f"agent {agent.name} has no model client"
        assert hasattr(agent, "name")


# ------------------------------------------------------------------
# Test 4 — Event serialisation contract is shared by all subclasses
# ------------------------------------------------------------------
def test_event_serialize_contract_shared_by_subclasses():
    """The same ``_serialize_event`` signature must be present on both
    subclasses and produce ``{ts, model, latency_ms}`` consistently.
    """
    for cls in (ETFWatchlistAutoGenRoundtable, SingleTickerAutoGenRoundtable):
        rt = cls()
        event = types.SimpleNamespace(source="Market_Agent", content="hi")
        team = [types.SimpleNamespace(name="Market_Agent", model_client=types.SimpleNamespace(model="m"))]
        envelope = rt._serialize_event(event, agent_started_at={}, team_agents=team)
        assert {"ts", "model", "latency_ms"} <= set(envelope)


# ------------------------------------------------------------------
# Test 5 — Round-numbering produces N rounds for N * 5 messages
# ------------------------------------------------------------------
def test_round_numbering_uses_team_size_5():
    rt = SingleTickerAutoGenRoundtable()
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
