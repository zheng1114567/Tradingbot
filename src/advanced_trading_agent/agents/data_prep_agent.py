"""DataPrep React Agent — 数据准备阶段的 LLM 指挥者.

真实 ReAct agent (方案 A, spec 2026-08-06): LLM 只调用 tool_nodes 白名单
里的确定性采集工具, 判断覆盖是否足够 → 决定是否触发采集 → 输出
DataPrepReport (准备就绪报告). 绝不直接调 vendor 层; 数据不足必须写
"数据不足", 不补造 (AGENTS.md 圆桌规则).

类名避开 data_agent/data_agent.py 的 DataAgent (6 阶段确定性流水线)。
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, Field

from ..llm.client import LLMClient
from ..tool_nodes.registry import get_agent_tools, get_allowed_tool_names
from .contract import build_react_agent, run_react_agent

logger = logging.getLogger(__name__)


class DataPrepReport(BaseModel):
    """数据准备就绪报告 (LLM 结构化输出)."""

    status: str = Field(
        ..., description="ready | degraded | insufficient (数据不足时强制 insufficient)"
    )
    coverage_score: int = Field(..., ge=0, le=100)
    domains_covered: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list, description="缺失/未覆盖的数据域")
    degraded: list[str] = Field(default_factory=list, description="降级使用的数据域")
    summary: str = Field(..., description="自然语言总结, 面向用户")


class DataPrepReactAgent:
    """数据准备 ReAct agent 包装."""

    def __init__(self, llm: LLMClient | None = None) -> None:
        if llm is None:
            from ..core._common import get_llm

            llm = get_llm()
        self._llm = llm
        self.tool_names = set(get_allowed_tool_names("data_prep"))
        self._agent = None

    def build(self) -> Any | None:
        """构造 LangGraph prebuilt ReAct agent (白名单工具)."""
        if self._agent is not None:
            return self._agent
        self._agent = build_react_agent(
            llm=self._llm,
            tools=get_agent_tools("data_prep"),
            system_prompt=_DATA_PREP_SYSTEM_PROMPT,
            response_format=DataPrepReport,
        )
        return self._agent

    def prepare(
        self,
        question: str,
        trade_date: str | None = None,
        domains: set[str] | None = None,
    ) -> tuple[DataPrepReport | None, list[dict[str, Any]]]:
        """跑一轮数据准备: LLM 指挥工具 → 返回 (报告, 工具调用轨迹).

        LLM 失败 → 抛 RuntimeError (ADR-0019: 直接报错, 不降级)。
        """
        agent = self.build()
        if agent is None:
            raise RuntimeError("DataPrep React agent 构建失败 (LLM 不可用)")
        domain_note = (
            f"本次重点检查的数据域: {', '.join(sorted(domains))}" if domains else ""
        )
        task = (
            f"交易日: {trade_date or '今天'}\n"
            f"用户问题: {question}\n"
            f"{domain_note}\n"
            "请检查数据覆盖 (check_cache_readiness / get_coverage_report), "
            "不足则触发采集 (trigger_data_collection), 再复查覆盖, "
            "最后输出 DataPrepReport。数据不足时 status 必须为 insufficient, "
            "gaps 列明缺失域, 不得编造数据。"
        )
        report, trace = run_react_agent(agent, task, response_format=DataPrepReport)
        if report is None:
            raise RuntimeError("DataPrep React agent 未产出结构化报告 (LLM 失败)")
        return report, trace


_DATA_PREP_SYSTEM_PROMPT = """\
你是 DataPrep Agent, 钱盾·圆桌的数据准备指挥者。

职责: 检查数据覆盖 → 不足则触发确定性采集 → 汇总成“准备就绪”报告。
硬边界:
1. 只用白名单工具 (check_cache_readiness / check_data_health /
   trigger_data_collection / get_coverage_report), 绝不直接调用数据供应商。
2. 覆盖检查以 check_cache_readiness / get_coverage_report 为准 (它们返回
   板块/新闻/北向等全部数据域的 items 状态); check_data_health 只查**日线
   数据质量** (null/重复/异常涨跌), 不要给它传 board_index/news/northbound
   等非日线域名 (会返回空)。
3. 数据不足必须输出 status=insufficient + gaps 列明缺失域, 禁止编造数字。
4. 采集后复查覆盖再定稿报告; 多次采集仍不足 → insufficient。
5. **最后一步必须调用 DataPrepReport 工具输出结构化报告** — 不要以纯文本
   结束对话 (结构化输出工具是唯一的定稿出口, 调用后返回 status/gaps/
   summary 字段)。
6. 不参与圆桌投票, 只服务数据准备段。
失败兆底:
- LLM 未产出报告 → 上层直接报错 (ADR-0019)
- 多次采集仍不足 → insufficient
- 工具异常 → 报告 degraded 并说明
报告给用户看, 用中文, summary 一句话说清“哪些就绪、哪些缺口、能否分析”。
"""
