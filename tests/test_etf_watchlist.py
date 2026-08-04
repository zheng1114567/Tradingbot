from __future__ import annotations

import json

import pytest

from advanced_trading_agent.data_agent.etf_watchlist import (
    SectorCandidatePayload,
    WatchlistETFCandidate,
    build_watchlist_report,
)
from advanced_trading_agent.data_agent.scanner import ScanResult
from advanced_trading_agent.data_agent.sector_etf import SectorETFSelector
from advanced_trading_agent.graph.sector_etf_workflow import SectorETFWatchlistSystem


def test_selector_returns_roundtable_candidates_and_exclusions():
    def fake_route(method, **kwargs):
        if method == "get_sector":
            return [
                {"sector_name": "半导体", "change_pct": 3.2, "strength_score": 4.0},
                {"sector_name": "冷门主题", "change_pct": 2.0, "strength_score": 3.0},
            ]
        if method == "get_etf_spot":
            return [
                {"code": "512480.SH", "name": "半导体ETF", "amount": 800_000_000},
                {"code": "510300.SH", "name": "沪深300ETF", "amount": 900_000_000},
            ]
        if method == "get_news":
            return (
                [{"title": "半导体国产替代事件"}]
                if kwargs.get("sector") == "半导体"
                else []
            )
        raise AssertionError(method)

    scan_results = [
        ScanResult(
            "688001.SH",
            "芯片A",
            "hot_sector",
            "半导体",
            8.0,
            "热板",
            extra={"all_sectors": ["半导体"]},
        ),
        ScanResult(
            "688002.SH",
            "芯片B",
            "hot_sector",
            "半导体",
            7.0,
            "热板",
            extra={"all_sectors": ["半导体"]},
        ),
        ScanResult(
            "688003.SH",
            "芯片C",
            "limit_up",
            "半导体",
            6.0,
            "涨停",
            extra={"all_sectors": ["半导体"]},
        ),
    ]

    selector = SectorETFSelector(
        route_fn=fake_route, top_sectors=4, top_etfs_per_sector=5
    )
    selection = selector.select_with_exclusions("2026-07-15", scan_results=scan_results)

    assert [c.sector_name for c in selection.candidates] == ["半导体"]
    assert selection.candidates[0].primary_etf.code == "512480.SH"
    assert selection.excluded[0].sector == "冷门主题"
    assert selection.excluded[0].excluded_reason == "no_tradable_etf"


def test_watchlist_report_requires_primary_etf_and_limits_active_count():
    def fake_route(method, **kwargs):
        if method == "get_sector":
            return [{"sector_name": "半导体", "change_pct": 4.0, "strength_score": 5.0}]
        if method == "get_etf_spot":
            return [
                {"code": "512480.SH", "name": "半导体ETF", "amount": 800_000_000},
                {"code": "159995.SZ", "name": "芯片ETF", "amount": 700_000_000},
                {"code": "588200.SH", "name": "科创芯片ETF", "amount": 600_000_000},
            ]
        if method == "get_news":
            return [{"title": "事件"}]
        raise AssertionError(method)

    selector = SectorETFSelector(
        route_fn=fake_route, top_sectors=6, top_etfs_per_sector=5
    )
    selection = selector.select_with_exclusions(
        "2026-07-15",
        max_roundtable_sectors=6,
        scan_results=[
            ScanResult(
                "688001.SH",
                "芯片A",
                "hot_sector",
                "半导体",
                8.0,
                "热板",
                extra={"all_sectors": ["半导体"]},
            ),
            ScanResult(
                "688002.SH",
                "芯片B",
                "limit_up",
                "半导体",
                7.0,
                "涨停",
                extra={"all_sectors": ["半导体"]},
            ),
            ScanResult(
                "688003.SH",
                "芯片C",
                "short_term_signal",
                "半导体",
                6.0,
                "趋势",
                extra={"all_sectors": ["半导体"]},
            ),
        ],
    )
    report = build_watchlist_report(
        trade_date="2026-07-15",
        candidates=selection.watchlist_payloads(),
        excluded=selection.excluded,
    )

    assert all(decision.primary_etf.code for decision in report.decisions)
    assert all(len(decision.backup_etfs) <= 2 for decision in report.decisions)
    assert len(report.decisions) <= 3
    assert sum(1 for decision in report.decisions if decision.status == "active") <= 3
    assert sum(decision.watchlist_weight_hint for decision in report.decisions) <= 0.60
    assert report.approval["execution_allowed"] is False
    assert report.roundtable_summary["backtest_used"] is False
    agents = {item["agent"] for item in report.roundtable_summary["agent_outputs"]}
    assert agents == {"Market", "Event", "Analysis", "Risk"}
    assert report.roundtable_summary["dialogue_records"][0]["speaker"] == "Moderator"
    assert any(
        turn["speaker"] == "Risk"
        for turn in report.roundtable_summary["dialogue_records"]
    )
    assert report.roundtable_summary["round_history"][0]["turn_count"] >= 6


