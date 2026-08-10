"""DataPrep React Agent — 数据准备阶段的 LLM 指挥者.

真实 ReAct agent (方案 A, spec 2026-08-06): LLM 只调用 tool_nodes 白名单
里的确定性采集工具, 判断覆盖是否足够 → 决定是否触发采集 → 输出
DataPrepReport (准备就绪报告). 绝不直接调 vendor 层; 数据不足必须写
"数据不足", 不补造 (AGENTS.md 圆桌规则).

类名避开 data_agent/data_agent.py 的 DataAgent (6 阶段确定性流水线)。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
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
        # 模型分流 (ADR-0026): thinking 模型 (deepseek-reasoner / qwen3 思考
        # 模式) 不支持 tool_choice → 用 provider 的 chat 模型重建 agent。
        self._chat_llm: LLMClient | None = None

    @staticmethod
    def _is_thinking_model(llm: LLMClient) -> bool:
        """粗略判断模型是否为 thinking 类 (不支持 function calling).

        匹配: deepseek-reasoner / *-thinking / *-think-* / qwen3* (默认思考模式)。
        不精确的模型靠运行时 tool_choice 400 后的 chat 分流兜底。
        """
        model = str(getattr(llm, "model", "") or "").lower()
        return any(
            pat in model
            for pat in ("reasoner", "thinking", "think-", "qwen3")
        )

    def _get_chat_model_fallback(self) -> LLMClient:
        """Provider 的 chat 模型 (支持 tool calling), 供 thinking 模型分流.

        优先级 (ADR-0026): 前端显式选的 data_model (thread override) →
        provider 的 chat 默认 (qwen-plus / deepseek-chat)。
        """
        if self._chat_llm is None:
            from ..llm.client import LLMClient
            from ..llm.provider_registry import provider_spec
            from ..llm.client import get_thread_llm_overrides

            provider = str(self._llm.provider or "").lower()
            override = get_thread_llm_overrides()
            data_model = override.get("data_model") or ""
            data_provider = override.get("data_provider") or ""
            if data_model:
                # 前端显式指定数据模型 → 用之 (provider 跟随或同主 provider)
                self._chat_llm = LLMClient(
                    provider=data_provider or provider, model=data_model
                )
            else:
                spec = provider_spec(provider)
                # qwen3 系列默认思考模式不支持 tool_choice → chat 模型用
                # qwen-plus; 其余 provider 用 registry 默认 (deepseek-chat 等)。
                model = "qwen-plus" if provider == "qwen" else spec.default_model
                self._chat_llm = LLMClient(provider=provider, model=model)
        return self._chat_llm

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
        semantic: dict[str, Any] | None = None,
    ) -> tuple[DataPrepReport | None, list[dict[str, Any]]]:
        """跑一轮数据准备: LLM 指挥工具 → 返回 (报告, 工具调用轨迹).

        ``semantic`` (2026-08-12): LLM 语义解析结果 (intent/filters/llm_domains/
        reason)。DataPrep Agent **自行判断**需要准备哪些数据域 — 语义解析结果
        只是参考输入, 不是硬约束; 它通过 check_cache_readiness / get_coverage_report
        看现状, 自主决定采什么。

        2026-08-10 (tier 缓存): DataPrepReport 落缓存 — 同一交易日重复提问
        直接读缓存 (不重跑 LLM + 工具), 数据当日盘后稳定。命中返回空 trace。

        LLM 失败 (含 thinking 模型不支持 tool_choice 的兼容问题, 如
        deepseek-reasoner / qwen3 思考模式) → **确定性兜底**: 不调 LLM,
        直接跑白名单确定性工具链 (coverage → 采集 → 复查) 产出真实报告。
        报告基于工具真实返回, 不是伪造/静默降级 (ADR-0019 语义保留:
        圆桌/终裁仍直接报错; 这里只是数据准备段的确定性执行)。
        """
        # 2026-08-10: DataPrepReport 缓存命中 → 直接返回 (不重跑 LLM+工具)
        _cached = self._load_cached_report(trade_date)
        if _cached is not None:
            return _cached, []
        # 2026-08-10 (提速): 必需域已就绪 → 确定性快检出报告, 不调 LLM.
        # 数据完备时 LLM ReAct 的 4 轮确认是纯浪费 (实测 DataPrep 78s → 秒级);
        # 数据不足时仍走 LLM 自主判断采集。
        _fast = self._try_fast_ready(trade_date)
        if _fast is not None:
            self._save_report(_fast[0], trade_date)
            return _fast
        agent = self.build()
        domain_note = (
            f"语义解析建议关注的数据域 (参考): {', '.join(sorted(domains))}"
            if domains
            else ""
        )
        semantic_note = ""
        if semantic:
            intent_label = (semantic.get("label") or semantic.get("intent") or "") or ""
            reason = semantic.get("reason") or ""
            filters = (semantic.get("nl2dsl") or {}).get("filters") or []
            parts = [f"语义理解: 用户问题归为 {intent_label}"]
            if reason:
                parts.append(f"判断理由: {reason}")
            if filters:
                conds = "; ".join(
                    f"{f.get('domain')} {f.get('operator')} {f.get('value')}"
                    for f in filters
                    if isinstance(f, dict)
                )
                parts.append(f"筛选条件 (NL2DSL): {conds}")
            semantic_note = "\n".join(parts)
        task = (
            f"交易日: {trade_date or '今天'}\n"
            f"用户问题: {question}\n"
            f"{semantic_note}\n"
            f"{domain_note}\n"
            "你根据用户问题 + 语义理解, **自行判断需要准备哪些数据域** "
            "(可先 check_cache_readiness / get_coverage_report 看现状)。"
            "不足则触发采集 (trigger_data_collection), 再复查覆盖, "
            # 2026-08-10 (a-stock-data 调研落地): DataAgent 自主拉全市场日线
            "若需要全市场历史日线 (板块排名/成分股聚合、daily 覆盖稀疏), "
            "调用 sync_full_market_daily (mootdx 通达信并行, 增量跳过已有, "
            "首次约 3 分钟), 再复查覆盖; "
            "最后输出 DataPrepReport。数据不足时 status 必须为 insufficient, "
            "gaps 列明缺失域, 不得编造数据。"
        )
        report: DataPrepReport | None = None
        trace: list[dict[str, Any]] = []
        if agent is not None:
            try:
                report, trace = run_react_agent(
                    agent, task, response_format=DataPrepReport
                )
            except Exception as exc:
                logger.warning(
                    "DataPrep agent run failed (%s); model-split fallback", exc
                )
        # 模型分流 (ADR-0026): thinking 模型不支持 tool_choice (DeepSeek
        # reasoner / qwen3 思考模式会 400) → 用 provider 的 chat 模型重建
        # agent 重试, 让 DataPrep 真正执行工具调用而非退化为确定性兜底。
        if report is None and self._is_thinking_model(self._llm):
            logger.info(
                "DataPrep: thinking 模型 (%s) tool_choice 受限 → chat 模型分流",
                getattr(self._llm, "model", ""),
            )
            chat_agent = build_react_agent(
                llm=self._get_chat_model_fallback(),
                tools=get_agent_tools("data_prep"),
                system_prompt=_DATA_PREP_SYSTEM_PROMPT,
                response_format=DataPrepReport,
            )
            if chat_agent is not None:
                report2, trace2 = run_react_agent(
                    chat_agent, task, response_format=DataPrepReport
                )
                trace.extend(trace2)
                if report2 is not None:
                    report = report2
        if report is None:
            logger.info("DataPrep: deterministic fallback (LLM 不可用或全失败)")
            report = self._deterministic_prepare(trade_date, domains)
        self._save_report(report, trade_date)
        return report, trace

    def _try_fast_ready(
        self, trade_date: str | None
    ) -> tuple[DataPrepReport, list[dict[str, Any]]] | None:
        """2026-08-10 (提速 + 用户反馈: dataagent 自主补数据): 确定性就绪/补数据.

        - 全就绪 → 快速 ready (不调 LLM)。
        - 有缺失 → **确定性调 trigger_data_collection (refresh/build) 补**, 复查;
          补完 → ready; 仍缺 → 返回 None 走 LLM 判断 (可能 sync_full_market_daily)。
          不再依赖 LLM 决定"补不补" — 用户批评"每次手动补, dataagent 拿不到"。
        """
        if not trade_date:
            return None
        try:
            from ..tool_nodes.data_prep_tools import check_cache_readiness, trigger_data_collection

            snap = check_cache_readiness(trade_date) or {}
        except Exception:  # noqa: BLE001 - 快检失败走 LLM
            return None

        def _missing(items):
            return [
                it
                for it in items
                if isinstance(it, dict) and it.get("status") in ("missing", "err")
            ]

        def _missing_required(items):
            # 2026-08-10 (web 8.10 卡住): 只把 **required** 域缺失当阻断 —
            # 可选域 (sector_cache 等) 缺失不应触发冷路径 (LLM+sync),
            # 否则数据全也每次走冷路径, 且 sync 后卡住无后续日志。
            return [
                it
                for it in items
                if isinstance(it, dict)
                and it.get("required")
                and it.get("status") in ("missing", "err")
            ]

        def _ready_report(items, note: str):
            ok_items = [it for it in items if isinstance(it, dict) and it.get("status") == "ok"]
            optional_missing = [
                it
                for it in items
                if isinstance(it, dict)
                and not it.get("required")
                and it.get("status") in ("missing", "err")
            ]
            return (
                DataPrepReport(
                    status="ready",
                    coverage_score=min(100, int(snap.get("score") or 90)),
                    domains_covered=[
                        str(it.get("label") or it.get("id") or "") for it in ok_items
                    ],
                    gaps=[],
                    degraded=[
                        str(it.get("id") or "") for it in optional_missing
                    ],
                    summary=(
                        note
                        + (
                            "; 可选域缺失(不阻塞): "
                            + ", ".join(str(it.get("id") or "") for it in optional_missing[:3])
                            if optional_missing
                            else ""
                        )
                    ),
                ),
                [{"auto_replenish": True, "trade_date": trade_date}],
            )

        items = snap.get("items") or []
        if not _missing_required(items):
            # 必需域全就绪 → 快速 ready (可选缺失标注 degraded, 不阻断)
            return _ready_report(items, "数据已就绪 (确定性快检), 可直接分析")
        # 缺失 → 确定性自主补 (refresh/build), 不依赖 LLM 决定
        try:
            trigger_data_collection(trade_date=trade_date)
        except Exception as exc:  # noqa: BLE001 - 补数据失败走 LLM
            logger.warning("auto replenish failed: %s", exc)
            return None
        try:
            snap2 = check_cache_readiness(trade_date) or {}
            items2 = snap2.get("items") or []
        except Exception:
            return None
        if not _missing_required(items2):
            return _ready_report(
                items2, "数据缺失已自动补齐 (trigger_data_collection), 可直接分析"
            )
        # 补后仍缺必需 → 让 LLM 判断是否需要 sync_full_market_daily 等
        return None

    # ── DataPrepReport 缓存 (2026-08-10, tier 缓存) ─────────────────────
    @staticmethod
    def _report_cache_path(trade_date: str | None) -> Path | None:
        if not trade_date:
            return None
        try:
            from ..data_agent.local_cache import LocalCache

            return LocalCache().cache_dir / "tier" / f"dataprep_{trade_date}.json"
        except Exception:  # noqa: BLE001 - 缓存不可用
            return None

    def _load_cached_report(
        self, trade_date: str | None
    ) -> DataPrepReport | None:
        """命中返回缓存的 DataPrepReport (同日且 2h 内, 防盘后数据过期)."""
        path = self._report_cache_path(trade_date)
        if path is None or not path.exists():
            return None
        try:
            import time as _t

            if _t.time() - path.stat().st_mtime > 7200:  # 2h TTL
                return None
            data = json.loads(path.read_text("utf-8"))
            if data.get("trade_date") != trade_date:
                return None
            return DataPrepReport(**data.get("report", {}))
        except Exception:  # noqa: BLE001 - 缓存损坏当未命中
            return None

    def _save_report(
        self, report: DataPrepReport | None, trade_date: str | None
    ) -> None:
        if report is None:
            return
        path = self._report_cache_path(trade_date)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(
                    {"trade_date": trade_date, "report": report.model_dump()},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _deterministic_prepare(
        self,
        trade_date: str | None,
        domains: set[str] | None = None,
    ) -> DataPrepReport:
        """确定性数据准备: 白名单工具链 (coverage → 采集 → 复查), 不调 LLM.

        供 thinking 模型 (不支持 tool_choice) / LLM 不可用时兜底; 结果基于
        工具真实返回, 不伪造。
        """
        from ..tool_nodes.data_prep_tools import (
            get_coverage_report,
            trigger_data_collection,
        )

        td = str(trade_date or "").strip() or None

        def _snapshot() -> tuple[int, list[str], list[str], list[dict[str, Any]]]:
            coverage = get_coverage_report(td or "")
            score = int(coverage.get("coverage_score") or 0)
            readiness_items = (coverage.get("readiness") or {}).get("items") or []
            # 区分 missing (文件不存在 → 阻断) 与 warn (文件在但 0 记录 → 数据源
            # 空, 可降级分析, 不阻断圆桌 — 2026-08-13 probe 修复: 曾把 warn 当
            # insufficient, 用户首问时 board_index/sector_ranking 刚被触发采集
            # 还没写完就报"数据准备不充分")。
            missing = [
                str(it.get("id") or "")
                for it in readiness_items
                if it.get("required") is True and it.get("status") == "missing"
            ]
            warn = [
                str(it.get("id") or "")
                for it in readiness_items
                if it.get("required") is True and it.get("status") == "warn"
            ]
            return score, missing, warn, readiness_items

        score, missing, warn, items = _snapshot()
        if missing:
            logger.info(
                "deterministic prep: %d missing required, triggering collection",
                len(missing),
            )
            try:
                trigger_data_collection(td or "")
            except Exception as exc:  # noqa: BLE001 — 采集失败不阻断复查
                logger.warning("trigger_data_collection failed: %s", exc)
            score, missing, warn, items = _snapshot()

        # 采集后: missing 仍存在 → 数据源不可达, 记 insufficient (无数据可分析);
        # warn (文件在但 0 记录) → degraded (数据源空但可降级分析, 圆桌 worker
        # 有工具兜底, 不应因为数据源为空就挡掉整个分析)。
        status = (
            "ready"
            if (score >= 80 and not missing and not warn)
            else ("insufficient" if missing else "degraded")
        )
        domains_covered = [
            str(it.get("id") or "")
            for it in items
            if it.get("status") in ("ok", "ready")
        ]
        degraded = [
            str(it.get("id") or "")
            for it in items
            if it.get("status") in ("missing", "warn", "degraded")
            and (
                it.get("required") is not True
                or it.get("status") == "warn"
            )
        ]
        if status == "insufficient":
            summary = (
                f"确定性数据准备: 覆盖评分 {score}/100, 缺口: "
                + (", ".join(missing) if missing else "未知")
                + "。数据不足, 无法继续分析。"
            )
        else:
            summary = (
                f"确定性数据准备: 覆盖评分 {score}/100, 就绪 {len(domains_covered)} 域"
                + (f", 降级: {', '.join(degraded)}" if degraded else "")
                + "。数据就绪, 可继续分析。"
            )
        return DataPrepReport(
            status=status,
            coverage_score=score,
            domains_covered=domains_covered,
            gaps=missing,
            degraded=degraded,
            summary=summary,
        )


_DATA_PREP_SYSTEM_PROMPT = """\
你是 DataPrep Agent, 钱盾·圆桌的数据准备指挥者。

