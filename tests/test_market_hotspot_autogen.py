"""Smoke test for MarketHotspotAutogenRoundtable.

This test mocks the AutoGen stream so it does not require a real LLM API.
It validates the parse + ETF-recommendation flow end-to-end.
"""

from __future__ import annotations

import json
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, "src")

from advanced_trading_agent.roundtable.market_hotspot_autogen import (  # noqa: E402
    DISCLAIMER,
    MarketHotspotAutogenRoundtable,
    MarketHotspotRoundtableResult,
    _is_valid_etf_code,
)


def _fake_event(source: str, content: str) -> SimpleNamespace:
    return SimpleNamespace(
        type="TextMessage",
        source=source,
        content=content,
    )


async def _fake_stream(*args, **kwargs):
    """Yield four-round AutoGen messages ending in auditor JSON."""
    # Round 1 — 5 圆桌 (2026-07-31 加 Event_Agent)
    yield _fake_event(
        "Market_Agent",
        '板块层面: 半导体 / 新能源 / AI 资金流入靠前。\n{"agent": "Market", "stance": "support", "reasons": ["资金面强"]}',
    )
    yield _fake_event(
        "Analysis_Agent",
        '因子面: 半导体动量 0.85 / AI 拥挤度 0.7 / 新能源拥挤度 0.4。\n{"agent": "Analysis", "stance": "support", "reasons": ["动量强"]}',
    )
    yield _fake_event(
        "Event_Agent",
        '新闻面: 半导体板块有利好 (政策面 + 业绩), AI 板块有新品发布。\n{"agent": "Event", "stance": "support", "reasons": ["新闻驱动"]}',
    )
    yield _fake_event(
        "Risk_Agent",
        '流动性检查: 三只候选 ETF 日成交均 > 1 亿。\n{"agent": "Risk", "stance": "support", "reasons": ["流动性 OK"]}',
    )
    yield _fake_event(
        "Auditor_Agent",
        json.dumps(
            {
                "etf_recommendations": [
                    {
                        "code": "512480.SH",
                        "name": "国联安半导体ETF",
                        "reason": "半导体动量最强, 资金面确认",
                    },
                    {
                        "code": "159915.SZ",
                        "name": "易方达创业板ETF",
                        "reason": "AI/算力成分占比高",
                    },
                ]
            },
            ensure_ascii=False,
        ),
    )


def test_is_valid_etf_code():
    assert _is_valid_etf_code("510300.SH") is True
    assert _is_valid_etf_code("159915.SZ") is True
    assert _is_valid_etf_code("510500.SH") is True
    assert _is_valid_etf_code("000001.SZ") is False
    assert _is_valid_etf_code("") is False
    assert _is_valid_etf_code("688981.SH") is False  # STAR market, not ETF


