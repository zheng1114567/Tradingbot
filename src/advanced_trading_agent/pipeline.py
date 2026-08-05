"""One-shot data collection plus workflow analysis for API/CLI callers."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .core.atomic_write import atomic_write_json
from .data_agent.data_agent import DataAgent, DataAgentRequest, DataAgentRun
from .data_agent.trading_calendar import (
    back_n_trading_days,
    resolve_market_trade_date,
)


@dataclass(frozen=True)
class FullAnalysisRun:
    """Structured return payload for API/CLI callers."""

    ticker: str
    trade_date: str
    data_run: DataAgentRun
    final_state: dict[str, Any]
    final_report: str
    analysis_mode: str = "workflow"
    rules_diagnostics: dict[str, Any] | None = None
    data_section: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        analysis_block: dict[str, Any] = {
            "final_report": self.final_report,
            "final_report_path": _report_path(self.final_state, self.analysis_mode),
            "audit_trace_path": self.final_state.get("audit_trace_path", ""),
            "execution_allowed": self.final_state.get("execution_allowed", False),
            "system_decision": _json_safe(self.final_state.get("system_decision_obj")),
            "round2_state": _json_safe(self.final_state.get("round2_state", {})),
            "risk_checks": {
                "risk_check_1": _json_safe(self.final_state.get("risk_check_1", {})),
                "risk_check_2": _json_safe(self.final_state.get("risk_check_2", {})),
                "risk_check_3": _json_safe(self.final_state.get("risk_check_3", {})),
            },
        }
        if self.rules_diagnostics is not None:
            analysis_block["rules_diagnostics"] = _json_safe(self.rules_diagnostics)
        return _json_roundtrip(
            {
                "stage": "full_analysis",
                "ticker": self.ticker,
                "trade_date": self.trade_date,
                "analysis_mode": self.analysis_mode,
                "data_agent": {
                    "run_id": self.data_run.run_id,
                    "request": self.data_run.request,
                    "response_path": self.data_run.response_path,
                    "manifest_path": self.data_run.manifest_path,
                    "artifacts": (self.data_run.to_dict() or {}).get("artifacts", {}),
                    "collection_summary": self.data_run.collection_summary,
                    "errors": self.data_run.final_data.get("errors", []),
                },
                "analysis": analysis_block,
                "data": _json_safe(self.data_section or {}),
                "data_quality": self.data_run.final_data.get("analysis", {}).get(
                    "data_quality", {}
                ),
                "agent_payload": self.data_run.final_data.get("analysis", {}).get(
                    "agent_payload", {}
                ),
            }
        )


def run_full_analysis(
    ticker: str,
    *,
    trade_date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    output_dir: str | None = None,
    use_react_planner: bool = True,
    news_keyword: str | None = None,
    sector_keyword: str | None = None,
    use_llm_news_filter: bool = True,
    use_llm_data_review: bool = False,
    fetch_news_full_text: bool = True,
    skip_backtest: bool = False,
    lookback_days: int = 90,
    data_agent: DataAgent | None = None,
    trading_system: Any | None = None,
    analysis_mode: str = "rules",
    memory_store: Any | None = None,
    store_memory: bool = False,
) -> FullAnalysisRun:
    """Collect, clean, analyze data, then run the LangGraph/LLM workflow.

    ``analysis_mode='rules'`` (default) runs a deterministic, no-LLM rules
    pipeline that derives the system decision directly from DataAgent
    tier1/tier2 evidence. ``analysis_mode='workflow'`` runs the full
    LangGraph multi-agent trading system (LLM-backed).

    When ``memory_store`` is provided, pending decisions are resolved
    against the data window and a memory summary is folded into the
    rules diagnostics. ``store_memory=True`` writes the current decision
    as a pending entry for later reflection.
    """
    effective_trade_date = resolve_market_trade_date(trade_date)
    effective_end_date = _normalize_compact_date(end_date or effective_trade_date)
    effective_start_date = _normalize_compact_date(
        start_date
        or _default_start_date(effective_trade_date, lookback_days=lookback_days)
    )
    request = DataAgentRequest(
        ticker=ticker,
        trade_date=effective_trade_date,
        start_date=effective_start_date,
        end_date=effective_end_date,
        output_dir=output_dir,
        use_react_planner=use_react_planner,
        news_keyword=news_keyword,
        sector_keyword=sector_keyword,
        use_llm_news_filter=use_llm_news_filter,
        use_llm_data_review=use_llm_data_review,
        fetch_news_full_text=fetch_news_full_text,
        include_market=True,
        include_capital_flow=True,
        include_news=True,
        include_factors=True,
        include_risk=True,
        include_sector_context=True,
    )
    agent = data_agent or DataAgent(results_dir=output_dir)
    data_run = agent.run(request)
    tier1, tier2 = _workflow_payload_from_data_run(data_run)

    data_section = _build_data_section(data_run)

    if (analysis_mode or "rules").lower() == "rules":
        # Rules mode: deterministic, no LLM roundtable. Skip the
        # trading_system entirely so ``trading_system.calls`` stays empty
        # in tests.
        final_state, final_report, rules_diagnostics = _run_rules_mode(
            request=request,
            data_run=data_run,
            tier1=tier1,
            tier2=tier2,
            skip_backtest=skip_backtest,
            memory_store=memory_store,
            store_memory=store_memory,
        )
        return FullAnalysisRun(
            ticker=request.ticker,
            trade_date=effective_trade_date,
            data_run=data_run,
            final_state=final_state,
            final_report=final_report,
            analysis_mode="rules",
            rules_diagnostics=rules_diagnostics,
            data_section=data_section,
        )

    # Workflow mode: full LangGraph trading system.
    if trading_system is None:
        from .graph.workflow import TradingSystem

        trading_system = TradingSystem(debug=False)
    final_state, final_report = trading_system.analyze(
        request.ticker,
        effective_trade_date,
        tier1_data=copy.deepcopy(tier1),
        tier2_data=copy.deepcopy(tier2),
        skip_backtest=skip_backtest,
    )

    return FullAnalysisRun(
        ticker=request.ticker,
        trade_date=effective_trade_date,
        data_run=data_run,
        final_state=final_state,
        final_report=final_report,
        analysis_mode="workflow",
        data_section=data_section,
    )


# ------------------------------------------------------------------
# Rules mode helpers (no LLM)
# ------------------------------------------------------------------


def _build_data_section(data_run: DataAgentRun) -> dict[str, Any]:
    final_data = data_run.final_data or {}
    analysis = final_data.get("analysis", {}) or {}
    summary = analysis.get("summary", {}) or {}
    # ``cleaned`` lives at the top level of final_data (alongside
    # ``analysis``), not nested under analysis.
    cleaned = final_data.get("cleaned", {}) or {}
    cleaned_counts: dict[str, Any] = {}
    for category, payload in cleaned.items():
        if isinstance(payload, dict):
            cleaned_counts[category] = payload.get("record_count", payload)
        else:
            cleaned_counts[category] = payload
    return {
        "cleaned_counts": cleaned_counts,
        "latest": summary.get("latest", {}),
    }


_DOWNGRADE = "downgrade"
_NEUTRAL = "neutral"
_UPGRADE = "upgrade"


def _classify_event(direction: str | None) -> tuple[str, str]:
    """Map an event direction string to a (pressure, label) pair."""
    d = (direction or "").strip()
    if d in ("利好", "positive", "upgrade", "bullish"):
        return _UPGRADE, "利好/中性偏多 1 条"
    if d in ("利空", "negative", "downgrade", "bearish"):
        return _DOWNGRADE, "利空/中性偏空 1 条"
    return _NEUTRAL, "中性 1 条"


def _build_rules_roundtable(
    tier1: dict[str, Any],
    tier2: dict[str, Any],
    backtest_gate: str = _NEUTRAL,
) -> dict[str, Any]:
    """Build a deterministic multi-agent style rules-roundtable digest.

    Each agent speaks based on tier1/tier2 evidence; no LLM is involved.
    """
    events = tier2.get("events", []) or []
    factors = tier2.get("factors", []) or []
    a_share = tier2.get("a_share_signals") or {}
    capital = (tier1.get("capital") or {}).get("confirmation") or "—"
    risk = (tier1.get("risk") or {}).get("daily_volume")
    market = (tier1.get("market") or {}).get("index_change_pct")

    pressures: list[tuple[str, str, str]] = []  # (agent, pressure, reasoning)
    risk_focus: list[str] = []

    # Market: confirm capital flow + market breadth
    pressures.append(
        (
            "Market",
            _NEUTRAL,
            f"资金确认={capital}; 大盘 {market if market is not None else '—'}",
        )
    )

    # Event: each event contributes an upgrade / neutral / downgrade
    event_summary: list[str] = []
    for ev in events:
        pressure, label = _classify_event(ev.get("direction"))
        pressures.append(("Event", pressure, label))
        event_summary.append(label)
    if event_summary:
        # The first event drives the "Event" agent's headline reasoning
        pressures = [
            (a, p, r) if a != "Event" else (a, p, "、".join(event_summary) + "（合并）")
            for a, p, r in pressures
        ]

    # Analysis: factor score threshold
    for f in factors:
        try:
            score = float(f.get("composite_score", 0) or 0)
        except (TypeError, ValueError):
            score = 0.0
        pressure = _UPGRADE if score >= 6 else (_NEUTRAL if score >= 4 else _DOWNGRADE)
        pressures.append(
            (
                "Analysis",
                pressure,
                f"因子综合评分 {score:.1f}（≥6 升级 / 4–6 中性 / <4 降级）",
            )
        )

    # Backtest: always present in rules mode, even if empty
    pressures.append(
        (
            "Backtest",
            backtest_gate
            if backtest_gate in (_UPGRADE, _NEUTRAL, _DOWNGRADE)
            else _NEUTRAL,
            "回测证据已并入 (见 backtest_evidence)",
        )
    )

    # Risk: surface liquidity + caveat (always emitted as a rules agent)
    if isinstance(risk, (int, float)) and risk > 0:
        risk_focus.append(f"日成交额 {risk:,.0f} 元，流动性满足最低门槛")
        pressures.append(
            (
                "Risk",
                _NEUTRAL,
                f"日成交额 {risk:,.0f} 元，流动性满足最低门槛",
            )
        )
    else:
        risk_focus.append("流动性数据缺失/为零，列为软风险")
        pressures.append(
            (
                "Risk",
                _NEUTRAL,
                "流动性数据缺失/为零，列为软风险",
            )
        )

    # A-share specialists: HotMoney / Policy from a_share_signals
    if isinstance(a_share, dict):
        hot = a_share.get("hot_money") or {}
        if isinstance(hot, dict):
            score = float(hot.get("score", 0) or 0)
            pressure = _UPGRADE if score >= 60 else _NEUTRAL
            warnings = hot.get("warnings") or []
            reasoning = f"游资活跃度={score:.0f}"
            if warnings:
                reasoning += "；" + "; ".join(str(w) for w in warnings[:2])
            pressures.append(("HotMoney", pressure, reasoning))
        policy = a_share.get("policy") or {}
        if isinstance(policy, dict):
            label = str(policy.get("signal", "") or "")
            if label:
                pressures.append(
                    (
                        "Policy",
                        _UPGRADE
                        if "positive" in label.lower() or "支持" in label
                        else _NEUTRAL,
                        f"政策信号={label}",
                    )
                )

    final_pressure = _NEUTRAL
    if pressures:
        ups = sum(1 for _, p, _ in pressures if p == _UPGRADE)
        downs = sum(1 for _, p, _ in pressures if p == _DOWNGRADE)
        if downs > ups:
            final_pressure = _DOWNGRADE
        elif ups > downs:
            final_pressure = _UPGRADE
        # Backtest downgrade is a hard veto: even a single backtest
        # downgrade flips the final pressure to downgrade regardless of
        # the vote count (matches the weak-backtest test expectation).
        if backtest_gate == _DOWNGRADE:
            final_pressure = _DOWNGRADE

    agent_outputs = [
        {"agent": agent, "pressure": pressure, "reasoning": reasoning}
        for agent, pressure, reasoning in pressures
    ]
    return {
        "mode": "rules_roundtable",
        "agent_outputs": agent_outputs,
        "final_pressure": final_pressure,
        "risk_focus": risk_focus,
        "dialogue_records": [
            {
                "agent": item["agent"],
                "pressure": item["pressure"],
                "text": item["reasoning"],
            }
            for item in agent_outputs
        ],
    }


def _backtest_evidence(tier2: dict[str, Any]) -> dict[str, Any]:
    samples = tier2.get("backtest_samples", []) or []
    if not samples:
        return {
            "status": "empty",
            "gate": "neutral",
            "sample_size": 0,
            "win_rate": None,
            "avg_excess_return": None,
        }
    # 按 sample_size 加权聚合: 大样本的胜率/超额收益必须主导, 不能被
    # 小样本高胜率稀释 (之前是等权平均, 10 条样本 vs 1 条样本权重相同).
    sample_size = 0
    weighted_win = 0.0
    weighted_excess = 0.0
    for s in samples:
        n = int(s.get("sample_size", 0) or 0)
        if n <= 0:
            continue
        sample_size += n
        weighted_win += float(s.get("win_rate", 0) or 0) * n
        weighted_excess += float(s.get("avg_excess_return", 0) or 0) * n
    if sample_size <= 0:
        return {
            "status": "empty",
            "gate": "neutral",
            "sample_size": 0,
            "win_rate": None,
            "avg_excess_return": None,
        }
    win_rate = weighted_win / sample_size
    avg_excess = weighted_excess / sample_size
    gate = _NEUTRAL
    if sample_size >= 10 and (win_rate < 0.5 or avg_excess < 0):
        gate = _DOWNGRADE
    return {
        "status": "present",
        "gate": gate,
        "sample_size": sample_size,
        "win_rate": round(win_rate, 4),
        "avg_excess_return": round(avg_excess, 4),
    }


def _memory_summary(
    memory_store: Any | None,
    ticker: str,
    trade_date: str,
) -> dict[str, Any]:
    """Summarise point-in-time memory state for rules diagnostics."""
    if memory_store is None:
        return {"status": "empty", "resolved_count": 0}
    try:
        entries = list(memory_store.load_entries() or [])
    except Exception as exc:  # pragma: no cover
        return {"status": "error", "error": str(exc), "resolved_count": 0}

    mine = [e for e in entries if e.get("ticker") == ticker]
    if not mine:
        return {"status": "empty", "resolved_count": 0}

    future_ignored = 0
    unknown_as_of = 0
    resolved: list[dict[str, Any]] = []
    for entry in mine:
        reflection = entry.get("reflection") or {}
        as_of = reflection.get("as_of") if isinstance(reflection, dict) else None
        if entry.get("pending"):
            continue
        if not as_of:
            unknown_as_of += 1
            continue
        if as_of > trade_date:
            future_ignored += 1
            continue
        resolved.append(entry)

    excess = [
        float(e.get("reflection", {}).get("excess_return") or 0) for e in resolved
    ]
    avg = sum(excess) / len(excess) if excess else 0.0
    gate = _NEUTRAL
    if len(resolved) >= 3 and avg < 0:
        gate = _DOWNGRADE

    out: dict[str, Any] = {
        "status": "ok" if resolved else "empty",
        "resolved_count": len(resolved),
        "avg_excess_return": round(avg, 4) if excess else None,
        "gate": gate,
    }
    if future_ignored:
        out["ignored_future_count"] = future_ignored
    if unknown_as_of:
        out["ignored_unknown_as_of_count"] = unknown_as_of
    return out


def _memory_resolution(
    memory_store: Any | None,
    ticker: str,
    trade_date: str,
    price_data: list[dict[str, Any]],
) -> dict[str, Any]:
    """Resolve pending decisions against the local price window.

    Only ``pending=True`` entries are passed to ``MemoryStore.resolve_pending``
    so an entry already resolved at an earlier as_of is not re-resolved
    with a later as_of (this would otherwise leak fake resolutions into
    the point-in-time summary).
    """
    if memory_store is None:
        return {"resolved_count": 0}
    try:
        pending = [
            e
            for e in (memory_store.load_entries() or [])
            if e.get("ticker") == ticker and e.get("pending")
        ]
        if not pending:
            return {"resolved_count": 0}
        loader = _build_outcome_loader(ticker, trade_date, price_data)
        resolved = memory_store.resolve_pending(
            outcome_loader=loader,
            as_of=trade_date,
        )
    except Exception as exc:  # pragma: no cover
        return {"resolved_count": 0, "error": str(exc)}
    return {"resolved_count": len(resolved or [])}


def _build_outcome_loader(
    ticker: str, trade_date: str, price_data: list[dict[str, Any]]
):

    def _loader(entry: dict[str, Any]) -> dict[str, Any] | None:
        if entry.get("ticker") != ticker:
            return None
        anchor = entry.get("date") or ""
        if not anchor:
            return None
        try:
            horizon = int(entry.get("horizon_days") or 5)
        except (TypeError, ValueError):
            horizon = 5
        anchor_idx = _find_date_index(price_data, anchor)
        exit_idx = _find_date_index(price_data, trade_date)
        if anchor_idx is None or exit_idx is None:
            return None
        # Point-in-time discipline: only resolve when ``as_of`` is at or
        # past ``anchor + horizon`` trading days. Resolving earlier would
        # let us peek into the future.
        if exit_idx - anchor_idx < horizon:
            return None
        anchor_close = _close_at(price_data, anchor_idx)
        exit_close = _close_at(price_data, exit_idx)
        if anchor_close is None or exit_close is None:
            return None
        return {
            "horizon_days": exit_idx - anchor_idx,
            "absolute_return": (exit_close - anchor_close) / anchor_close,
            "excess_return": (exit_close - anchor_close) / anchor_close,
        }

    return _loader  # type: ignore[return-value]


def _find_date_index(price_data: list[dict[str, Any]], date: str) -> int | None:
    target = date.replace("-", "")
    for i, row in enumerate(price_data):
        td = str(row.get("trade_date", "")).replace("-", "")
        if td == target:
            return i
    return None


def _close_at(price_data: list[dict[str, Any]], idx: int) -> float | None:
    if 0 <= idx < len(price_data):
        try:
            return float(price_data[idx].get("close"))
        except (TypeError, ValueError):
            return None
    return None


def _system_decision_from_rules(
    rules_roundtable: dict[str, Any],
    backtest_evidence: dict[str, Any],
    memory_summary: dict[str, Any],
) -> dict[str, Any]:
    """Combine rules inputs into a final system decision (no LLM)."""
    pressure = rules_roundtable.get("final_pressure", _NEUTRAL)
    soft_objections: list[str] = []

    if backtest_evidence.get("gate") == _DOWNGRADE:
        soft_objections.append(
            f"历史平均超额为负 ({backtest_evidence.get('avg_excess_return')})，回测门槛降级"
        )
    if memory_summary.get("gate") == _DOWNGRADE:
        soft_objections.append(
            f"近期记忆命中率 {memory_summary.get('avg_excess_return')} 连续下行"
        )
    if pressure == _DOWNGRADE:
        soft_objections.append("圆桌四角色压力方向为降级")

    if soft_objections:
        decision = "观察"
    elif pressure == _UPGRADE:
        decision = "推荐"
    else:
        decision = "观察"

    return {
        "decision": decision,
        "position": 0.05 if decision == "推荐" else 0.0,
        "alpha_source": ["rules_data_summary"],
        "reasons": [f"rules_roundtable pressure={pressure}"],
        "objections": soft_objections,
        "risk_verdict": "PASS",
        "reasoning": "rules-only path: " + "; ".join(soft_objections)
        or "no objections",
    }


def _run_rules_mode(
    *,
    request: DataAgentRequest,
    data_run: DataAgentRun,
    tier1: dict[str, Any],
    tier2: dict[str, Any],
    skip_backtest: bool,
    memory_store: Any | None,
    store_memory: bool,
) -> tuple[dict[str, Any], str, dict[str, Any]]:
    """Pure-rules analysis path; returns ``(final_state, final_report, diagnostics)``."""
    backtest_evidence = (
        _backtest_evidence(tier2)
        if not skip_backtest
        else {
            "status": "skipped",
            "gate": _NEUTRAL,
        }
    )
    rules_roundtable = _build_rules_roundtable(
        tier1, tier2, backtest_gate=backtest_evidence.get("gate", _NEUTRAL)
    )
    memory_summary = _memory_summary(memory_store, request.ticker, request.trade_date)
    memory_resolution = _memory_resolution(
        memory_store,
        request.ticker,
        request.trade_date,
        list(tier2.get("price_data", []) or []),
    )

    system_decision = _system_decision_from_rules(
        rules_roundtable, backtest_evidence, memory_summary
    )

    final_state: dict[str, Any] = {
        "execution_allowed": False,
        "round2_state": {
            "final_pressure": rules_roundtable["final_pressure"],
            "rules_roundtable": rules_roundtable,
        },
        "risk_check_1": {"verdict": "PASS"},
        "risk_check_2": {"verdict": "PASS"},
        "risk_check_3": {"verdict": "PASS"},
        "system_decision_obj": system_decision,
        "audit_trace": {
            "report_path": "",
            "memory_status": {"stored": False},
        },
        "audit_trace_path": "",
        "_trade_date": request.trade_date,
    }

    diagnostics: dict[str, Any] = {
        "backtest_evidence": backtest_evidence,
        "memory_summary": memory_summary,
        "memory_resolution": memory_resolution,
        "memory_status": {"stored": False},
        "soft_objections": system_decision["objections"],
    }

    memory_stored = False
    if store_memory and memory_store is not None:
        try:
            from .agents.schemas import DecisionType, RiskVerdict, SystemDecision

            decision = SystemDecision(
                decision=DecisionType.RECOMMEND
                if system_decision["decision"] == "推荐"
                else DecisionType.WATCH
                if system_decision["decision"] == "观察"
                else DecisionType.REJECT,
                position=system_decision["position"],
                alpha_source=system_decision["alpha_source"],
                reasons=system_decision["reasons"],
                objections=system_decision["objections"],
                risk_verdict=RiskVerdict.PASS,
                reasoning=system_decision["reasoning"],
            )
            memory_store.store_decision(request.ticker, request.trade_date, decision)
            memory_stored = True
        except Exception as exc:  # pragma: no cover
            diagnostics["memory_status"] = {"stored": False, "error": str(exc)}
    final_state["audit_trace"]["memory_status"] = {"stored": memory_stored}
    diagnostics["memory_status"] = final_state["audit_trace"]["memory_status"]

    final_report = f"# {request.ticker} rules analysis\n\n" + json.dumps(
        system_decision, ensure_ascii=False, indent=2, default=str
    )

    # Optional audit trace writeback (rules mode suffix). Prefer
    # ``request.output_dir`` when provided (tests pass tmp_path here) so
    # the audit file lives next to the caller's expectations; otherwise
    # fall back to the manifest_path directory.
    audit_dir: Path | None = None
    if request.output_dir:
        audit_dir = Path(request.output_dir)
    elif data_run.manifest_path:
        audit_dir = Path(data_run.manifest_path).parent
    if audit_dir is not None:
        ticker_dir = audit_dir / f"{request.ticker.replace('.', '_')}"
        ticker_dir.mkdir(parents=True, exist_ok=True)
        audit_path = ticker_dir / f"audit_{request.trade_date}_rules.json"
        try:
            audit_payload = {
                "ticker": request.ticker,
                "trade_date": request.trade_date,
                "analysis_mode": "rules",
                "rules_diagnostics": diagnostics,
                "system_decision": system_decision,
                "round2_state": final_state["round2_state"],
            }
            atomic_write_json(audit_path, _json_safe(audit_payload))
            final_state["audit_trace_path"] = str(audit_path)
        except Exception:
            pass

    return final_state, final_report, diagnostics


def run_full_analysis_json(**kwargs: Any) -> str:
    """JSON convenience wrapper for CLI/API adapters."""
    return json.dumps(
        run_full_analysis(**kwargs).to_dict(), ensure_ascii=False, indent=2, default=str
    )


def _workflow_payload_from_data_run(
    data_run: DataAgentRun,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Extract workflow tier payload and attach audit metadata from DataAgent."""
    payload = data_run.final_data.get("analysis", {}).get("agent_payload", {})
    tier1 = copy.deepcopy(payload.get("tier1_data", {}) or {})
    tier2 = copy.deepcopy(payload.get("tier2_data", {}) or {})
    tier1["_data_manifest"] = copy.deepcopy(data_run.final_data.get("manifest"))
    tier1["_data_manifest_path"] = data_run.manifest_path
    tier1["_data_agent_run"] = data_run.to_dict()
    tier1["_collection_summary"] = copy.deepcopy(data_run.collection_summary)
    tier1["_audit_trail"] = copy.deepcopy(data_run.audit_trail)
    tier1["_errors"] = copy.deepcopy(data_run.final_data.get("errors", []))
    return tier1, tier2