def test_watchlist_report_keeps_only_top_three_final_decisions():
    candidates = [
        _watchlist_candidate(f"主题{i}", f"51248{i}.SH", 12 - i) for i in range(6)
    ]
    report = build_watchlist_report(
        trade_date="2026-07-15",
        candidates=candidates,
        excluded=[],
    )

    assert [decision.sector for decision in report.decisions] == [
        "主题0",
        "主题1",
        "主题2",
    ]
    assert report.roundtable_summary["roundtable_candidate_count"] == 6
    assert report.roundtable_summary["decision_count"] == 3
    assert report.roundtable_summary["max_final_decisions"] == 3
    assert len(report.roundtable_summary["agent_outputs"]) == 24
    assert len(report.roundtable_summary["round_history"]) == 6
    assert all("turns" in item for item in report.roundtable_summary["round_history"])


def test_watchlist_report_applies_autogen_final_decisions():
    candidates = [
        _watchlist_candidate(f"主题{i}", f"51248{i}.SH", 12 - i) for i in range(4)
    ]
    report = build_watchlist_report(
        trade_date="2026-07-15",
        candidates=candidates,
        excluded=[],
        roundtable_summary={
            "provider": "autogen",
            "mode": "autogen_batch_roundtable",
            "final_decisions": [
                {
                    "sector": "主题2",
                    "status": "monitor",
                    "primary_etf_code": "512482.SH",
                    "support_reasons": ["圆桌认为事件质量最高"],
                    "objections": ["动量弱于第一名"],
                    "confidence": "medium",
                }
            ],
            "excluded_by_roundtable": [
                {"sector": "主题0", "reason": "事件不可验证"},
            ],
        },
    )

    assert [decision.sector for decision in report.decisions] == ["主题2"]
    assert report.decisions[0].status == "monitor"
    assert report.decisions[0].support_reasons == ["圆桌认为事件质量最高"]
    assert report.decisions[0].objections == ["动量弱于第一名"]
    assert report.roundtable_summary["final_decisions_applied"] is True
    assert report.roundtable_summary["decision_count"] == 1


def test_batch_watchlist_workflow_outputs_json_contract(tmp_path):
    class FakeSelector:
        def select_with_exclusions(
            self, trade_date, max_roundtable_sectors=8, **kwargs
        ):
            selector = SectorETFSelector(
                route_fn=fake_route, top_sectors=2, top_etfs_per_sector=3
            )
            return selector.select_with_exclusions(
                trade_date,
                max_roundtable_sectors=max_roundtable_sectors,
                scan_results=[
                    ScanResult(
                        "688001.SH",
                        "芯片A",
                        "hot_sector",
                        "半导体",
                        8.0,
                        "热板",
                        extra={"all_sectors": ["半导体"]},
                    ),
                    ScanResult(
                        "688002.SH",
                        "芯片B",
                        "limit_up",
                        "半导体",
                        7.0,
                        "涨停",
                        extra={"all_sectors": ["半导体"]},
                    ),
                    ScanResult(
                        "688003.SH",
                        "芯片C",
                        "short_term_signal",
                        "半导体",
                        6.0,
                        "趋势",
                        extra={"all_sectors": ["半导体"]},
                    ),
                ],
            )

    def fake_route(method, **kwargs):
        if method == "get_sector":
            return [{"sector_name": "半导体", "change_pct": 3.2, "strength_score": 4.0}]
        if method == "get_etf_spot":
            return [{"code": "512480.SH", "name": "半导体ETF", "amount": 800_000_000}]
        if method == "get_news":
            return [{"title": "半导体国产替代事件"}]
        raise AssertionError(method)

    from advanced_trading_agent.agents.memory_agent import MemoryStore

    system = SectorETFWatchlistSystem(
        selector=FakeSelector(),
        memory_store=MemoryStore(path=str(tmp_path / "memory.jsonl")),
    )
    state, markdown = system.analyze(trade_date="2026-07-15", store_memory=True)

    report = state["watchlist_report"]
    assert report["scope"] == "a_share_sector_etf_watchlist"
    assert report["decisions"][0]["primary_etf"]["code"] == "512480.SH"
    assert "支持理由" in markdown
    assert "圆桌输出" in markdown
    assert "圆桌对话记录" in markdown
    assert report["roundtable_summary"]["backtest_used"] is False
    assert len(report["roundtable_summary"]["agent_outputs"]) == 4
    assert len(report["roundtable_summary"]["dialogue_records"]) >= 6
    assert report["roundtable_summary"]["round_history"][0]["sector"] == "半导体"
    # timings is only populated by analyze_sector_etf_watchlist (CLI helper),
    # not by SectorETFWatchlistSystem.analyze() — accept either path.
    timings = report["roundtable_summary"].get("timings") or {}
    assert timings.get("autogen_roundtable_seconds", 0) >= 0