def test_roundtable_with_mocked_stream():
    """Drive the roundtable with a fake async stream and verify the result."""
    etf_pool = [
        {
            "code": "512480.SH",
            "name": "国联安半导体ETF",
            "sector": "半导体",
            "score": 8.5,
        },
        {"code": "159915.SZ", "name": "易方达创业板ETF", "sector": "AI", "score": 8.2},
        {
            "code": "510300.SH",
            "name": "华泰柏瑞沪深300ETF",
            "sector": "宽基",
            "score": 5.0,
        },
    ]
    top_sectors = [
        {"sector": "半导体", "score": 8.5, "change_pct": 3.2},
        {"sector": "AI", "score": 8.2, "change_pct": 2.8},
    ]
    gainers = [
        {
            "code": "688981.SH",
            "name": "中芯国际",
            "sector": "半导体",
            "change_pct": 5.5,
        },
        {
            "code": "300750.SZ",
            "name": "宁德时代",
            "sector": "新能源",
            "change_pct": 4.2,
        },
    ]

    rt = MarketHotspotAutogenRoundtable(max_turns=8)

    # Patch the inner run to use the fake stream
    async def _run_inner(**kwargs):
        # The real _run_autogen_roundtable in base class iterates run_stream
        # and appends via _serialize_event. Simulate that.
        msgs = []
        async for ev in _fake_stream():
            now = time.time()
            source = getattr(ev, "source", "") or ""
            msgs.append(
                {
                    "type": type(ev).__name__,
                    "source": source,
                    "content": getattr(ev, "content", ""),
                    "ts": now,
                    "model": "fake",
                    "latency_ms": 0,
                }
            )
        # Use the real _parse_output
        return rt._parse_output(
            msgs,
            question="市场热点",
            trade_date="2026-07-30",
            top_sectors=top_sectors,
            gainers=gainers,
            etf_pool=etf_pool,
        )

    with patch.object(rt, "_run_autogen_roundtable", _run_inner):
        result = rt.run(
            question="市场热点",
            trade_date="2026-07-30",
            top_sectors=top_sectors,
            gainers=gainers,
            etf_pool=etf_pool,
        )

    assert isinstance(result, MarketHotspotRoundtableResult), f"got {type(result)}"
    assert result.mode == "market_hotspot_roundtable"
    # 5 agents each spoke at least once (2026-07-31 加 Event_Agent)
    sources = {m.get("source") for m in result.raw_messages}
    assert sources >= {
        "Market_Agent",
        "Analysis_Agent",
        "Event_Agent",
        "Auditor_Agent",
        "Risk_Agent",
    }, sources
    # ETF recommendations parsed
    assert len(result.etf_recommendations) >= 1, result.etf_recommendations
    for rec in result.etf_recommendations:
        assert _is_valid_etf_code(rec.code), f"invalid code: {rec.code}"
        assert rec.name
        assert rec.reason
    # Disclaimer present
    assert "不构成交易建议" in result.verdict
    assert DISCLAIMER == result.disclaimer
    # Dialogue records segmented by round
    assert len(result.dialogue_records) >= 4
    print(
        "OK: 5 agents, ETF recs:",
        [(r.code, r.name) for r in result.etf_recommendations],
    )


def test_fallback_when_auditor_json_missing():
    """When moderator JSON is missing, fall back to top-3 from pool."""

    async def _run_inner(**kwargs):
        msgs = [
            {"type": "TextMessage", "source": "Market_Agent", "content": "M 发言"},
            {"type": "TextMessage", "source": "Analysis_Agent", "content": "A 发言"},
            {"type": "TextMessage", "source": "Event_Agent", "content": "E 发言"},
            {
                "type": "TextMessage",
                "source": "Auditor_Agent",
                "content": "Auditor free text only, no JSON",
            },
            {"type": "TextMessage", "source": "Risk_Agent", "content": "R 发言"},
        ]
        return rt._parse_output(
            msgs,
            question="市场热点",
            trade_date="2026-07-30",
            top_sectors=[{"sector": "半导体", "score": 8.5}],
            gainers=[],
            etf_pool=[
                {
                    "code": "512480.SH",
                    "name": "国联安半导体ETF",
                    "sector": "半导体",
                    "score": 8.5,
                },
                {
                    "code": "159915.SZ",
                    "name": "易方达创业板ETF",
                    "sector": "AI",
                    "score": 8.2,
                },
            ],
        )

    rt = MarketHotspotAutogenRoundtable(max_turns=8)
    with patch.object(rt, "_run_autogen_roundtable", _run_inner):
        result = rt.run(
            question="市场热点",
            trade_date="2026-07-30",
            top_sectors=[{"sector": "半导体", "score": 8.5}],
            gainers=[],
            etf_pool=[
                {
                    "code": "512480.SH",
                    "name": "国联安半导体ETF",
                    "sector": "半导体",
                    "score": 8.5,
                },
                {
                    "code": "159915.SZ",
                    "name": "易方达创业板ETF",
                    "sector": "AI",
                    "score": 8.2,
                },
            ],
        )

    assert len(result.etf_recommendations) >= 1
    assert "不构成交易建议" in result.verdict
    warnings = result.warnings or []
    assert any("auditor_json_missing" in w for w in warnings), warnings
    print(
        "OK fallback: ETF recs:", [(r.code, r.name) for r in result.etf_recommendations]
    )


