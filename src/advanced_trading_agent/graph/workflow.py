"""
LangGraph 工作流 — 精简版

完整拓扑:

START
  → [硬风控1] ST/停牌/退市检查 (代码节点, 无 LLM)
    → HARD_VETO → END
    → PASS → [System Init] → [Memory Agent] → [Market Agent]
      → Market 冰点 → 跳过后续分析 → [Risk检2] → [System 裁定]
      → Market 正常 → [Event Agent] → [Analysis Agent] → [Backtest Agent]
        → [Industry Quality] (issue 0002 S1, Round 1 evidence only)
          → [硬风控2] 流动性/涨跌停检查
            → [矛盾检测] → [硬风控3] 冲击成本/仓位检查
              → HARD_VETO → END
              → PASS → [System Agent 裁定] → [Report Agent] → [Memory存储] → END

矛盾检测使用 ContradictionDetector (8 个确定性模式 + LLM 语义),
检测结果直接传递给 System Agent 作为裁定参考, 不再启动多轮辩论子图。
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from langgraph.graph import END, START, StateGraph

from ..agents import (
    create_analysis_agent,
    create_approval_agent,
    create_backtest_agent,
    create_event_agent,
    create_market_agent,
    create_memory_agent,
    create_report_agent,
)
from ..agents.contract import (
    basic_self_check,
    build_agent_update,
    build_node_audit_update,
)
from ..agents.schemas import BacktestReport, Confidence
from ..agents.system_agent import create_system_agent
from ..agents import etf_execution
from ..data_agent import industry_mapping
from ..data_agent.data_agent import DataAgent, DataAgentRequest
from ..llm.client import LLMClient
from ..tool_nodes.pre_roundtable_evidence import collect_pre_roundtable_evidence
from .conditional import (
    after_market,
    after_risk_check_1,
    after_risk_check_3,
)
from .risk_nodes import create_risk_check_1, create_risk_check_2, create_risk_check_3
from .state import AgentState

logger = logging.getLogger(__name__)


# ============================================================
# industry_quality_node (issue 0002 S1) — Round 1 evidence, 无 LLM, 代码节点
# ============================================================
#
# 设计依据:
# - ADR-0011 §决策 4: NEUTRAL 触发条件 (mapping 缺失 → stance=neutral + data_status=insufficient)
# - issue 0002 S1: industry_quality 不在 4 席圆桌 (ADR-0009 v2 改动 1),
#   只作为 Round 1 前序 evidence, 供 vote_aggregator / system_agent 读
# - Q1 拍板: 5 年 PE 分位降级为 1-2 年, statistical_significance=low
# - 不调用 LLM — 纯确定性, 跟 hard_risk 同款 (代码层不可覆写, AGENTS.md §3.1)
#
# 输入: state (含 tier2_data.industry_quality.csi_index_name)
# 输出: dict 含:
#   - industry_quality_stance: AgentStance
#   - industry_quality_data_status: str
#   - industry_quality_data_dimensions_degraded: list[str]
#   - industry_quality_neutral_triggered: bool
#   - agent_evidence: dict (audit trail, 与现有 Agent 同款)
def industry_quality_node(state: dict[str, Any]) -> dict[str, Any]:
    """industry_quality Agent 节点 (issue 0002 S1, 无 LLM).

    逻辑:
    1. 从 state.tier2_data.industry_quality.csi_index_name 读 CSI 名称
    2. 调 industry_mapping.lookup_csi_to_sw 查 SW 一级行业
    3. mapping 缺失 → 强制 NEUTRAL 路径 (stance=neutral + data_status=insufficient)
    4. mapping 命中 → 读 tier2 PE/PB 分位 (1-2 year 因 5 年降级)
       - 分位缺失 → 仍走 NEUTRAL 路径 (data 不足)
       - PE ≥ 90% → stance=downgrade
       - PE ≤ 10% → stance=upgrade
       - 其他 → stance=neutral (1-2y 样本量统计意义弱)
    """
    # Lazy import — 避免硬编码 schema 依赖顺序
    from ..roundtable.schemas import AgentStance

    tier2_data = state.get("tier2_data") or {}
    industry_q = tier2_data.get("industry_quality") or {}
    csi_name: str | None = industry_q.get("csi_index_name")
    ticker: str = state.get("company_of_interest", "unknown")
    trade_date: str = state.get("trade_date", "unknown")

    # ---------- 1. mapping check ----------
    sw_name, audit_msg = industry_mapping.resolve_sw_for_csi(csi_name or "")

    # ---------- 2. mapping 缺失 → 强制 NEUTRAL ----------
    if sw_name is None:
        degraded_dim = [f"申万 mapping 缺失: {csi_name} → 申万 ???"]
        stance = AgentStance(
            pressure="neutral",
            confidence=0.0,
            evidence_ids=[],
            reasoning=(
                f"[{ticker}/{trade_date}] {audit_msg} — "
                f"数据不足触发 NEUTRAL 决策路径 (ADR-0011 §决策 4)"
            ),
            changed_from_previous=False,
        )
        evidence = [
            f"csi_index_name={csi_name}",
            "lookup_csi_to_sw=None",
            "申万 mapping 缺失",
            "Q1 拍板: 5 年 PE 分位降级 1-2y, statistical_significance=low",
        ]
        return build_node_audit_update(
            sender="Industry Quality Agent",
            evidence=evidence,
            tool_calls=["industry_mapping.lookup_csi_to_sw"],
            self_check=basic_self_check(
                evidence=evidence,
                passed_rules=["mapping_check_done", "q1_5y_downgrade_applied"],
                warnings=[
                    "申万 mapping 缺失, 决策强制 NEUTRAL",
                    "5 年 PE 分位已降级 1-2y, 统计意义弱",
                ],
                confidence="low",
            ),
            industry_quality_report=(
                f"**行业质量**: 数据不足 (mapping 缺失)\n"
                f"**CSI 指数**: {csi_name or 'N/A'}\n"
                f"**申万映射**: 缺失 (S1 静态字典 10 SW ↔ 30 CSI 不覆盖此指数)\n"
                f"**决策**: stance=NEUTRAL → 触发 ADR-0011 NEUTRAL 路径\n"
                f"**逻辑**: {stance.reasoning}"
            ),
            industry_quality_stance=stance,
            industry_quality_data_status="insufficient",
            industry_quality_data_dimensions_degraded=degraded_dim,
            industry_quality_neutral_triggered=True,
        )

    # ---------- 3. mapping 命中 → 读 tier2 PE/PB 分位 ----------
    pe_percentile = industry_q.get("sw_industry_pe_percentile")
    pb_percentile = industry_q.get("sw_industry_pb_percentile")

    # PE/PB 分位都缺失 → 仍走 NEUTRAL (1-2y 数据也缺)
    if pe_percentile is None and pb_percentile is None:
        stance = AgentStance(
            pressure="neutral",
            confidence=0.0,
            evidence_ids=[],
            reasoning=(
                f"[{ticker}/{trade_date}] {audit_msg} — "
                f"但 tier2 PE/PB 分位 (1-2y) 缺失, 触发 NEUTRAL 决策路径"
            ),
            changed_from_previous=False,
        )
        evidence = [
            f"csi_index_name={csi_name}",
            f"sw_industry={sw_name}",
            "PE/PB percentile=缺失 (1-2y 数据未到位)",
        ]
        return build_node_audit_update(
            sender="Industry Quality Agent",
            evidence=evidence,
            tool_calls=[
                "industry_mapping.lookup_csi_to_sw",
                "tier2_data.industry_quality",
            ],
            self_check=basic_self_check(
                evidence=evidence,
                passed_rules=["mapping_check_done", "tier2_pe_percentile_checked"],
                warnings=["1-2y PE/PB 分位缺失"],
                confidence="low",
            ),
            industry_quality_report=(
                f"**行业质量**: 数据不足 (PE/PB 分位缺失)\n"
                f"**申万**: {sw_name}\n"
                f"**决策**: stance=NEUTRAL → 触发 ADR-0011 NEUTRAL 路径"
            ),
            industry_quality_stance=stance,
            industry_quality_data_status="insufficient",
            industry_quality_data_dimensions_degraded=[
                "申万 5 年 PE 分位 (akshare 1-2 年降级)"
            ],
            industry_quality_neutral_triggered=True,
        )

    # ---------- 4. mapping 命中 + PE/PB 分位有数据 → 评估景气度 ----------
    # Q1 拍板: 1-2y 样本量 statistical_significance=low, confidence 上限 0.5
    pe_pct = float(pe_percentile) if pe_percentile is not None else 50.0
    if pe_pct >= 90.0:
        pressure: str = "downgrade"
        confidence = min(0.5, 0.4)
        signal_label = "PE 极端高位 (≥90%, 1-2y)"
    elif pe_pct <= 10.0:
        pressure = "upgrade"
        confidence = min(0.5, 0.4)
        signal_label = "PE 极端低位 (≤10%, 1-2y)"
    else:
        # 中间区间: 1-2y 统计意义弱, 不输出明确方向
        pressure = "neutral"
        confidence = 0.0
        signal_label = f"PE 中位区 ({pe_pct:.0f}%, 1-2y 样本不足)"

    stance = AgentStance(
        pressure=pressure,  # type: ignore[arg-type]
        confidence=confidence,
        evidence_ids=[],
        reasoning=(
            f"[{ticker}/{trade_date}] {audit_msg} — "
            f"{signal_label}; 1-2y 分位 statistical_significance=low (Q1 拍板)"
        ),
        changed_from_previous=False,
    )
    evidence = [
        f"csi_index_name={csi_name}",
        f"sw_industry={sw_name}",
        f"pe_percentile={pe_pct}",
        f"pb_percentile={pb_percentile}",
        "1-2y window, confidence 上限 0.5",
    ]
    return build_node_audit_update(
        sender="Industry Quality Agent",
        evidence=evidence,
        tool_calls=["industry_mapping.lookup_csi_to_sw", "tier2_data.industry_quality"],
        self_check=basic_self_check(
            evidence=evidence,
            passed_rules=[
                "mapping_check_done",
                "tier2_pe_percentile_checked",
                "q1_5y_downgrade_applied",
            ],
            warnings=["1-2y 样本 statistical_significance=low"],
            confidence="low",
        ),
        industry_quality_report=(
            f"**行业质量**: {signal_label}\n"
            f"**CSI 指数**: {csi_name}\n"
            f"**申万**: {sw_name}\n"
            f"**PE 分位**: {pe_pct:.0f}% (1-2y)\n"
            f"**PB 分位**: {pb_percentile if pb_percentile is not None else 'N/A'}\n"
            f"**stance**: {pressure} (confidence={confidence:.2f})"
        ),
        industry_quality_stance=stance,
        industry_quality_data_status="ok",
        industry_quality_data_dimensions_degraded=[],
        industry_quality_neutral_triggered=(pressure == "neutral"),
    )


def etf_microstructure_node(state: dict[str, Any]) -> dict[str, Any]:
    """ETF microstructure evidence node (issue 0003 S2, deterministic)."""
    from ..roundtable.schemas import AgentStance

    tier2_data = state.get("tier2_data") or {}
    micro = tier2_data.get("etf_microstructure") or {}
    ticker: str = state.get("company_of_interest", "unknown")
    trade_date: str = state.get("trade_date", "unknown")

    if any(
        key in micro
        for key in ("avg_daily_turnover_cny", "fund_size_cny", "tracking_error")
    ):
        report = etf_execution.build_etf_execution_report(
            ticker,
            avg_daily_turnover_cny=micro.get("avg_daily_turnover_cny"),
            fund_size_cny=micro.get("fund_size_cny"),
            tracking_error=micro.get("tracking_error"),
        )
        tool_calls = ["tier2_data.etf_microstructure"]
    else:
        report = etf_execution.check_etf_execution(ticker)
        tool_calls = [
            "akshare.fund_etf_fund_info_em",
            "akshare.fund_etf_hist_em",
            "agents.etf_execution.check_etf_execution",
        ]

    if report.data_status == "insufficient":
        pressure = "neutral"
        confidence = 0.0
        neutral = True
    elif report.data_status == "degraded":
        pressure = "downgrade"
        confidence = 0.4
        neutral = False
    else:
        pressure = "neutral"
        confidence = 0.2
        neutral = False

    stance = AgentStance(
        pressure=pressure,  # type: ignore[arg-type]
        confidence=confidence,
        evidence_ids=[],
        reasoning=(
            f"[{ticker}/{trade_date}] ETF 执行性 data_status={report.data_status}; "
            f"avg_turnover={report.avg_daily_turnover_cny}; "
            f"fund_size={report.fund_size_cny}; tracking_error={report.tracking_error}; "
            f"{'; '.join(report.reasons)}"
        ),
        changed_from_previous=False,
    )
    evidence = [
        f"etf_code={ticker}",
        f"data_status={report.data_status}",
        f"avg_daily_turnover_cny={report.avg_daily_turnover_cny}",
        f"fund_size_cny={report.fund_size_cny}",
        f"tracking_error={report.tracking_error}",
        *report.data_dimensions_degraded,
    ]
    warnings = list(report.data_dimensions_degraded)
    return build_node_audit_update(
        sender="ETF Microstructure Agent",
        evidence=evidence,
        tool_calls=tool_calls,
        self_check=basic_self_check(
            evidence=evidence,
            passed_rules=["etf_execution_thresholds_checked"],
            warnings=warnings,
            confidence=report.data_status,
        ),
        etf_microstructure_report=report.to_dict(),
        etf_microstructure_stance=stance,
        etf_microstructure_data_status=report.data_status,
        etf_microstructure_data_dimensions_degraded=report.data_dimensions_degraded,
        etf_microstructure_neutral_triggered=neutral,
    )


def pre_roundtable_evidence_node(state: dict[str, Any]) -> dict[str, Any]:
    """Collect Round 1 evidence status before Round 2 voting."""
    report = collect_pre_roundtable_evidence(state)
    payload = report.to_dict()
    tier2_data = dict(state.get("tier2_data") or {})
    tier2_data["pre_roundtable_evidence"] = payload

    evidence = [
        f"data_status={report.data_status}",
        f"neutral_sources={','.join(report.neutral_sources) or 'none'}",
        f"degraded_dimensions={len(report.data_dimensions_degraded)}",
        *report.evidence_refs,
    ]
    warnings = list(report.data_dimensions_degraded)
    if report.data_status == "insufficient":
        warnings.append("pre_roundtable_evidence 触发 NEUTRAL 优先路径")

    return build_node_audit_update(
        sender="Pre Roundtable Evidence",
        evidence=evidence,
        tool_calls=["pre_roundtable_evidence"],
        self_check=basic_self_check(
            evidence=evidence,
            passed_rules=["pre_roundtable_evidence_collected"],
            warnings=warnings,
            confidence=report.data_status,
        ),
        tier2_data=tier2_data,
        pre_roundtable_evidence_report=payload,
    )


def _build_single_ticker_roundtable(*args: Any, **kwargs: Any) -> Any:
    """Factory hook for the AutoGen single-ticker roundtable.

    ``analyze(use_multi_agent=True)`` calls this to obtain a configured
    ``SingleTickerAutoGenRoundtable`` (or subclass) and integrate its
    stream into the workflow's final state. The implementation is
    import-lazy because the AutoGen stack is heavy and not every test
    pulls it in.

    Tests monkeypatch this to assert ``use_multi_agent=False`` skips the
    AutoGen path entirely (see ``test_use_multi_agent_false_uses_legacy_path``).
    """
    try:
        from ..roundtable.single_ticker_autogen import SingleTickerAutoGenRoundtable

        return SingleTickerAutoGenRoundtable(*args, **kwargs)
    except Exception as exc:  # pragma: no cover - optional dep
        logger.warning("SingleTickerAutoGenRoundtable unavailable: %s", exc)
        return None


def _create_skip_backtest_node():
    """Create an auditable placeholder when backtest is explicitly skipped."""

    def skip_backtest_node(state: dict[str, Any]) -> dict[str, Any]:
        report = BacktestReport(
            sample_size=0,
            win_rate=0,
            avg_excess_return=0,
            failure_pattern="用户参数 skip_backtest=True，跳过回测证据审查",
            confidence=Confidence.LOW,
            reasoning="本次运行明确跳过 Backtest Agent；最终裁定不得将回测作为支持项。",
        )
        evidence = [
            "skip_backtest=True",
            "sample_size=0",
            "confidence=low",
        ]
        return build_agent_update(
            state,
            sender="Backtest Agent",
            report_key="backtest_report",
            report=report.to_markdown(),
            report_obj_key="backtest_report_obj",
            report_obj=report,
            evidence=evidence,
            tool_calls=[],
            self_check=basic_self_check(
                evidence=evidence,
                passed_rules=["backtest_explicitly_skipped"],
                warnings=["回测已跳过，不能作为推荐依据"],
                confidence="low",
            ),
        )

    return skip_backtest_node


def _after_analysis(state: AgentState) -> str:
    if state.get("skip_backtest"):
        return "skip_backtest"
    return "backtest"


def create_workflow() -> StateGraph:
    """创建完整工作流图"""
    llm = LLMClient()

    # === 创建所有节点 ===

    # 硬风控节点 (代码, 无 LLM)
    risk1_node = create_risk_check_1()
    risk2_node = create_risk_check_2()
    risk3_node = create_risk_check_3()

    # Memory 节点 (直接注入 System Agent)
    memory_node = create_memory_agent(llm)

    # Agent 节点 (LLM + ToolNode)
    market_node = create_market_agent(llm)
    event_node = create_event_agent(llm)
    analysis_node = create_analysis_agent(llm)
    backtest_node = create_backtest_agent(llm)
    skip_backtest_node = _create_skip_backtest_node()

    # System Agent (三个内部节点: init + round2_judge + final)
    sa = create_system_agent(llm)
    sa_init = sa["init"]  # 数据质量 + Memory + 硬风控1检查
    sa_round2_judge = sa["round2_judge"]  # 判断是否进 Round 2
    sa_final = sa["final"]  # 最终裁定

    # Report Agent (无 LLM)
    approval_node = create_approval_agent()
    report_node = create_report_agent()

    # === 构建图 ===
    workflow = StateGraph(AgentState)

    # 添加节点
    workflow.add_node("Risk Check 1", risk1_node)
    workflow.add_node("System Init", sa_init)
    workflow.add_node("Memory Agent", memory_node)
    workflow.add_node("Market Agent", market_node)
    workflow.add_node("Event Agent", event_node)
    workflow.add_node("Analysis Agent", analysis_node)
    workflow.add_node("Backtest Agent", backtest_node)
    workflow.add_node("Skip Backtest", skip_backtest_node)
    workflow.add_node("Risk Check 2", risk2_node)
    workflow.add_node("Round 2 Judge", sa_round2_judge)
    workflow.add_node("Risk Check 3", risk3_node)
    workflow.add_node("System Final Decision", sa_final)
    workflow.add_node("Approval Agent", approval_node)
    workflow.add_node("Report Agent", report_node)

    # === 连边 ===

    # START → 硬风控1
    workflow.add_edge(START, "Risk Check 1")

    # 硬风控1: HARD_VETO → END, PASS → System Init
    workflow.add_conditional_edges(
        "Risk Check 1",
        after_risk_check_1,
        {"round1": "System Init", "end": END},
    )

    # System Init → Memory → Market
    workflow.add_edge("System Init", "Memory Agent")
    workflow.add_edge("Memory Agent", "Market Agent")

    # Market Agent: 冰点 → 跳过后续深度分析
    workflow.add_conditional_edges(
        "Market Agent",
        after_market,
        {"continue_round1": "Event Agent", "skip_round1": "Risk Check 2"},
    )

    # Round 1 顺序
    workflow.add_edge("Event Agent", "Analysis Agent")
    workflow.add_conditional_edges(
        "Analysis Agent",
        _after_analysis,
        {"backtest": "Backtest Agent", "skip_backtest": "Skip Backtest"},
    )

    # Round 1 完成 → Industry Quality → ETF Microstructure
    # → Pre Roundtable Evidence → 硬风控2
    # 注意: industry_quality_node 是纯代码节点 (无 LLM), mapping 缺失时
    # 直接触发 NEUTRAL 决策路径 (ADR-0011 §决策 4), 不进 4 席圆桌
    workflow.add_node("Industry Quality", industry_quality_node)
    workflow.add_node("ETF Microstructure", etf_microstructure_node)
    workflow.add_node("Pre Roundtable Evidence", pre_roundtable_evidence_node)
    workflow.add_edge("Backtest Agent", "Industry Quality")
    workflow.add_edge("Skip Backtest", "Industry Quality")
    workflow.add_edge("Industry Quality", "ETF Microstructure")
    workflow.add_edge("ETF Microstructure", "Pre Roundtable Evidence")
    workflow.add_edge("Pre Roundtable Evidence", "Risk Check 2")

    # Round 2 Judge → Risk Check 3 (矛盾检测结果直接传给 System Agent)
    workflow.add_edge("Risk Check 2", "Round 2 Judge")
    workflow.add_edge("Round 2 Judge", "Risk Check 3")

    # 硬风控3: HARD_VETO → 直接生成报告, PASS → 进入裁定
    workflow.add_conditional_edges(
        "Risk Check 3",
        after_risk_check_3,
        {"finalize": "System Final Decision", "end": "Report Agent"},
    )

    # 裁定 → 人工审批记录 → 报告 → END
    workflow.add_edge("System Final Decision", "Approval Agent")
    workflow.add_edge("Approval Agent", "Report Agent")
    workflow.add_edge("Report Agent", END)

    return workflow.compile()


class TradingSystem:
    """交易系统主入口"""

    def __init__(self, debug: bool = False, mode: str = "live"):
        self.debug = debug
        self.mode = mode  # "live" or "backtest"
        self.workflow = create_workflow()

    @staticmethod
    def _load_data(ticker: str, trade_date: str) -> tuple[dict, dict]:
        """自动加载 Tier 1 / Tier 2 数据, 返回 (tier1_data, tier2_data)

        统一通过 DataAgent 采集、清洗、分析并生成后续 Agent 消费结构。
        """
        result = DataAgent().run(
            DataAgentRequest(
                ticker=ticker,
                trade_date=trade_date,
                start_date=trade_date,
                end_date=trade_date,
                include_market=True,
                include_capital_flow=True,
                include_news=True,
                include_factors=True,
                include_risk=True,
                use_react_planner=True,
            )
        )
        payload = result.final_data.get("analysis", {}).get("agent_payload", {})
        tier1 = payload.get("tier1_data", {})
        tier2 = payload.get("tier2_data", {})
        tier1["_data_manifest"] = result.final_data.get("manifest")
        tier1["_data_manifest_path"] = result.manifest_path
        tier1["_data_agent_run"] = result.to_dict()
        tier1["_collection_summary"] = result.collection_summary
        tier1["_audit_trail"] = result.audit_trail
        tier1["_errors"] = result.final_data.get("errors", [])
        return tier1, tier2

    def analyze(
        self,
        ticker: str,
        trade_date: str | None = None,
        tier1_data: dict[str, Any] | None = None,
        tier2_data: dict[str, Any] | None = None,
        skip_backtest: bool = False,
        use_multi_agent: bool = True,
        **kwargs: Any,
    ) -> tuple[dict[str, Any], str]:
        """运行分析工作流

        Args:
            ticker: 股票代码
            trade_date: 交易日 (默认今天)
            tier1_data: Tier 1 数据 (可选)
            tier2_data: Tier 2 数据 (可选)
            skip_backtest: 跳过 Backtest Agent
            use_multi_agent: 是否启用 AutoGen 圆桌/多智能体路径。Web 端
                流式接口必须以 True 调本方法 (== analyze_multi_agent);
                命令行 pipeline 仍可传 False 走纯工作流路径。
            **kwargs: 透传给底层工作流 (e.g. ``conversation_id`` 用于 web
                端历史记录关联)。本方法不读这些字段, 仅作为契约位置。

        Returns:
            (final_state, final_report_markdown)
        """
        trade_date = trade_date or str(date.today())

        # 自动加载数据: 优先使用传入数据, 缺失时从供应商加载
        if not tier1_data and not tier2_data:
            tier1_data, tier2_data = self._load_data(ticker, trade_date)
        tier1_data = tier1_data or {}
        tier2_data = tier2_data or {}
        pit_manifest = tier1_data.pop("_data_manifest", None)
        manifest_path = tier1_data.pop("_data_manifest_path", None)
        manifest_save_error = tier1_data.pop("_data_manifest_save_error", None)
        if isinstance(pit_manifest, dict):
            if manifest_path:
                pit_manifest["path"] = manifest_path
            if manifest_save_error:
                pit_manifest["save_error"] = manifest_save_error

        init_state = {
            "messages": [("human", f"分析 {ticker} {trade_date}")],
            "company_of_interest": ticker,
            "trade_date": trade_date,
            "sender": "system",
            "run_mode": self.mode,
            "skip_backtest": skip_backtest,
            "use_multi_agent": bool(use_multi_agent),
            "tier1_data": tier1_data or {},
            "tier2_data": tier2_data or {},
            "tier2_decision": {},
            "data_quality_report": None,
            "pit_manifest": pit_manifest,
            "memory_context": "",
            "memory_recall": {},
            "risk_check_1": {},
            "risk_check_2": {},
            "risk_check_3": {},
            "market_report": "",
            "event_report": "",
            "analysis_report": "",
            "backtest_report": "",
            "market_report_obj": None,
            "event_report_obj": None,
            "analysis_report_obj": None,
            "backtest_report_obj": None,
            "agent_evidence": {},
            "agent_tool_calls": {},
            "agent_self_checks": {},
            "round2_state": {
                "active": False,
                "round_count": 0,
                "current_speaker": "",
                "completed": False,
                "summary": "",
                "provider": "none",
                "fallback_reason": "",
                "final_pressure": "neutral",
                "unresolved_conflicts": [],
                "contradiction_records": [],
            },
            "round2_summary": "",
            "system_decision_obj": None,
            "system_rubric": {},
            "system_state": "",
            "approval_input": {},
            "approval_record": {},
            "execution_allowed": False,
            "final_report": "",
            "final_report_obj": None,
            "audit_trace": {},
            "audit_trace_path": "",
        }

        if self.debug:
            final_state: dict[str, Any] = {}
            for chunk in self.workflow.stream(init_state):
                node_name = list(chunk.keys())[0]
                logger.info("Completed node: %s", node_name)
                if chunk:
                    for _k, v in chunk.items():
                        if isinstance(v, dict):
                            final_state.update(v)
        else:
            final_state = self.workflow.invoke(init_state)

        # AutoGen multi-agent roundtable integration. The factory is called
        # only when use_multi_agent=True; tests that pass use_multi_agent=False
        # can patch _build_single_ticker_roundtable to assert it is never
        # invoked. The roundtable may run synchronously (when no
        # async_runner is provided) and emit SSE-shaped events.
        if use_multi_agent and final_state is not None:
            try:
                roundtable = _build_single_ticker_roundtable(
                    ticker=ticker,
                    trade_date=trade_date,
                    tier1_data=init_state.get("tier1_data") or {},
                    tier2_data=init_state.get("tier2_data") or {},
                )
                if roundtable is not None and hasattr(roundtable, "run"):
                    roundtable_result = roundtable.run(init_state)
                    if isinstance(roundtable_result, dict):
                        # Merge roundtable enrichment into the workflow's
                        # final state without clobbering the LLM workflow's
                        # own keys.
                        for key, value in roundtable_result.items():
                            if key not in final_state or not final_state.get(key):
                                final_state[key] = value
            except Exception as exc:
                logger.warning("AutoGen roundtable integration failed: %s", exc)

        report = final_state.get("final_report", "") if final_state else ""
        return final_state or init_state, report