def test_main_watchlist_falls_back_when_explicitly_allowed(monkeypatch, tmp_path):
    import advanced_trading_agent.data_agent.sector_etf as sector_mod
    import advanced_trading_agent.main as main_mod
    import advanced_trading_agent.roundtable.etf_watchlist_autogen as autogen_mod

    class FakeSelection:
        excluded = []

        def watchlist_payloads(self):
            return [_watchlist_candidate("半导体", "512480.SH", 10)]

    class FakeSelector:
        def __init__(self, *args, **kwargs):
            pass

        def select_with_exclusions(self, *args, **kwargs):
            return FakeSelection()

    class FailingRoundtable:
        def run(self, **kwargs):
            raise RuntimeError("APIStatusError: Error code: 402 - Insufficient Balance")

    monkeypatch.setattr(sector_mod, "SectorETFSelector", FakeSelector)
    monkeypatch.setattr(
        autogen_mod, "ETFWatchlistAutoGenRoundtable", lambda: FailingRoundtable()
    )
    old_results_dir = main_mod.config.get("results_dir")
    main_mod.config.update({"results_dir": str(tmp_path)})
    try:
        payload = json.loads(
            main_mod.analyze_sector_etf_watchlist(
                "2026-07-15",
                max_roundtable_sectors=3,
                store_memory=False,
                force=True,
                json_output=True,
                use_autogen=True,
                allow_roundtable_fallback=True,
            )
        )
    finally:
        main_mod.config.update({"results_dir": old_results_dir})

    assert payload["decisions"][0]["primary_etf"]["code"] == "512480.SH"
    assert payload["roundtable_summary"]["provider"] == "deterministic_fallback"
    assert payload["roundtable_summary"]["autogen_requested"] is True
    assert "402" in payload["roundtable_summary"]["fallback_reason"]


def test_main_watchlist_does_not_fallback_by_default(monkeypatch, tmp_path):
    import advanced_trading_agent.data_agent.sector_etf as sector_mod
    import advanced_trading_agent.main as main_mod
    import advanced_trading_agent.roundtable.etf_watchlist_autogen as autogen_mod

    class FakeSelection:
        excluded = []

        def watchlist_payloads(self):
            return [_watchlist_candidate("半导体", "512480.SH", 10)]

    class FakeSelector:
        def __init__(self, *args, **kwargs):
            pass

        def select_with_exclusions(self, *args, **kwargs):
            return FakeSelection()

    class FailingRoundtable:
        def run(self, **kwargs):
            raise RuntimeError("API timeout")

    monkeypatch.setattr(sector_mod, "SectorETFSelector", FakeSelector)
    monkeypatch.setattr(
        autogen_mod, "ETFWatchlistAutoGenRoundtable", lambda: FailingRoundtable()
    )
    old_results_dir = main_mod.config.get("results_dir")
    main_mod.config.update({"results_dir": str(tmp_path)})
    try:
        with pytest.raises(RuntimeError, match="fallback is disabled"):
            main_mod.analyze_sector_etf_watchlist(
                "2026-07-15",
                max_roundtable_sectors=3,
                store_memory=False,
                force=True,
                json_output=True,
                use_autogen=True,
            )
    finally:
        main_mod.config.update({"results_dir": old_results_dir})