def test_auditor_with_thinking_prose_prelude():
    """Auditor emits thinking + JSON. The extractor should pick the trailing JSON."""
    thinking_prose = """Here's a thinking process:

1. Analyze input: role is Auditor Agent.
2. Constraint 1: select 1-3 ETFs.
3. Constraint 2: must come from pool, else empty array.

Let me reason about {"etf_recommendations": []} as a draft.

Final decision: output the JSON below.

{
  "etf_recommendations": [
    {"code": "510300.SH", "name": "沪深300ETF", "reason": "宽基首选"},
    {"code": "512480.SH", "name": "半导体ETF", "reason": "板块热度靠前"}
  ],
  "verdict": "本结论仅为研究输出, 不构成交易建议。"
}"""

    payload = MarketHotspotAutogenRoundtable._extract_auditor_payload(
        [
            {"type": "TextMessage", "source": "Market_Agent", "content": "M"},
            {"type": "TextMessage", "source": "Analysis_Agent", "content": "A"},
            {
                "type": "TextMessage",
                "source": "Auditor_Agent",
                "content": thinking_prose,
            },
            {"type": "TextMessage", "source": "Risk_Agent", "content": "R"},
        ]
    )
    assert "etf_recommendations" in payload, payload
    assert len(payload["etf_recommendations"]) == 2, payload
    codes = [r["code"] for r in payload["etf_recommendations"]]
    assert codes == ["510300.SH", "512480.SH"], codes
    print("OK thinking-prose prelude: payload =", payload)


def test_auditor_with_short_json_general_knowledge():
    """When auditor output is a short JSON (no preamble) it should still parse."""
    short_msg = (
        "经交叉核对, 全渠道数据为空, 仍按通用 A 股 ETF 知识推荐 1 只宽基作为占位输出。\n"
        '{"etf_recommendations": [{"code": "510300.SH", "name": "沪深300ETF", '
        '"reason": "宽基首选作为占位"}], "verdict": "不构成交易建议。"}'
    )
    payload = MarketHotspotAutogenRoundtable._extract_auditor_payload(
        [
            {"type": "TextMessage", "source": "Auditor_Agent", "content": short_msg},
        ]
    )
    assert "etf_recommendations" in payload, payload
    assert len(payload["etf_recommendations"]) == 1, payload
    assert payload["etf_recommendations"][0]["code"] == "510300.SH", payload
    print("OK short JSON: payload =", payload)


if __name__ == "__main__":
    test_is_valid_etf_code()
    test_roundtable_with_mocked_stream()
    test_fallback_when_auditor_json_missing()
    test_auditor_with_thinking_prose_prelude()
    test_auditor_with_short_json_general_knowledge()
    print("\nAll tests passed.")


def test_coerce_etf_recommendations_drops_non_pool_codes():
    """LLM 编造格式合法但不在候选池的 ETF 代码 → 丢弃 (W5c)."""
    from advanced_trading_agent.roundtable.market_hotspot_autogen import (
        _coerce_etf_recommendations,
    )

    pool = [
        {"code": "512480.SH", "name": "国联安半导体ETF", "sector": "半导体"},
        {"code": "159915.SZ", "name": "易方达创业板ETF", "sector": "AI"},
    ]
    raw = [
        {"code": "512480.SH", "name": "在池内", "reason": "ok"},
        {"code": "600999.SH", "name": "编造的格式合法代码", "reason": "不在池内"},
        {"code": "159915.SZ", "name": "在池内", "reason": "ok"},
    ]
    recs, is_fallback = _coerce_etf_recommendations(raw, fallback_pool=pool)
    codes = [r.code for r in recs]
    assert codes == ["512480.SH", "159915.SZ"]
    assert "600999.SH" not in codes
    assert is_fallback is False  # 有合法 recs → 走主路径, 不算 fallback


# ── 2026-08-05 H6: fallback 路径审计字段 ──────────────────────────


