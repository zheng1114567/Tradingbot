"""
Analysis Agent — 量化因子分析师

因子数据由 DataService 的 FactorCalculator 确定性计算 (pandas/numpy, 无 LLM)。
Analysis Agent 读取预计算因子, 做解释、排序、识别风险。

LLM 职责: 解释因子、识别异常、给出择时建议
非 LLM 职责: factor 计算 (DataService)、排序 (工具函数)
"""

from __future__ import annotations

import logging
from typing import Any

from ..llm.client import LLMClient
from ..tool_nodes.analysis_tools import AnalysisTools
from ..tool_nodes.registry import get_agent_tools
from .contract import (
    basic_self_check,
    build_agent_update,
    build_react_agent,
    run_react_agent,
)
from .schemas import AnalysisReport, StockRanking
from .specs import get_agent_skill

logger = logging.getLogger(__name__)


def _normalize_score(value: Any, default: float = 5.0) -> float:
    """Normalize noisy vendor factor scores to the StockRanking 0-10 contract."""
    if value is None:
        return default
    try:
        score = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(10.0, score))


def create_analysis_agent(llm: LLMClient, tools: AnalysisTools | None = None):
    """创建 Analysis Agent 节点函数"""
    skill = get_agent_skill("analysis")
    react_agent = build_react_agent(
        llm=llm,
        tools=get_agent_tools("analysis"),
        system_prompt=skill.react_prompt,
        response_format=AnalysisReport,
    )

    def analysis_node(state: dict[str, Any]) -> dict[str, Any]:
        ticker = state.get("company_of_interest", "")
        tier2 = state.get("tier2_data", {})
        factors_raw = tier2.get("factors", [])

        # 用工具获取更多因子数据
        analysis_tools = tools or AnalysisTools()
        factors = analysis_tools.get_factor_data(code=ticker, top_n=20)
        if not factors:
            factors = factors_raw
        tool_calls = [
            {
                "tool": "get_factor_data",
                "args": {"code": ticker, "top_n": 20},
                "records": len(factors or []),
            }
        ]

        # 确定性排序 (不用 LLM)
        sorted_factors = sorted(
            factors,
            key=lambda x: x.get("composite_score", 0) or 0,
            reverse=True,
        )

        # 生成 StockRanking (确定性代码, 不用 LLM)
        rankings = []
        for i, f in enumerate(sorted_factors[:10]):
            warnings = []
            if f.get("factor_warning"):
                warnings.append(str(f.get("factor_warning", "")))
            liquidity_score = f.get("liquidity_score", 1)
            valuation_score = f.get("valuation_score", 5)
            if liquidity_score and liquidity_score < 3:
                warnings.append("流动性不足")
            if valuation_score and valuation_score > 8:
                warnings.append("估值偏高")

            rankings.append(
                StockRanking(
                    code=f.get("code", ""),
                    name=f.get("name", ""),
                    composite_score=_normalize_score(f.get("composite_score")),
                    main_driver=f"质量:{f.get('quality_score', 'N/A')} "
                    f"成长:{f.get('growth_score', 'N/A')}",
                    warnings=warnings,
                )
            )

        # LLM 分析因子模式
        factor_details = "\n".join(
            f"{r.name}({r.code}): {r.composite_score:.1f}分 {'⚠' + '|'.join(r.warnings) if r.warnings else ''}"
            for r in rankings[:5]
        )

        prompt = f"""你是 Analysis Agent, 量化因子分析师。

## 标的
{ticker}

## 因子排序 Top 5
{factor_details}

请分析:
1. 主要驱动因子是什么? (质量/成长/估值/动量/波动/流动中的哪些在驱动)
2. 是否有因子拥挤或失效的迹象?
3. 择时条件: 什么情况下应该买入/避免?
4. 综合板块评分如何?

输出结构化分析报告。"""

        report, react_trace = run_react_agent(react_agent, prompt)
        if react_trace:
            tool_calls.extend(react_trace)

        try:
            if report is None:
                report = llm.chat(
                    messages=[
                        ("system", skill.fallback_system_prompt),
                        ("human", prompt),
                    ],
                    response_format=AnalysisReport,
                )
            # 用确定性排序结果覆盖 LLM 的排序 (LLM 排序不可靠)
            if rankings:
                report.stock_rankings = rankings
        except Exception as e:
            logger.warning("LLM analysis failed, using deterministic: %s", e)
            report = AnalysisReport(
                sector_score=sum(r.composite_score for r in rankings) / len(rankings)
                if rankings
                else None,
                stock_rankings=rankings,
                factor_explanation="基于因子数据的确定性排序 (LLM不可用)",
                factor_warnings=[],
                reasoning="根据预计算因子的规则分析",
            )

        top_ranking = report.stock_rankings[0] if report.stock_rankings else None
        evidence = [
            f"factor_records={len(factors or [])}",
            f"rankings={len(report.stock_rankings)}",
            f"top_score={top_ranking.composite_score if top_ranking else 'N/A'}",
            f"factor_warnings={'; '.join(report.factor_warnings) if report.factor_warnings else 'None'}",
        ]
        warnings = list(report.factor_warnings or [])
        if top_ranking and top_ranking.warnings:
            warnings.extend(top_ranking.warnings)
        if not report.stock_rankings:
            warnings.append("无可排序因子样本")

        return build_agent_update(
            state,
            sender="Analysis Agent",
            report_key="analysis_report",
            report=report.to_markdown()
            if hasattr(report, "to_markdown")
            else str(report),
            report_obj_key="analysis_report_obj",
            report_obj=report,
            evidence=evidence,
            tool_calls=tool_calls,
            self_check=basic_self_check(
                evidence=evidence,
                passed_rules=["deterministic_ranking_preferred"],
                warnings=warnings,
                confidence=report.sector_score,
            ),
            # ADR-0011 §规则 18: 因子样本全缺 → data_status 驱动 NEUTRAL
            data_status=("insufficient" if not factors else "ok"),
            data_dimensions_degraded=(["factors"] if not factors else []),
        )

    return analysis_node