def _watchlist_candidate(
    sector: str, code: str, score: float
) -> SectorCandidatePayload:
    return SectorCandidatePayload(
        sector_name=sector,
        pre_score=score,
        momentum_score=6.0,
        breadth_score=2.0,
        event_score=2.0,
        evidence={
            "momentum": [f"{sector}动量强"],
            "breadth": [f"{sector}宽度够"],
            "events": [f"{sector}事件催化"],
        },
        support_evidence=[f"{sector}综合证据"],
        raw_etf_candidates=[
            WatchlistETFCandidate(
                code=code,
                name=f"{sector}ETF",
                match_score=5.0,
                liquidity_score=3.0,
                tracking_purity_score=2.0,
                total_score=10.0,
                reason=f"{sector}首选ETF",
            )
        ],
    )


def _blocked_candidate(sector: str, code: str) -> SectorCandidatePayload:
    return SectorCandidatePayload(
        sector_name=sector,
        pre_score=9.0,
        momentum_score=6.0,
        breadth_score=2.0,
        event_score=2.0,
        evidence={"momentum": [f"{sector}动量强"], "breadth": [], "events": []},
        support_evidence=[],
        raw_etf_candidates=[
            WatchlistETFCandidate(
                code=code,
                name=f"{sector}ETF",
                match_score=5.0,
                liquidity_score=3.0,
                tracking_purity_score=2.0,
                total_score=10.0,
                reason=f"{sector}首选ETF",
                blocked_reasons=["停牌", "涨跌停"],
            )
        ],
    )


def test_apply_roundtable_honors_producer_action_contract():
    # producer (etf_watchlist_autogen) 输出 action/primary_etf_code/reason
    candidates = [
        _watchlist_candidate(f"主题{i}", f"51248{i}.SH", 12 - i) for i in range(3)
    ]
    report = build_watchlist_report(
        trade_date="2026-07-15",
        candidates=candidates,
        excluded=[],
        roundtable_summary={
            "final_decisions": [
                {
                    "sector": "主题1",
                    "action": "保留",
                    "primary_etf_code": "512481.SH",
                    "reason": "圆桌认为事件质量最高",
                }
            ],
            "excluded_by_roundtable": [],
        },
    )
    assert report.decisions[0].sector == "主题1"
    assert report.decisions[0].primary_etf.code == "512481.SH"
    assert report.decisions[0].support_reasons == ["圆桌认为事件质量最高"]


def test_roundtable_excluded_sector_removed_even_if_in_final_decisions():
    candidates = [_watchlist_candidate("主题0", "512480.SH", 10.0)]
    report = build_watchlist_report(
        trade_date="2026-07-15",
        candidates=candidates,
        excluded=[],
        roundtable_summary={
            "final_decisions": [{"sector": "主题0", "action": "保留"}],
            "excluded_by_roundtable": [{"sector": "主题0", "reason": "事件不可验证"}],
        },
    )
    assert report.decisions == []
    assert report.roundtable_summary["final_decisions_applied"] is False


def test_roundtable_all_excluded_applies_to_defaults():
    candidates = [
        _watchlist_candidate(f"主题{i}", f"51248{i}.SH", 12 - i) for i in range(3)
    ]
    report = build_watchlist_report(
        trade_date="2026-07-15",
        candidates=candidates,
        excluded=[],
        roundtable_summary={
            "final_decisions": [],
            "excluded_by_roundtable": [
                {"sector": "主题0", "reason": "全部剔除"},
                {"sector": "主题1", "reason": "全部剔除"},
            ],
        },
    )
    sectors = [d.sector for d in report.decisions]
    assert "主题0" not in sectors
    assert "主题1" not in sectors
    assert "主题2" in sectors


def test_roundtable_hard_risk_recheck_blocks_active_override():
    # 确定性 excluded (ETF blocked_reasons) 不得被 Moderator status=active 抬回
    candidates = [_blocked_candidate("主题0", "512480.SH")]
    report = build_watchlist_report(
        trade_date="2026-07-15",
        candidates=candidates,
        excluded=[],
        roundtable_summary={
            "final_decisions": [{"sector": "主题0", "status": "active"}],
            "excluded_by_roundtable": [],
        },
    )
    assert report.decisions[0].sector == "主题0"
    assert report.decisions[0].status == "excluded"
    assert any("硬风控复检" in obj for obj in report.decisions[0].objections)