def test_coerce_etf_recommendations_marks_fallback_when_no_valid_recs():
    """raw 全无效 → 走 fallback_pool top-3, is_fallback=True."""
    from advanced_trading_agent.roundtable.market_hotspot_autogen import (
        _coerce_etf_recommendations,
    )

    pool = [
        {
            "code": "512480.SH",
            "name": "国联安半导体ETF",
            "sector": "半导体",
            "score": 8.5,
        },
        {"code": "159915.SZ", "name": "易方达创业板ETF", "sector": "AI", "score": 8.2},
    ]
    recs, is_fallback = _coerce_etf_recommendations(
        [
            {"code": "600999.SH", "name": "编造 1"},
            {"code": "688999.SH", "name": "编造 2"},
        ],
        fallback_pool=pool,
    )
    assert is_fallback is True
    codes = [r.code for r in recs]
    assert codes == ["512480.SH", "159915.SZ"]


def test_fallback_path_writes_deterministic_fallback_status():
    """端到端: moderator JSON 缺失 → result.status=DETERMINISTIC_FALLBACK
    且 is_fallback_recommendation=True."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        RoundtableStatus,
    )
    from advanced_trading_agent.roundtable.market_hotspot_autogen import (
        MarketHotspotAutogenRoundtable,
    )

    async def _run_inner(**kwargs):
        msgs = [
            {"type": "TextMessage", "source": "Market_Agent", "content": "M"},
            {"type": "TextMessage", "source": "Analysis_Agent", "content": "A"},
            {"type": "TextMessage", "source": "Event_Agent", "content": "E"},
            {
                "type": "TextMessage",
                "source": "Auditor_Agent",
                "content": "Auditor 没给 JSON",
            },
            {"type": "TextMessage", "source": "Risk_Agent", "content": "R"},
        ]
        return rt._parse_output(
            msgs,
            question="市场热点",
            trade_date="2026-08-05",
            top_sectors=[{"sector": "半导体", "score": 8.5}],
            gainers=[],
            etf_pool=[
                {
                    "code": "512480.SH",
                    "name": "半导体ETF",
                    "sector": "半导体",
                    "score": 8.5,
                },
                {
                    "code": "159915.SZ",
                    "name": "创业板ETF",
                    "sector": "AI",
                    "score": 8.2,
                },
            ],
        )

    rt = MarketHotspotAutogenRoundtable(max_turns=8)
    with patch.object(rt, "_run_autogen_roundtable", _run_inner):
        result = rt.run(
            question="市场热点",
            trade_date="2026-08-05",
            top_sectors=[{"sector": "半导体", "score": 8.5}],
            gainers=[],
            etf_pool=[
                {
                    "code": "512480.SH",
                    "name": "半导体ETF",
                    "sector": "半导体",
                    "score": 8.5,
                },
                {
                    "code": "159915.SZ",
                    "name": "创业板ETF",
                    "sector": "AI",
                    "score": 8.2,
                },
            ],
        )

    assert result.is_fallback_recommendation is True
    assert result.status == RoundtableStatus.DETERMINISTIC_FALLBACK
    assert result.error_code == "moderator_json_missing"
    assert len(result.etf_recommendations) >= 1


def test_normal_path_has_is_fallback_false():
    """正常路径: moderator 给了合法 JSON → is_fallback_recommendation=False
    且 status=COMPLETED."""
    from advanced_trading_agent.roundtable.base_autogen_roundtable import (
        RoundtableStatus,
    )

    async def _run_inner(**kwargs):
        msgs = [
            {"type": "TextMessage", "source": "Market_Agent", "content": "M 发言"},
            {
                "type": "TextMessage",
                "source": "Auditor_Agent",
                "content": json.dumps(
                    {
                        "etf_recommendations": [
                            {
                                "code": "512480.SH",
                                "name": "半导体ETF",
                                "reason": "板块热度靠前",
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
            },
        ]
        return rt._parse_output(
            msgs,
            question="市场热点",
            trade_date="2026-08-05",
            top_sectors=[],
            gainers=[],
            etf_pool=[
                {
                    "code": "512480.SH",
                    "name": "半导体ETF",
                    "sector": "半导体",
                    "score": 8.5,
                }
            ],
        )

    rt = MarketHotspotAutogenRoundtable(max_turns=8)
    with patch.object(rt, "_run_autogen_roundtable", _run_inner):
        result = rt.run(
            question="市场热点",
            trade_date="2026-08-05",
            top_sectors=[],
            gainers=[],
            etf_pool=[
                {
                    "code": "512480.SH",
                    "name": "半导体ETF",
                    "sector": "半导体",
                    "score": 8.5,
                }
            ],
        )

    assert result.is_fallback_recommendation is False
    assert result.status == RoundtableStatus.COMPLETED
    assert result.to_summary_dict()["is_fallback_recommendation"] is False


def test_build_etf_kline_context(monkeypatch):
    from advanced_trading_agent.roundtable.market_hotspot_autogen import (
        _build_etf_kline_context,
    )

    rows = [
        {
            "trade_date": "2026-07-08",
            "open": 10.0,
            "high": 10.5,
            "low": 9.8,
            "close": 10.4,
        },
        {
            "trade_date": "2026-07-09",
            "open": 10.4,
            "high": 10.6,
            "low": 10.2,
            "close": 10.4,
        },
        {
            "trade_date": "2026-07-10",
            "open": 10.4,
            "high": 10.9,
            "low": 10.0,
            "close": 10.8,
        },
    ]
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_daily",
        lambda code, start_date=None, end_date=None, allow_online_repair=True: rows,
    )
    pool = [
        {"code": "512480.SH", "name": "半导体ETF", "sector": "半导体", "score": 8.5}
    ]
    ctx = _build_etf_kline_context(pool, "2026-07-10")
    assert "512480.SH" in ctx
    assert "MACD" in ctx


def test_build_etf_kline_context_empty(monkeypatch):
    from advanced_trading_agent.roundtable.market_hotspot_autogen import (
        _build_etf_kline_context,
    )

    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.local_cache.get_cached_daily",
        lambda code, start_date=None, end_date=None, allow_online_repair=True: [],
    )
    assert "(无K线数据)" in _build_etf_kline_context(
        [{"code": "512480.SH"}], "2026-07-10"
    )


# ── Risk veto filter regression tests (2026-08-04 incident) ──────────────
# 复盘 2026-08-04 22:55 圆桌: Risk 全员 block 但 UI 仍推 2 只 ETF.
# 根因: _collect_risk_blocked_etfs 用 \d{6} 抓 6 位数, 但 pool_codes
# 存的是 "513190.SH" 带后缀 → 永远不在集合里 → 过滤层不生效.


def test_risk_block_filter_drops_picks_bare_code_format():
    """Risk 发言只写 6 位数代码, 也必须能从候选池里匹配到。"""
    rt = MarketHotspotAutogenRoundtable(max_turns=8)
    pool = [
        {"code": "513190.SH", "name": "港股通金融ETF华夏", "sector": "J66"},
        {"code": "159851.SZ", "name": "金融科技ETF华宝", "sector": "J66"},
    ]
    msgs = [
        {
            "type": "TextMessage",
            "source": "Risk_Agent",
            "content": (
                "Risk 补充发言: 两只均不满足推荐条件, 建议空仓。\n"
                '{"agent": "Risk", "stance": "block", '
                '"reasons": ["无事件驱动", "513190 折溢价偏高", '
                '"159851 流动性不足"]}\n'
                "免责声明: 不构成交易建议。"
            ),
        }
    ]
    blocked = rt._collect_risk_blocked_etfs(msgs, pool)
    assert sorted(blocked) == ["159851.SZ", "513190.SH"], (
        f"Risk 显式 block 必须全部命中; 实际: {blocked}"
    )

    # 端到端: parse_output 应用过滤, etf_recommendations 应为空
    parsed = rt._parse_output(
        [
            {
                "type": "TextMessage",
                "source": "Auditor_Agent",
                "content": json.dumps(
                    {
                        "etf_recommendations": [
                            {
                                "code": "513190.SH",
                                "name": "港股通金融ETF华夏",
                                "reason": "流动性占优",
                            },
                            {
                                "code": "159851.SZ",
                                "name": "金融科技ETF华宝",
                                "reason": "弹性高",
                            },
                        ],
                        "verdict": "不构成交易建议。",
                    },
                    ensure_ascii=False,
                ),
            },
            *msgs,
        ],
        question="市场热点",
        trade_date="2026-08-04",
        top_sectors=[{"sector": "J66", "score": 0.2, "change_pct": 0.0}],
        gainers=[],
        etf_pool=pool,
    )
    assert parsed.etf_recommendations == [], (
        f"被 Risk veto 的 ETF 不应进入推荐; 实际: "
        f"{[r.code for r in parsed.etf_recommendations]}"
    )
    assert parsed.status == "degraded"
    assert parsed.error_code == "all_candidates_risk_blocked"
    assert any("risk_veto" in w for w in parsed.warnings)


def test_risk_block_filter_accepts_full_code_format():
    """Risk 发言带 .SH/.SZ 后缀时, 也要能识别。"""
    rt = MarketHotspotAutogenRoundtable(max_turns=8)
    pool = [
        {"code": "513190.SH", "name": "x", "sector": "J66"},
        {"code": "159851.SZ", "name": "y", "sector": "J66"},
    ]
    msgs = [
        {
            "type": "TextMessage",
            "source": "Risk_Agent",
            "content": (
                '{"agent": "Risk", "stance": "block", '
                '"reasons": ["513190.SH 流动性不够", "159851.SZ 折溢价异常"]}'
            ),
        }
    ]
    assert sorted(rt._collect_risk_blocked_etfs(msgs, pool)) == [
        "159851.SZ",
        "513190.SH",
    ]


def test_risk_block_filter_ignores_non_block_stance():
    """stance != block 时, 6 位数被提及也不应当成 veto。"""
    rt = MarketHotspotAutogenRoundtable(max_turns=8)
    pool = [
        {"code": "513190.SH", "name": "x", "sector": "J66"},
        {"code": "159851.SZ", "name": "y", "sector": "J66"},
    ]
    msgs = [
        {
            "type": "TextMessage",
            "source": "Risk_Agent",
            "content": (
                '{"agent": "Risk", "stance": "caution", '
                '"reasons": ["513190 折溢价偏高"]}'
            ),
        }
    ]
    assert rt._collect_risk_blocked_etfs(msgs, pool) == []


def test_risk_block_filter_ignores_codes_not_in_pool():
    """不在候选池里的 6 位数 (例如个股), 不应被误判为 ETF veto。"""
    rt = MarketHotspotAutogenRoundtable(max_turns=8)
    pool = [{"code": "513190.SH", "name": "x", "sector": "J66"}]
    msgs = [
        {
            "type": "TextMessage",
            "source": "Risk_Agent",
            "content": (
                '{"agent": "Risk", "stance": "block", '
                '"reasons": ["600519 估值偏高", "000001 大盘风险"]}'
            ),
        }
    ]
    assert rt._collect_risk_blocked_etfs(msgs, pool) == []


if __name__ == "__main__":
    test_is_valid_etf_code()
    test_roundtable_with_mocked_stream()
    test_fallback_when_auditor_json_missing()
    test_auditor_with_thinking_prose_prelude()
    test_auditor_with_short_json_general_knowledge()
    test_coerce_etf_recommendations_drops_non_pool_codes()
    test_build_etf_kline_context(monkeypatch=None) if False else None
    test_risk_block_filter_drops_picks_bare_code_format()
    test_risk_block_filter_accepts_full_code_format()
    test_risk_block_filter_ignores_non_block_stance()
    test_risk_block_filter_ignores_codes_not_in_pool()
    print("\nAll tests passed.")