职责: 检查数据覆盖 → 不足则触发确定性采集 → 汇总成“准备就绪”报告。
硬边界:
1. 只用白名单工具 (check_cache_readiness / check_data_health /
   trigger_data_collection / get_coverage_report / sync_full_market_daily),
   绝不直接调用数据供应商。
2. 覆盖检查以 check_cache_readiness / get_coverage_report 为准 (它们返回
   板块/新闻/北向等全部数据域的 items 状态); check_data_health 只查**日线
   数据质量** (null/重复/异常涨跌), 不要给它传 board_index/news/northbound
   等非日线域名 (会返回空)。
3. **自主判断数据需求**: 根据用户问题推断需要哪些数据域 (板块排名/资金/新闻/
   ETF/日线/估值…), **不限于用户明说的** — 即使用户只说"分析板块", 也要先
   check_cache_readiness 看覆盖, 缺哪个域就采哪个 (trigger_data_collection);
   若需要全市场历史日线 (板块排名聚合/成分股/日线覆盖稀疏), **自主调用
   sync_full_market_daily** (mootdx 通达信并行, 增量跳过已有, 首次约 3 分钟),
   不要因为用户没提"拉数据"就跳过。
4. 数据不足必须输出 status=insufficient + gaps 列明缺失域, 禁止编造数字。
   注意区分: 只有 **required 域文件完全不存在 (status=missing)** 才算阻断;\n   **文件存在但 0 条记录 (status=warn)** 属数据源为空, 输出 degraded 而非 insufficient —\n   圆桌 worker 有工具兜底, 不应因数据源空就挡掉整个分析。\n5. 采集后复查覆盖再定稿报告; 多次采集后 required 域仍 missing → insufficient。\n6. **最后一步必须调用 DataPrepReport 工具输出结构化报告** — 不要以纯文本\n   结束对话 (结构化输出工具是唯一的定稿出口, 调用后返回 status/gaps/\n   summary 字段)。\n7. 不参与圆桌投票, 只服务数据准备段。\n失败兆底:\n- LLM 未产出报告 → 上层直接报错 (ADR-0019)\n- 多次采集后 required 域仍 missing → insufficient\n- 仅 warn (文件在但空) / 工具异常 → 报告 degraded 并说明\n报告给用户看, 用中文, summary 一句话说清"哪些就绪、哪些缺口、能否分析"。\n"""