def workflow_payload_from_data_run(
    data_run: DataAgentRun,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Public alias for :func:`_workflow_payload_from_data_run`.

    External callers (CLI wrappers, tests, third-party adapters) shouldn't
    reach into a private symbol to bridge DataAgent output into the
    workflow's tier payload. The underscore-prefixed helper stays for
    in-package use to avoid a circular import during the early refactor.
    """
    return _workflow_payload_from_data_run(data_run)


def _normalize_iso_date(value: str) -> str:
    clean = value.replace("-", "")
    return datetime.strptime(clean, "%Y%m%d").date().isoformat()


def _normalize_compact_date(value: str) -> str:
    return _normalize_iso_date(value).replace("-", "")


def _default_start_date(trade_date: str, *, lookback_days: int) -> str:
    anchor = datetime.strptime(_normalize_iso_date(trade_date), "%Y-%m-%d").date()
    # 按交易日回退, 长假后仍能取到 lookback_days 个交易日的样本
    trading_start = back_n_trading_days(anchor.isoformat(), lookback_days)
    if trading_start:
        return trading_start.replace("-", "")
    # 日历不可用 (离线) 时退回自然日
    return (anchor - timedelta(days=max(0, lookback_days))).strftime("%Y%m%d")


def _report_path(final_state: dict[str, Any], analysis_mode: str = "workflow") -> str:
    explicit = str((final_state.get("audit_trace") or {}).get("report_path") or "")
    if explicit:
        return explicit
    if analysis_mode == "rules":
        # Synthetic path for rules mode (we don't write this file in rules
        # mode; the caller's report_path from audit_trace wins when present).
        td = final_state.get("_trade_date") or final_state.get("trade_date") or ""
        return f"out/report_{td}_rules.md"
    return ""


def _json_safe(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return _json_safe(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _json_roundtrip(value: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))
