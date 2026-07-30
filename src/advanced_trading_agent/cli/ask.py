"""Subcommand: ``ask`` — natural-language Q&A.

Public entry point: :func:`ask_llm`.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from ..agents.memory_agent import MemoryStore
from ..data_agent.trading_calendar import resolve_market_trade_date
from ._common import get_llm

logger = logging.getLogger(__name__)


def _infer_sector_from_question(question: str) -> str:
    """Best-effort non-LLM sector extraction for CLI robustness.

    Heuristic: split on a sector marker (``板块``/``行业``/``赛道``) and
    take the token immediately before it. Works for common phrasings like
    ``"半导体板块怎么样"`` but not for unusual word orders. The result is
    a fast-path pre-filter so we don't burn an LLM call on the obvious
    sector questions.
    """
    text = question.strip()
    for marker in ("板块", "行业", "赛道"):
        if marker in text:
            before = text.split(marker, 1)[0]
            token = before.split()[-1] if before.split() else before
            token = token.strip("，。！？? 为什么为啥是否看好不好能买吗买不买")
            if token:
                return token.removesuffix(marker)
    return ""


def ask_llm(
    question: str,
    trade_date: str | None = None,
    debug: bool = False,
    *,
    store_memory: bool = True,
) -> str:
    """自然语言问答：根据问题自动分析对应标的或板块并回答。

    1. LLM 解析问题 → 提取 ticker/板块/意图
    2. 扫描 + DataAgent 采集数据
    3. 把 tier1/tier2 + 问题发给 LLM → 生成分析回答
    """
    from ..data_agent.data_agent import DataAgent, DataAgentRequest
    from ..data_agent.scanner import MarketScanner
    from ..graph.sector_etf_workflow import SectorETFTradingSystem

    trade_date = resolve_market_trade_date(trade_date)

    # Step 1: 先做确定性意图识别，板块问答不需要先消耗 LLM。
    inferred_sector = _infer_sector_from_question(question)
    if inferred_sector:
        target_type = "sector"
        target = inferred_sector
        llm = None
    else:
        llm = get_llm()
        parse_prompt = (
            f"你是一个量化交易系统的意图识别器。根据用户的提问，判断目标对象。"
            f"只返回 JSON，格式: {{'type': 'ticker'|'sector'|'market'|'unknown', "
            f"'target': '股票代码或板块名称或null', 'reason': '简短判断理由'}}\n"
            f"如果提到具体公司名（如'茅台'），转换为 ticker（如 '600519.SH'）。"
            f"如果提到板块（如'新能源车'、'白酒'），type 为 sector，target 为板块名。\n"
            f"问题: {question}"
        )
        try:
            parse_result = json.loads(
                str(llm.chat(
                    [("system", "只返回JSON，不要解释"), ("human", parse_prompt)],
                    temperature=0,
                    max_tokens=500,
                ))
            )
            target_type = parse_result.get("type", "unknown")
            target = parse_result.get("target", "")
        except Exception as exc:
            logger.warning("LLM question parsing failed: %s", exc)
            target_type = "unknown"
            target = ""

    if debug:
        print(f"[Ask] Parsed: type={target_type}, target={target}")

    memory_store = MemoryStore()

    # Step 2: 采集数据
    tier1_data: dict[str, Any] = {}
    tier2_data: dict[str, Any] = {}
    collected_context: str = ""

    if target_type == "ticker" and target:
        # 单个标的分析
        try:
            scanner = MarketScanner(top_sectors=5, top_n=10, auto_refresh_cache=True)
            bundle = scanner.scan_and_collect(trade_date, top_n=10)
            run = DataAgent().run(
                DataAgentRequest(
                    ticker=target,
                    trade_date=trade_date,
                    include_market=True,
                    include_capital_flow=True,
                    include_news=True,
                    include_factors=True,
                    include_risk=True,
                    use_react_planner=False,
                    use_llm_news_filter=True,
                    fetch_news_full_text=False,
                ),
                scan_package=bundle.package_for_ticker(target),
            )
            ap = run.final_data.get("analysis", {}).get("agent_payload", {})
            tier1_data = ap.get("tier1_data", {})
            tier2_data = ap.get("tier2_data", {})
            collected_context = f"标的 {target} 的分析数据"
        except Exception as exc:
            logger.error("Ticker data collection failed for %s: %s", target, exc)
            collected_context = f"数据采集失败: {exc}"

    elif target_type == "sector" and target:
        _state, report = SectorETFTradingSystem(memory_store=memory_store).analyze(
            target,
            question=question,
            trade_date=trade_date,
            store_memory=store_memory,
        )
        return report

    else:
        # 市场全局或未知 → 扫描大盘
        try:
            scanner = MarketScanner(top_sectors=5, top_n=5, auto_refresh_cache=True)
            results = scanner.scan(trade_date)
            collected_context = json.dumps({
                "top_sectors": [
                    (s.get("sector_name"), s.get("change_pct"))
                    for s in scanner._last_scan_context.get("hot_sectors", [])[:8]
                ],
                "limit_up": scanner._last_scan_context.get("limit_up_summary", {}),
                "top_candidates": [
                    (r.ticker, r.name, r.sector, r.score) for r in results[:10]
                ],
            }, ensure_ascii=False)
        except Exception as exc:
            logger.error("Market scan failed: %s", exc)
            collected_context = f"市场扫描失败: {exc}"

    # Step 3: LLM 综合分析
    if llm is None:
        llm = get_llm()
    answer_prompt = (
        f"你是一个A股量化交易分析师。用户提问: {question}\n\n"
        f"以下是系统采集到的结构化数据，请根据这些数据给出分析回答:\n\n"
        f"{collected_context}\n\n"
    )

    if tier1_data:
        answer_prompt += f"## Tier 1 (市场摘要)\n{json.dumps(tier1_data, ensure_ascii=False, indent=2)}\n\n"
    if tier2_data:
        answer_prompt += "## Tier 2 (详细数据)\n"
        answer_prompt += f"- 日线记录: {len(tier2_data.get('price_data', []))} 条\n"
        answer_prompt += f"- 因子记录: {len(tier2_data.get('factors', []))} 条\n"
        answer_prompt += f"- 事件记录: {len(tier2_data.get('events', []))} 条\n"

    answer_prompt += (
        "\n请从以下角度回答:\n"
        "1. 市场背景（大盘情绪、板块状态）\n"
        "2. 标/板块的量化特征（因子、资金、技术面）\n"
        "3. 风险和注意事项\n"
        "4. 结论和建议\n"
        "用中文回答，500字以内，Markdown格式。"
    )

    try:
        answer = str(llm.chat(
            [("system", "你是一个严谨的A股量化分析师。基于数据回答，不臆测。"), ("human", answer_prompt)],
            temperature=0.3,
            max_tokens=2000,
        ))
    except Exception as exc:
        answer = f"⚠️ 分析生成失败: {exc}"

    if store_memory:
        memory_store.store_conversation(
            question=question,
            answer=answer,
            trade_date=trade_date,
            target_type=str(target_type),
            target=str(target),
            evidence={"context": collected_context[:4000]},
        )

    return f"# 智能问答\n\n**问题**: {question}\n\n---\n\n{answer}\n"
