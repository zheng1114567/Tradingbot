"""LangGraph 圆桌引擎 (ADR-0023/0025), 替代 AutoGen 圆桌。

Architecture (post-migration)
---------------------------
三个分析路径 (单 ETF / 板块 / 热点) 复用本基类。子类覆盖:

* :meth:`_worker_prompt`       - 每个 worker 的 (system, user) prompt
* :meth:`_moderator_questions_prompt` - Moderator 提问 prompt
* :meth:`_moderator_finalize_prompt`  - Moderator 终裁 prompt
* :meth:`_parse_output`        - 子类特定结果 coercion

Shared behaviour:

* LangGraph supervisor 拓扑: 主 Agent 路由 → round1 4 worker 并行 →
  Moderator 提问 → round2 回应 → Moderator 终裁 (ADR-0023/0025)
* :meth:`_stream_llm_for_agent` - 调 LLMClient.chat_stream, 转发
  speaking / token / thought / speak 事件
* :meth:`_number_rounds`     - 按 agent 消息分轮
* :meth:`_parse_agent_json_block` - 读尾部 stance JSON 块
* :meth:`_extract_stance_with_llm` - 廉价 LLM 二次提取 (double-check)
* 失败 (worker / timeout / Moderator JSON 缺失) **raise**
  :class:`RoundtableRunError` (ADR-0019): 直接报错, 不返回 fallback result.
"""

from __future__ import annotations

import asyncio
import json
import logging
import operator
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Any, TypedDict

from ..data_agent.etf_watchlist import RoundtableAgentOutput, RoundtableDialogueTurn
from ..llm.client import (
    LLMClient,
)
from .skills import RoundtableSkill

logger = logging.getLogger(__name__)


# 参与者统一输出证据表，减少不同模型对分节/列表的随机发挥。
_OUTPUT_FORMAT_STYLE = (
    "【排版规则】\n"
    "1. 第一段必须是结论: 报告以『## 结论』小节开头, 第一句就是『**结论: <立场> · <评分>** — 一句话(引用关键数字)』; "
    "禁止以『数据不足』『触发条件』『以下是分析』等开头; 结论段以结论为主体不堆砌缺失清单, "
    "但若结论由数据不足触发 (如 neutral/WATCH) 必须一句话说明原因\n"
    "2. 小节顺序固定: ## 结论 → ## 分析(证据表) → ## 推荐/事件驱动结论/风控结论 → ## 触发条件 → ## 数据不足; "
    "禁止调整顺序或在结论前堆叠任何小标题\n"
    "3. 分析段用一张 Markdown 证据表 (固定列 | 判断项 | 结论 | 关键证据 | 解读 | 对立场影响 |)\n"
    "4. **表格必须是标准竖线语法**: 表头行、分隔行、每行数据都必须以 | 开头和结尾，"
    "单元格之间用单个 | 分隔，禁止用空格/多个空格分隔列\n"
    "5. **分隔行必须完整书写**: 每个单元格都要有分隔符，如 |---|---| 或 |-----|-----|，"
    "禁止只写 --- --- ---（省略竖线）\n"
    "6. **表格前后各空一行**: 表格块与上、下文本之间都必须留一个空行，保证表格独立成块\n"
    "7. 不要按因子逐段机械枚举；解释和触发条件放在表格后\n"
    "8. 数据缺失也保留对应表格行，写 [数据缺失: 字段名]，不得只输出‘数据不足’\n"
    "9. 关键数字加粗，ETF 代码写全；末尾仍附结构化 JSON 摘要\n"
    "10. 数据口径问题仅在存在缺失/冲突时写 1-2 句；无问题时不写该段 (不写『无重大口径冲突』占位)\n"
    "11. 数字自检: 所有 'X<Y' / 'X≥Y' 判断与计算必须算术自洽，金额统一 亿/万 并正确换算 "
    "(0.25亿=2500万=2500万元)，禁止自创阈值或写出单位未换算的矛盾式\n"
    "12. 引用规则编号 (ADR-x) / 公式名 / 规则名 必须是本 system message 实际出现的; "
    "本 prompt 没有的规则一律写『基于注入数据判断』，禁止自创；阈值只用数字描述，不附加条款编号\n"
)

_MODERATOR_FORMAT_STYLE = (
    "- 整合报告时用 ## 小标题分节 (依据 / 核心矛盾 / 综合判定 / 下一步)\n"
    "- 关键数字加粗, ETF 代码写全; 每节 2-3 句, 节与节之间空一行\n"
    "- 最终裁定必须输出 ModeratorOutput JSON (见 schema), 不得用 Markdown 代替"
)


# 2026-08-09 (System Agent 拒答): 用户问题与量化/股票完全无关时, System Agent
# 返回这句固定提示, 不派任何 worker/Moderator (图在 dispatch_round1 短路到 END)。
OUT_OF_SCOPE_REPLY = "本助手只负责回应量化相关的知识，暂不回答其他领域的问题。"

# 2026-08-13 (q9 e2e): 问题含这些量化关键词时, 即使 LLM 路由误判 out_of_scope
# 也强制派 worker — 拒答只能用于真正无关话题 (闲聊/编程/天气等)。
# 注意: 不要放"怎么样/如何/分析"等泛化词 (会把"今天天气怎么样"误保护)。
_QUANT_KEYWORDS = (
    # 板块 / 资金 / 价格 动作
    "板块",
    "轮动",
    "行业",
    "ETF",
    "行情",
    "涨幅",
    "跌幅",
    "热点",
    "资金",
    "流入",
    "流出",
    "涨停",
    "跌停",
    "北向",
    "主力",
    "估值",
    "动量",
    "拥挤",
    "观察池",
    "值得买",
    "值得关注",
    "介入",
    "走势",
    "K线",
    "技术面",
    "趋势",
    "支撑",
    "压力位",
    "买入",
    "卖出",
    "仓位",
    "大盘",
    "指数",
    "市场",
    "股票",
    "股价",
    "基本面",
    "财报",
    "业绩",
    "利率",
    "降息",
    "加息",
    "政策",
    "监管",
    "龙头",
    "细分",
    "景气",
    "A股",
    "a股",
    "股市",
    "牛市",
    "熊市",
    "反弹",
    "回调",
    "放量",
    "缩量",
    # ADR-0036: 补充缺失量化术语 (圆桌 / 报告术语 + 宏观变量)
    # 2026-08-10: 移除泛词 推荐/观察/拒 — 命中"推荐一本小说/帮我观察天气/拒绝回答"
    # 等闲聊, 破坏 q9 拒答语义 (test_out_of_scope_protection_keeps_quant_questions)。
    "圆桌",
    "研报",
    "估值",
    "评分",
    "因子",
    "拥挤度",
    "换手",
    "净流入",
    "主力净",
    "龙虎榜",
    "游资",
    "复盘",
    "宏观",
    "汇率",
    "人民币",
    "美元",
    "PMI",
    "CPI",
    "GDP",
    "商品",
    "期货",
    "黄金",
    "原油",
    "美元指数",
    # 量化基金 / 套利 / 衍生品
    "量化",
    "套利",
    "对冲",
    "夏普",
    "最大回撤",
    "回撤",
    "胜率",
    "超额",
    "Alpha",
    "alpha",
    "Beta",
    "beta",
    # 行业细分 (覆盖典型申万一级)
    "半导体",
    "新能源",
    "医药",
    "消费",
    "银行",
    "地产",
    "军工",
    "汽车",
    "光伏",
    "锂电",
    "储能",
    "白酒",
    "保险",
    "券商",
    "钢铁",
    "煤炭",
    "化工",
    "有色",
    "传媒",
    "游戏",
    "教育",
    "通信",
    # 英文
    "stock",
    "equity",
    "etf",
    "fund",
    "index",
    "market",
)


def _is_out_of_scope_protected(question: str) -> bool:
    """True = 问题含量化关键词, 不应被拒答 (LLM 误判保护)."""
    q = (question or "").strip().lower()
    if not q:
        return True
    return any(kw.lower() in q for kw in _QUANT_KEYWORDS)


# 路由 worker 白名单 (与 BaseRoundtableEngine.WORKER_KEYS 一致, 模块级供
# _ensure_risk_present 使用 — 避免在函数内引类属性造成循环)。
_RT_WORKER_KEYS: tuple[str, ...] = ("market", "event", "analysis", "risk")


def _ensure_risk_present(decision: dict[str, Any]) -> dict[str, Any]:
    """路由决策的确定性补回 (审计 P1-2, 2026-08-10 用户确认).

    规则: 决策模式 (full_analysis / followup) workers 必含 risk — 决策路径
    风控不可缺 (对齐 AGENTS.md §3.1 三层硬风控不可覆盖 + TradingAgents 固定
    风控团模式)。纯信息模式 (info_only) 允许减员 — Moderator 关推荐通道。
    out_of_scope 保持 workers=[] (拒答路径不补)。
    """
    workers = [w for w in (decision.get("workers") or []) if w in _RT_WORKER_KEYS]
    scope = str(decision.get("intent") or "").lower()
    mode = str(decision.get("mode") or "full_analysis").lower()
    if scope == "out_of_scope":
        return decision
    if mode != "info_only" and "risk" not in workers:
        workers.append("risk")
    return {**decision, "workers": workers}


# ── 证据门禁 (审计 P0-2, 2026-08-10) ───────────────────────────────────
# 参照 GroundGuard OrphanNumberChecker: 无工具证据的精确声明/孤儿数字从终裁
# 剥离 + 记 violation。两层检查:
# 1) 高危声明关键词 — PDF 页码 / sha256 / hash / 回测胜率 / 精确权重
# 2) 孤儿数字 — 百分比 / 亿 / 万 金额 (证据串里没出现过 = 可能幻觉)
_EVIDENCE_CLAIM_RE = re.compile(
    r"(?:PDF|pdf|第\s*\d+\s*页|页码|sha[- ]?256|hash|哈希|"
    r"回测.{0,6}胜率|胜率\s*\d+%|\d+\.\d+%权重|权重\s*[\d.]+%)",
    re.IGNORECASE,
)
_NUMBER_CLAIM_RE = re.compile(
    r"(?:\d+\.\d+%|\d+\s*%|\d+\.\d+\s*亿|\d+\s*亿|\d+\.\d+\s*万)",
    re.IGNORECASE,
)


def _evidence_claims_in_text(text: str) -> list[str]:
    return sorted({m.group(0) for m in _EVIDENCE_CLAIM_RE.finditer(text or "")})


def _orphan_numbers_in_text(text: str) -> list[str]:
    return sorted({m.group(0) for m in _NUMBER_CLAIM_RE.finditer(text or "")})


def _strip_unevidenced_claims(
    text: str, *, evidence_sources: str
) -> tuple[str, list[str]]:
    """剥离无工具证据支撑的精确声明 (审计 P0-2)。

    证据 = 本轮工具真实返回 + 注入 worker 的确定性 context 视图 (由
    ``_collect_evidence_sources`` 提供)。任何声明/孤儿数字在证据串里出现过 →
    放行；否则按所在位置分两种处理，记 violation:

    * **Markdown 表格行内** (header / sep / body): cell-level 替换 (c →
      ``【证据缺失:c】``), 保留 ``|`` 结构与换行 — 防止表格行被吃成占位符后
      与下一行粘连, 触发前端 ``<table>`` 5 列错位 + 表格外冒孤立占位符.
    * **表格外**: 句级剥离, 把所在句子 (到下一个 ``。`` 或 ``\n``) 整体替换为
      ``【该声明无工具证据，已移除】。`` (沿用 ADR-0018 / 审计 P0-2 文案).

    长串优先匹配, 避免子串吃掉长串 (如 ``2.17%`` 先于 ``17%`` 命中).
    """
    if not text:
        return text, []
    evidence = evidence_sources or ""
    violations: list[str] = []

    claims = sorted(
        _evidence_claims_in_text(text) + _orphan_numbers_in_text(text),
        key=lambda s: -len(s),
    )
    if not claims:
        return text, violations

    # 1) 把表格块提到临时槽位, 保护 | 结构与换行不被句子级 stripper 吞掉.
    _TBL_PLACEHOLDER = "\u0000TBL{}\u0000"
    table_blocks: list[str] = []

    def _stash_table(match: re.Match[str]) -> str:
        block = match.group(0)
        leading_nl = block.startswith("\n")
        trailing_nl = block.endswith("\n")
        block = block.strip("\n")
        table_blocks.append(block)
        ph = _TBL_PLACEHOLDER.format(len(table_blocks) - 1)
        return ("\n" if leading_nl else "") + ph + ("\n" if trailing_nl else "")

    masked = re.sub(
        # header 行 (含 | 且非分隔行) + sep 行 (|---|--- 或 -:| :- 变体) + body 行 (0+)
        r"^[^\n]*\|[^\n]*\n"
        r"\s*\|?[\s\-:|]+\|?\s*\n"
        r"(?:[^\n]*\|[^\n]*\n)*",
        _stash_table,
        text,
        flags=re.M,
    )

    # 2) 对表格外部分应用旧句级 stripper (不变的行为).
    for c in claims:
        if c.lower() in evidence.lower():
            continue
        masked = re.sub(
            rf"([^。\n]*{re.escape(c)}[^。\n]*)[。\n]?",
            "【该声明无工具证据，已移除】。",
            masked,
        )
        violations.append(f"removed_unevidenced_claim:{c}")

    # 3) 对每个表格块做 cell-level 替换 (保留 | 和换行, 表格结构不变).
    cleaned_tables: list[str] = []
    for tbl in table_blocks:
        for c in claims:
            if c.lower() in evidence.lower():
                continue
            # 仅在 cell 内替换: 行首尾 | 之间的内容, 保持 | 不动.
            tbl = re.sub(
                rf"\|([^\n]*?){re.escape(c)}([^\n]*?)\|",
                lambda m: f"|{m.group(1)}【证据缺失:{c}】{m.group(2)}|",
                tbl,
            )
            violations.append(f"removed_unevidenced_claim:{c}")
        cleaned_tables.append(tbl)

    # 4) 把表格块还原.
    for i, tbl in enumerate(cleaned_tables):
        masked = masked.replace(_TBL_PLACEHOLDER.format(i), tbl)

    return masked, violations


def _strip_think_blocks(text: str) -> str:
    """Strip ALL <think>/<thinking> ... </think>/</thinking> blocks (anywhere).

    2026-08-10 (e2e): MiniMax-M3 的 CoT 可能出现在报告中间/结尾 (非开头),
    LLMClient 只剥开头块 — 解析前统一剥离, 防泄漏进 JSON/报告。
    """
    text = text or ""
    text = re.sub(r"<think(?:ing)?>.*?</think(?:ing)?>", "", text, flags=re.S)
    return re.sub(r"</?think(?:ing)?>", "", text)


def _strip_highrisk_claims_only(
    text: str, *, evidence_sources: str
) -> tuple[str, list[str]]:
    """只剥离高危声明 (PDF/页码/sha256/hash/回测胜率), 不动孤儿数字.

    2026-08-10 (e2e 发现): 推荐理由的数字常是 pool 注入的改述 (如"29.99亿"
    vs 注入"299,900万"), 孤儿数字检查会误判 → 整句剥离成占位符, 推荐理由
    变空。理由层只拦明确的高危声明 (PDF 页码/hash 等伪造高危项)。
    """
    if not text:
        return text, []
    evidence = evidence_sources or ""
    violations: list[str] = []
    for c in _evidence_claims_in_text(text):
        if c.lower() in evidence.lower():
            continue
        text = re.sub(
            rf"[^。\n]*{re.escape(c)}[^。\n]*[。\n]?",
            "【该声明无工具证据，已移除】。",
            text,
        )
        violations.append(f"removed_unevidenced_claim:{c}")
    return text, violations


def _strip_unevidenced_claims_from_dict(
    payload: dict[str, Any] | None, *, evidence_sources: str
) -> tuple[dict[str, Any], list[str]]:
    """对终裁 JSON dict 的字符串字段 (verdict/summary/推荐 reason) 应用门禁。

    直接操作解析后的字段, 不碰 JSON 结构 — 避免破坏结构化通道。
    2026-08-10 (e2e): 推荐 reason 只做高危声明层 (见 _strip_highrisk_claims_only),
    避免改述数字被孤儿数字检查误伤成空理由。
    """
    if not isinstance(payload, dict):
        return payload or {}, []
    violations: list[str] = []
    for _field in ("verdict", "summary"):
        _val = payload.get(_field)
        if not isinstance(_val, str) or not _val:
            continue
        _clean, _v = _strip_unevidenced_claims(_val, evidence_sources=evidence_sources)
        if _v:
            payload[_field] = _clean
            violations.extend(_v)
    _recs = payload.get("etf_recommendations")
    if isinstance(_recs, list):
        for _rec in _recs:
            if isinstance(_rec, dict) and _rec.get("reason"):
                _clean, _v = _strip_highrisk_claims_only(
                    str(_rec["reason"]), evidence_sources=evidence_sources
                )
                if _v:
                    _rec["reason"] = _clean
                    violations.extend(_v)
    return payload, violations


# ── LangGraph state (ADR-0023/0025) ────────────────────────────────────
def _merge_dict(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, Any]:
    """LangGraph reducer: 并行节点把 {key: value} 合并进共享 dict."""
    return {**(a or {}), **(b or {})}


class RoundtableState(TypedDict, total=False):
    """LangGraph 圆桌 state (supervisor → workers → moderator → finalize)."""

    question: str
    trade_date: str
    top_sectors: list[dict[str, Any]]
    gainers: list[dict[str, Any]]
    etf_pool: list[dict[str, Any]]
    conversation_history: list[dict[str, Any]]
    route_decision: dict[str, Any] | None
    force_neutral: bool
    reports: Annotated[dict[str, str], _merge_dict]
    stances: Annotated[dict[str, str], _merge_dict]
    data_status: Annotated[dict[str, str], _merge_dict]
    moderator_questions: str
    round2: Annotated[dict[str, str], _merge_dict]
    # 2026-08-13: worker 跨轮工具记忆 — Round 1 已调工具拿到的数据存这里,
    # Round 2 追问时直接从记忆读, 不重复调工具 (提速 + 防幻觉)。
    tool_memory: Annotated[dict[str, list[dict[str, Any]]], _merge_dict]
    final_decision: dict[str, Any] | None
    raw_messages: Annotated[list[dict[str, Any]], operator.add]


# ============================================================
# ADR-0018 PR-2b: 结构化终止条件
# ============================================================


def _strip_markdown_code_fence(content: str) -> str:
    """剥离 Markdown 代码围栏 (```json ... ```) 和前后多余文字.

    LLM 经常把 JSON 包在 ```json ... ``` 里, 或者在 JSON 前后加说明文字.
    本函数做轻量预处理: 如果整段被一个围栏包裹, 直接提取围栏内容;
    否则原样返回 (后续 balanced-brace 会处理).
    """
    # 匹配 ```json ... ``` 或 ``` ... ```
    fence_match = re.search(r"```(?:json)?\s*\n?(.*?)\n?\s*```", content, re.DOTALL)
    if fence_match:
        inner = fence_match.group(1).strip()
        # 只有当内部看起来像 JSON 时才替换
        if inner.startswith("{"):
            return inner
    return content


def _extract_balanced_json(content: str) -> list[str]:
    """从 content 中提取所有完整的 JSON 对象 (balanced-brace walk).

    处理字符串内的 {}、转义字符等. 返回按出现顺序排列的 JSON 字符串列表.
    """
    results: list[str] = []
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", content):
        start = m.start()
        try:
            obj, end_idx = decoder.raw_decode(content, start)
            if isinstance(obj, dict):
                # raw_decode 返回的 end_idx 是绝对位置, 不是相对偏移
                results.append(content[start:end_idx])
        except json.JSONDecodeError:
            continue
    return results


def _is_moderator_final_json(messages: list[Any]) -> bool:
    """检查最后一条消息是不是 Moderator 输出的含 final_decision 的 JSON.

    严格判定:
    - 必须 source == "Moderator" / "Auditor_Agent" / "System_Moderator"
    - content 含 `"final_decision"` / `"pressure"` /
      `"etf_recommendations"` 字段的合法 JSON
    - 使用 balanced-brace 解析 (支持嵌套对象, 如 etf_recommendations 数组)

    同时接受旧消息对象 (``msg.source``) 和序列化 dict
    (``msg["source"]``), 供 LangGraph 边条件与主路径收敛判定共用.

    返回: bool. True 表示 Moderator 已经出了最终裁定, 可以终止.
    """
    if not messages:
        return False
    last = messages[-1]
    source = (
        last.get("source", "")
        if isinstance(last, dict)
        else getattr(last, "source", "")
    ) or ""
    if source not in {"Moderator", "Auditor_Agent", "System_Moderator"}:
        return False
    content = (
        last.get("content", "")
        if isinstance(last, dict)
        else getattr(last, "content", "")
    ) or ""
    if not isinstance(content, str):
        return False
    # 2026-08-08 fix: LLM may use Chinese labels instead of English field names.
    _CN_ALIASES = ("\u6700\u7ec8\u51b3\u7b56", "\u538b\u529b", "\u63a8\u8350")
    has_en = all(k in content for k in _MODERATOR_FINAL_FIELDS)
    has_cn = all(a in content for a in _CN_ALIASES)
    if not has_en and not has_cn:
        return False
    # -- JSON parse path (English fields) --
    if has_en:
        cleaned = _strip_markdown_code_fence(content)
        candidates = _extract_balanced_json(cleaned)
        for snippet in candidates:
            try:
                obj = json.loads(snippet)
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(obj, dict) and all(k in obj for k in _MODERATOR_FINAL_FIELDS):
                return True
        if cleaned == content:
            for snippet in _extract_balanced_json(content):
                try:
                    obj = json.loads(snippet)
                except (json.JSONDecodeError, ValueError):
                    continue
                if isinstance(obj, dict) and all(
                    k in obj for k in _MODERATOR_FINAL_FIELDS
                ):
                    return True
    # -- Markdown prose path (Chinese field names) --
    if has_cn:
        _d_pat = r"(?:\u6700\u7ec8\u51b3\u7b56|final_decision)[\*\*]*\s*[:=]\s*(RECOMMEND|WATCH|REJECT)"
        _p_pat = (
            r"(?:\u538b\u529b|pressure)[\*\*]*\s*[:=]\s*(upgrade|neutral|downgrade)"
        )
        if re.search(_d_pat, content, re.IGNORECASE) and re.search(
            _p_pat, content, re.IGNORECASE
        ):
            return True
    return False


class RoundtableRunError(RuntimeError):
    """LangGraph 圆桌失败 (ADR-0019): 直接报错, 不再返回 fallback result."""

    def __init__(
        self,
        reason: str,
        *,
        error_code: str,
        raw_messages: list[dict[str, Any]] | None = None,
    ):
        self.reason = reason
        self.error_code = error_code
        self.raw_messages = raw_messages or []
        super().__init__(f"{error_code}: {reason}")


class RoundtableStatus(str, Enum):
    """Run-level status of a LangGraph roundtable.

    Persisted in :class:`BaseRoundtableResult.status` and exposed in the
    ``to_summary_dict()`` payload so the front-end and audit trail can
    distinguish a healthy completion from a degraded / failed run.

    Values are stable strings (subclass of ``str``) so the JSON shape is
    identical whether the consumer is Python or JavaScript.
    """

    COMPLETED = "completed"
    DEGRADED = "degraded"
    FAILED = "failed"
    DETERMINISTIC_FALLBACK = "deterministic_fallback"


AGENT_SPEAKERS = {
    "Market_Agent": "Market",
    "Event_Agent": "Event",
    "Analysis_Agent": "Analysis",
    "Risk_Agent": "Risk",
    "System_Moderator": "Moderator",
    # 2026-08-08: market_hotspot 圆桌的 Moderator 用 Auditor_Agent 名 — 映射缺失
    # 导致 _build_verdict_text 找 source == "Auditor" 永远不匹配,
    # LLM 的 Moderator 总结进不了最终报告 (verdict 只剩模板)。
    "Auditor_Agent": "Auditor",
}

# Known business speakers that may appear in serialized legacy events.  Most
# production roundtables use names from ``AGENT_SPEAKERS``; market-hotspot uses
# ``Auditor_Agent`` as its final synthesis seat.  Tests may use stub rosters
# with generic names, so forwarding cannot rely only on the local roster names.

# Five agents = one "round" (Market, Event, Analysis, Risk, Moderator).
# Refactor's invariant: the segmenter increments ``round`` whenever a speaker
# already seen in the current segment re-appears.  This makes round numbering
# survive 1..N rounds and is shared by all three paths.
TEAM_SIZE = 5


@dataclass
class BaseRoundtableResult:
    """Generic result envelope for every LangGraph roundtable path.

    Subclasses may extend with path-specific decision fields, but the audit
    fields (provider, agent_outputs, dialogue_records, raw_messages,
    warnings, error) are stable for the front-end and tests.

    The Phase 2 audit trail adds three new fields:

    * ``status``  - :class:`RoundtableStatus` enum value
      (completed / degraded / failed / deterministic_fallback).
    * ``error_code`` - machine-readable short reason
      (``timeout`` / ``autogen_stream_error`` / ``moderator_parse_error``
      / ``all_candidates_risk_blocked`` / …).  Stable across runs so the
      front-end can branch on it.
    * ``termination_reason`` - one of
      ``converged`` / ``risk_veto`` / ``max_rounds`` / ``timeout`` /
      ``failed`` / ``deterministic``.  Records *why* the run stopped.
    """

    provider: str = "langgraph"
    mode: str = "roundtable"
    summary: str = ""
    agent_outputs: list[RoundtableAgentOutput] = field(default_factory=list)
    dialogue_records: list[RoundtableDialogueTurn] = field(default_factory=list)
    round_history: list[dict[str, Any]] = field(default_factory=list)
    raw_messages: list[dict[str, Any]] = field(default_factory=list)
    final_decisions: list[dict[str, Any]] = field(default_factory=list)
    excluded_by_roundtable: list[dict[str, Any]] = field(default_factory=list)
    llm_provider: str = ""
    model: str = ""
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    stance_disagreements: list[dict[str, Any]] = field(default_factory=list)
    status: RoundtableStatus = RoundtableStatus.COMPLETED
    error_code: str = ""
    termination_reason: str = ""

    # ADR-0018 PR-2b: 3 个新字段, 显式说明终止原因
    termination_kind: str = ""  # "moderator_final" / "max_turns" / "fallback" / "error"
    termination_detail: str = ""  # 详细描述, 给前端/审计/调试用
    termination_source: str = (
        ""  # 触发终止的具体节点/消息 source (e.g. "Moderator" / "timeout")
    )

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "mode": self.mode,
            "agent_outputs": [
                item.model_dump(mode="json") for item in self.agent_outputs
            ],
            "dialogue_records": [
                item.model_dump(mode="json") for item in self.dialogue_records
            ],
            "round_history": self.round_history,
            "summary": self.summary,
            "raw_messages": self.raw_messages,
            "final_decisions": self.final_decisions,
            "excluded_by_roundtable": self.excluded_by_roundtable,
            "llm_provider": self.llm_provider,
            "model": self.model,
            "error": self.error,
            "warnings": self.warnings,
            "stance_disagreements": self.stance_disagreements,
            "status": self.status.value,
            "error_code": self.error_code,
            "termination_reason": self.termination_reason,
            # ADR-0018 PR-2b: 显式终止原因 (要求 §2.5 "输出为什么终止")
            "termination_kind": self.termination_kind,
            "termination_detail": self.termination_detail,
            "termination_source": self.termination_source,
        }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _model_for_source(source: str, team_agents: list[Any]) -> str:
    """Look up the model string the agent is bound to.

    AutoGen's ``AssistantAgent`` stores its client at ``_model_client``; we
    read the model attribute (best effort) and fall back to ``""``. Older
    versions exposed ``model_client`` directly, so we probe both.
    """
    for agent in team_agents or []:
        if getattr(agent, "name", "") != source:
            continue
        client = getattr(agent, "_model_client", None) or getattr(
            agent, "model_client", None
        )
        model = getattr(client, "model", None)
        if model:
            return str(model)
    return ""


def _stringify(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(getattr(item, "text", item)) for item in content)
    return str(content or "")


def _speaker_label(source: str) -> str:
    return AGENT_SPEAKERS.get(source, source)


# ADR-0018/ADR-0019: 结构化终止边界常量 — Moderator 最终裁定 JSON 的关键字段。
# ``etf_recommendations`` is part of the market-hotspot SSE contract; accepting
# only final_decision/pressure would allow an incomplete final JSON to pass the
# structured boundary and then fail later in the parser.
_MODERATOR_FINAL_FIELDS = ("final_decision", "pressure", "etf_recommendations")


class BaseRoundtableEngine(ABC):
    """Reusable LangGraph 4-worker + Moderator roundtable base."""

    # 默认 TEAM_SIZE = 5 (4 专才 + 1 Moderator).
    # 子类可覆盖 (如 MarketHotspotRoundtable).
    TEAM_SIZE = TEAM_SIZE

    def __init__(
        self,
        *,
        model: str | None = None,
        provider: str | None = None,
        timeout_seconds: float | None = None,
        max_turns: int | None = None,
    ) -> None:
        from ..config import config

        cfg = config.get_all()
        self.provider = provider or cfg.get("llm_provider", "deepseek")
        self.model = model or cfg.get("deep_think_llm", "deepseek-chat")
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else cfg.get("roundtable_timeout", 120.0)
        )
        self.max_turns = max_turns or cfg.get("roundtable_max_turns", 20)
        # 发言模式: 第一轮 4 角色并行独立分析, Moderator 提问, 第二轮回应.
        # LangGraph supervisor 编排 (ADR-0023/0025), 不再使用 autogen 的
        # MaxMessageTermination / 自由讨论消息数上限。
        self.max_discussion_messages = int(cfg.get("roundtable_discussion_messages", 3))

    # ------------------------------------------------------------------
    # Subclass contract
    # ------------------------------------------------------------------
    def _build_agents(self, model_client: Any, **kwargs: Any) -> list[Any]:
        """[LEGACY] 旧 AutoGen 契约, 已废弃 — LangGraph 引擎用 _worker_prompt 等."""
        raise NotImplementedError("legacy AutoGen contract; use _worker_prompt")

    def _build_task_prompt(self, **kwargs: Any) -> str:
        """[LEGACY] 旧 AutoGen 契约, 已废弃."""
        raise NotImplementedError("legacy AutoGen contract")

    @abstractmethod
    def _build_moderator_contract(self) -> str:
        """Plain-text contract describing the JSON Moderator must emit."""

    # ------------------------------------------------------------------
    # ADR-0018 PR-2a: skill-driven system_message
    # ------------------------------------------------------------------
    def _compose_system_message(
        self,
        skill: RoundtableSkill,
        *,
        system_context: str = "",
        extra_contract: str = "",
        extra_after: tuple[str, ...] = (),
        include_tool_workflow: bool = True,
        extra_head: str = "",
        compact: bool = False,
    ) -> str:
        """把 RoundtableSkill 字段拼成 AssistantAgent 的 system_message.

        拼接顺序:
          1. 角色定位 + role_contract
          2. 6 段契约 (input / output / boundary / failure / reject)
          3. thinking_template (角色专属思考模板, D 选项核心)
          4. report_template + respond_template (双轮)
          5. moderator_question_style (回应 Moderator 提问)
          6. extra_contract (子类特有的业务规则, 如 Risk 否决条件)
          7. system_context (运行时 context: 板块列表 / ETF 池等)
          8. extra_after (子类后置 section, 如 Moderator JSON 契约)

        子类 _build_agents 应该:
          skill = get_skill("market")
          msg = self._compose_system_message(
              skill,
              system_context=sector_context,
              extra_contract=participant_contract,
          )
          agent = AssistantAgent(name="Market_Agent", system_message=msg, ...)
        """
        is_moderator = skill.key == "moderator"
        if is_moderator:
            # Moderator 专用 3 模板 (integrate/question/finalize), 不是
            # participant 的 report/respond 双轮模板. PR-2a 遗留缺口: 统一
            # 拼 report/respond 导致 moderator 的 finalize_template 不进
            # system_message, 双轮拓扑的最终裁定 JSON 契约缺失.
            round_sections = [
                "## Moderator 整合 4 份报告",
                skill.integrate_template,
                "",
                "## Moderator 针对性提问 (第一轮后)",
                skill.question_template,
                "",
                "## Moderator 最终裁定 (第二轮后, 必须输出 JSON 契约)",
                skill.finalize_template,
            ]
            if skill.output_schema:
                round_sections += ["", "## 输出 schema", skill.output_schema]
        else:
            round_sections = [
                "## 思考模板 (角色专属, 必走)",
                skill.thinking_template,
                "",
                "## 第一轮: 按思考模板输出报告",
                skill.report_template,
                "",
                "## 第二轮: 回应 Moderator 提问",
                skill.respond_template,
                "",
                "## Moderator 提问时怎么回应",
                skill.moderator_question_style,
            ]
        parts: list[str] = []
        if extra_head:
            # 2026-08-08: 工具点名指令放 system_message 最前 (角色契约前),
            # 防止被长 prompt 淹没 (完整圆桌 qwen 不触发 function call)。
            parts += [extra_head, ""]
        parts += [
            f"你是 {skill.display_name}。",
            "",
            "## 角色契约",
            skill.role_contract,
            "",
            "## 工作范式 (ADR-0022: 工具核实)",
            (
                skill.tool_workflow
                if include_tool_workflow
                else "(无工具约束; 基于注入 context 输出)"
            ),
            "",
            "## 你要看",
            skill.input_contract,
            "",
            "## 你要输出",
            skill.output_contract,
            "",
            "## 输出排版要求 (必守, 影响可读性)",
            _MODERATOR_FORMAT_STYLE if is_moderator else _OUTPUT_FORMAT_STYLE,
            "",
            "## 硬边界（违反必拒答）",
            *[f"- {r}" for r in skill.boundary_rules],
            "",
            "## 失败兜底",
            *[f"- {m}" for m in skill.failure_modes],
            "",
            "## 禁止说",
            "/ ".join(skill.reject_phrases),
            *(
                []
                if compact
                else ["", "## 示例", *[f"- {s}" for s in skill.few_shot_examples]]
            ),
            "",
            *round_sections,
        ]
        if extra_contract:
            parts.extend(["", "## 子类附加契约", extra_contract])
        if system_context:
            parts.extend(["", "## 当前 context (运行时)", system_context])
        for section in extra_after:
            parts.extend(["", section])
        return "\n".join(parts)

    def _build_participant_contract(self) -> str:
        """Common participant rules — overridable but rarely needed.

        完整报告 + summary/full 分离 + 协调约束:
        - 圆桌席位只显示短总结 (≤ 50 字), 完整 Markdown 发言进详情
        - 正文遵守角色 skill 的 report_template，不再叠加互相冲突的 200 字限制
        - 末尾追加 JSON {agent, stance, summary, reasons} 四个字段
        """
        return (
            "【发言模式 (两阶段)】\n"
            "  第 1 轮: 按固定顺序轮流独立发言, 只围绕给定标的/候选讨论; 明确给出 "
            "support / caution / block; 必须写出证据、反对意见和需要人工审批的条件; "
            "不要虚构外部行情。\n"
            "  后续轮为自由讨论: 只针对前序发言的实质分歧进行反驳或补充; 无新观点就简短附"
            "和, 不重复他人已说内容。\n"
            "  **禁止复述**: 你的发言只包含你角色的独立分析, 不得把其他 agent 的报告"
            " (如 '## Market Agent 第一轮报告') 原样贴进自己的输出 — 团队上下文里已有"
            "他人发言, 复述 = 冗余 + 污染 UI。引用他人观点用一句话概括, 不要整段照搬。\n"
            "  **禁止假装调用工具**: 只有真正发起 function call (工具执行并返回) 才算"
            "调用工具; 未实际调用时, 不要编造'我调用了 X 工具返回 Y' — 一律写"
            "「基于注入 context 数据」, 数据不足就明说。虚构工具调用 = 幻觉, 违者拒答。\n"
            "\n"
            "【历史日口径 (2026-08-10)】分析历史交易日 (trade_date 早于今天) 时: "
            "工具实时返回的数据若日期晚于分析日, 必须标注『实时快照』, "
            "不得当作分析日当天的既定事实 (未来数据不参与当日结论)。\n"
            "\n"
            "【基于已有数据 (2026-08-10, 用户反馈)】注入的 tier 数据与工具返回就是"
            "本轮可用的全部数据 — **必须基于它们完成分析并给出结论**, 禁止把"
            "「某字段缺失」当作不分析的借口。缺失标注规则: 只有**影响结论的核心**"
            "字段缺失才标 [数据缺失: xxx], 且一句话带过 + 用其他可用数据兜底判断; "
            "**禁止逐字段罗列缺失清单** (那会淹没你真正拿到的数据)。已有数据足够时"
            "直接给结论, 缺失字段仅在证据表中注明。\n"
            "\n"
            "【完整报告 + 总结/全文分离 (硬约束)】\n"
            "  正文必须按当前角色的 report_template 输出完整 Markdown 报告，结论先行，"
            "不得只返回‘数据不足’一句或只返回 JSON。缺失维度要逐项说明，已有数据仍需完成分析。\n"
            "  summary 字段 ≤ 50 中文字符, 是发言的「圆桌席位卡片」显示内容 — "
            "必须能让人扫一眼就知道你的立场和最关键的 1 个理由。\n"
            '  例如 summary: "推荐: 半导体板块资金净流入 + 政策面支持, 流动性 OK"; '
            "  完整理由在 text 字段展开。\n"
            "\n"
            "【输出格式 (严格按此)】\n"
            "  1) 按角色 report_template 输出完整 Markdown 正文；数据不足时也要写清已收到的数据、"
            "缺失字段、可得出的中性结论和需要补采的内容。\n"
            "  2) 末尾追加 JSON 块 (必须含 summary 字段):\n"
            "```json\n"
            "{\n"
            '  "agent": "<YourName>",\n'
            '  "stance": "<support|caution|block|neutral>",\n'
            '  "summary": "≤50 字短总结, 给圆桌席位卡片用",\n'
            '  "reasons": ["<r1>", "<r2>"]\n'
            "}\n"
            "```\n"
            "\n"
            "【协调 (system)】\n"
            "  - 不要复述其他 agent 已说过的证据; 只补充新视角或反驳。\n"
            "  - stance 必须从 support / caution / block / neutral 中选; 数据不足用 neutral。\n"
            "  - 不要重复「开始发言」「以下是分析」之类客套, 第一句就是结论。\n"
        )

    @abstractmethod
    def _parse_output(self, raw_messages: list[dict[str, Any]], **kwargs: Any) -> Any:
        """Convert raw roundtable messages into the subclass-specific result."""

    # ------------------------------------------------------------------
    # Sync / async entrypoints
    # ------------------------------------------------------------------
    def run(self, **kwargs: Any) -> Any:
        """Public sync entrypoint — wraps the async stream in ``asyncio.run``."""
        # Guard against re-entering an active loop (e.g. tests running under pytest-asyncio).
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            raise RuntimeError(
                "LangGraph roundtable cannot run inside an active event loop"
            )
        return asyncio.run(self._run_langgraph_roundtable(**kwargs))

    async def _run_langgraph_roundtable(self, **kwargs: Any) -> Any:
        """Async core (ADR-0023/0025): run LangGraph graph, then parse result.

        ADR-0019: 失败直接抛 :class:`RoundtableRunError` (不静默降级)。
        """
        graph = self._build_graph()
        state = self._initial_state(**kwargs)
        config = self._graph_config(**kwargs)
        raw_messages: list[dict[str, Any]] = []
        try:
            async with asyncio.timeout(self.timeout_seconds):
                async for _chunk in graph.astream(
                    state, config=config, stream_mode="custom"
                ):
                    pass
            final = await graph.aget_state(config)
            raw_messages = list((final.values or {}).get("raw_messages") or [])
        except asyncio.TimeoutError:
            raise RoundtableRunError(
                reason=f"timeout_{int(self.timeout_seconds)}s",
                error_code="timeout",
                raw_messages=raw_messages,
            ) from None
        except RoundtableRunError:
            raise
        except Exception as exc:
            raise RoundtableRunError(
                reason=f"langgraph_stream_error: {type(exc).__name__}: {exc}",
                error_code="langgraph_stream_error",
                raw_messages=raw_messages,
            ) from exc
        return self._parse_output_or_raise(
            raw_messages, reason_prefix="langgraph", **kwargs
        )

    async def run_stream(self, **kwargs: Any):
        """LangGraph supervisor stream (ADR-0023/0025).

        Yields ``(kind, payload)`` tuples:
        * ``supervisor_decision`` — 主 Agent 派发决策 (workers 列表)
        * ``speaking`` / ``token`` / ``thought`` / ``speak`` — worker 流式事件
          (token = 正文增量, thought = 推理增量, speak = 完整发言)
        * ``tool_call`` — worker 工具调用日志 (预留)
        * ``status`` / ``result`` — run 级结束标记 (ADR-0019: 失败抛
          :class:`RoundtableRunError`, 不再返回 fallback result)。

        节点内 emit 的事件经 stream_mode="custom" 原样转发; ``speak`` 事件
        同时写入 ``raw_messages`` (与旧 autogen 序列兼容, ``_parse_output``
        继续消费)。checkpointer 用 conversation_id 作 thread_id, 支持多轮追问。
        """
        graph = self._build_graph()
        state = self._initial_state(**kwargs)
        config = self._graph_config(**kwargs)
        raw_messages: list[dict[str, Any]] = []
        try:
            async with asyncio.timeout(self.timeout_seconds):
                async for chunk in graph.astream(
                    state, config=config, stream_mode="custom"
                ):
                    if chunk is None:
                        continue
                    if isinstance(chunk, tuple) and len(chunk) == 2:
                        kind, payload = chunk
                        if kind == "speak":
                            raw_messages.append(self._event_to_record(payload))
                        yield (kind, payload)
                    else:
                        logger.debug("ignoring non-event stream chunk: %r", chunk)
            final = await graph.aget_state(config)
            state_raw = list((final.values or {}).get("raw_messages") or [])
            if state_raw:
                raw_messages = state_raw
        except asyncio.TimeoutError:
            logger.error("LangGraph roundtable timeout after %ss", self.timeout_seconds)
            yield ("status", {"status": "timeout"})
            raise RoundtableRunError(
                reason=f"timeout_{int(self.timeout_seconds)}s",
                error_code="timeout",
                raw_messages=raw_messages,
            )
        except RoundtableRunError:
            yield ("status", {"status": "failed", "error": "roundtable error"})
            raise
        except Exception as exc:  # pragma: no cover - via tests
            logger.error("LangGraph roundtable stream failed: %s", exc)
            yield ("status", {"status": "failed", "error": str(exc)})
            raise RoundtableRunError(
                reason=f"langgraph_stream_error: {type(exc).__name__}: {exc}",
                error_code="langgraph_stream_error",
                raw_messages=raw_messages,
            ) from exc

        try:
            result = self._parse_output(raw_messages, **kwargs)
            yield ("status", {"status": "completed"})
        except Exception as exc:
            logger.error("Moderator parse failed: %s", exc)
            yield ("status", {"status": "failed", "error": str(exc)})
            raise RoundtableRunError(
                reason=f"moderator_parse_error: {type(exc).__name__}: {exc}",
                error_code="moderator_parse_error",
                raw_messages=raw_messages,
            ) from exc
        yield ("result", result)

    @staticmethod
    def _event_to_record(payload: dict[str, Any]) -> dict[str, Any]:
        """Convert a ``speak`` payload into the raw_messages record shape."""
        return {
            "type": "TextMessage",
            "source": str(payload.get("agent") or ""),
            "ts": str(payload.get("ts") or _now_iso()),
            "model": str(payload.get("model") or ""),
            "latency_ms": 0,
            "content": str(payload.get("text") or ""),
            "call_id": str(payload.get("call_id") or ""),
            "token_usage": payload.get("token_usage") or {},
            "input_turn_ids": [],
        }

    # ------------------------------------------------------------------
    # LangGraph supervisor 引擎 (ADR-0023/0025)
    # ------------------------------------------------------------------
    # 拓扑: supervisor(主 Agent 路由) → round1 4 worker 并行 → Moderator
    # 提问 → round2 回应 → Moderator 终裁 → END。节点内用
    # ``get_stream_writer(config).emit((kind, payload))`` 发事件,
    # ``run_stream`` 以 stream_mode="custom" 收集后 yield 给 console。
    # 子类需提供 worker 的 prompt 构建 (``_worker_prompt`` 等)。

    WORKER_KEYS = ("market", "event", "analysis", "risk")

    def _build_llm(self) -> LLMClient:
        """LLM client honoring per-request provider/model overrides."""
        return LLMClient(provider=self.provider, model=self.model)

    def _graph_config(self, **kwargs: Any) -> dict[str, Any]:
        """LangGraph run config; thread_id 由 conversation_id 决定 (多轮延续)."""
        return {
            "configurable": {
                "thread_id": str(kwargs.get("conversation_id") or "default")
            }
        }

    def _initial_state(self, **kwargs: Any) -> dict[str, Any]:
        """Build the initial LangGraph state from run kwargs."""
        conversation_history = list(kwargs.get("conversation_history") or [])
        # 2026-08-11: 恢复历史会话后的追问 — conversation_id 有历史时, 自动
        # 从 MemoryStore 读前几轮 Q/A 摘要注入, 让 supervisor 路由时能看到
        # 之前结论 (而不只靠 UI 显示)。读失败静默 (不影响新会话)。
        if not conversation_history and kwargs.get("conversation_id"):
            try:
                from ..agents.memory_agent import MemoryStore

                ms = MemoryStore()
                entries = ms.get_conversation(str(kwargs.get("conversation_id")))
                for entry in entries[-6:]:  # 最近 6 轮
                    q = str(entry.get("question") or "").strip()
                    a = str(entry.get("answer") or "").strip()
                    if q or a:
                        # 审计 F3 (2026-08-10): 带 trade_date 标签注入 — 防
                        # 2026-07-30 的问题混入 2026-08-10 采集口径 (LLM 无法
                        # 区分历史日期数据与本轮数据)。
                        _td = str(entry.get("trade_date") or "").strip()
                        _tag = f"[{_td}] " if _td else ""
                        conversation_history.append(
                            f"{_tag}问: {q[:80]}\n{_tag}答: {a[:200]}"
                        )
                # 2026-08-12 (双层记忆): 长期 LLM 摘要优先注入 (长会话早期结论)
                summary = ms.get_conversation_summary(
                    str(kwargs.get("conversation_id"))
                )
                if summary:
                    conversation_history.insert(0, f"【会话长期摘要】\n{summary}")
            except Exception as exc:  # noqa: BLE001 — 历史注入失败不影响分析
                logger.debug("conversation_history load failed: %s", exc)
        return {
            "question": str(kwargs.get("question") or ""),
            "trade_date": str(kwargs.get("trade_date") or ""),
            "top_sectors": list(kwargs.get("top_sectors") or []),
            "gainers": list(kwargs.get("gainers") or []),
            "etf_pool": list(kwargs.get("etf_pool") or []),
            "conversation_history": conversation_history,
            "route_decision": None,
            "reports": {},
            "stances": {},
            "data_status": {},
            "moderator_questions": "",
            "round2": {},
            "final_decision": None,
            "raw_messages": [],
        }

    def _build_graph(self):
        """LangGraph StateGraph (supervisor → workers → moderator → finalize).

        MemorySaver checkpointer: thread_id = conversation_id, 支持多轮追问
        (ADR-0025)。单租户内存版足够; 需要持久化时换 SQLiteSaver。
        """
        from langgraph.checkpoint.memory import MemorySaver
        from langgraph.graph import END, START, StateGraph

        builder = StateGraph(RoundtableState)
        builder.add_node("supervisor", self._node_supervisor)
        builder.add_node("dispatch_round1", self._node_dispatch_round1)
        for key in self.WORKER_KEYS:
            builder.add_node(f"worker_{key}", self._node_worker(key))
        builder.add_node("collect_round1", self._node_collect_round1)
        builder.add_node("moderator_questions", self._node_moderator_questions)
        builder.add_node("dispatch_round2", self._node_dispatch_round2)
        for key in self.WORKER_KEYS:
            builder.add_node(f"round2_{key}", self._node_round2(key))
        builder.add_node("collect_round2", self._node_collect_round2)
        builder.add_node("moderator_finalize", self._node_moderator_finalize)

        builder.add_edge(START, "supervisor")
        builder.add_edge("supervisor", "dispatch_round1")
        builder.add_conditional_edges(
            "dispatch_round1",
            self._fanout_round1,
            {
                **{f"worker_{k}": f"worker_{k}" for k in self.WORKER_KEYS},
                "out_of_scope": END,
            },
        )
        for key in self.WORKER_KEYS:
            builder.add_edge(f"worker_{key}", "collect_round1")
        builder.add_edge("collect_round1", "moderator_questions")
        builder.add_edge("moderator_questions", "dispatch_round2")
        builder.add_conditional_edges(
            "dispatch_round2",
            self._fanout_round2,
            {f"round2_{k}": f"round2_{k}" for k in self.WORKER_KEYS},
        )
        for key in self.WORKER_KEYS:
            builder.add_edge(f"round2_{key}", "collect_round2")
        builder.add_edge("collect_round2", "moderator_finalize")
        builder.add_edge("moderator_finalize", END)
        return builder.compile(checkpointer=MemorySaver())

    # ── Supervisor (主 Agent 路由) ────────────────────────────────────
    def _node_supervisor(self, state: RoundtableState) -> dict[str, Any]:
        """主 Agent (System Agent): 分析问题 → 决定派发哪些 worker."""
        from langgraph.config import get_stream_writer

        from .schemas import SupervisorRouteDecision

        writer = get_stream_writer()
        question = str(state.get("question") or "")
        history = state.get("conversation_history") or []
        decision: dict[str, Any] = {
            "intent": "full_analysis",
            "workers": list(self.WORKER_KEYS),
            "mode": "full_analysis",
        }
        try:
            llm = self._build_llm()
            sys_msg = (
                "你是钱盾·圆桌的编排主 Agent (System Agent)。你的职责是分析用户"
                "问题、决定派发哪些分析 worker, **不做投资决策**。\n"
                "可用 worker 与视角:\n"
                "- market: 市场情绪/资金面/板块轮动\n"
                "- event: 新闻/政策/事件催化\n"
                "- analysis: ETF 技术面/因子/动量\n"
                "- risk: 风控否决 (流动性/溢价/停牌)\n"
                "路由规则:\n"
                "1. 综合类问题 (今日市场热点/哪些板块强/选 ETF) → workers 全 4 个, mode=full_analysis\n"
                "2. 单 ETF/技术面问题 → analysis + risk\n"
                "3. 政策/新闻类 → event (+ market)\n"
                "4. 追问 (有历史对话) → 只派与追问相关的 worker, mode=followup\n"
                "5. 不确定 → 全派 (mode=full_analysis)\n"
                "6. 明显与量化/股票/投资/市场完全无关的问题 (闲聊/编程/天气/写作/"
                "生活等) → intent=out_of_scope, workers=[] — 不要派任何 worker, "
                "系统将回答'本助手只负责回应量化相关的知识'\n"
                "7. 只问市场情绪/资金/板块强弱 (无事件、无具体 ETF、无推荐诉求) "
                "→ workers=[market], mode=info_only\n"
                "8. 只问新闻/政策/事件催化 (不涉技术面、不选 ETF) → workers=[event], "
                "mode=info_only\n"
                "9. 纯信息类一律 mode=info_only (Moderator 不产出推荐)；可能产出"
                "推荐/评级/值得买/持有建议 → mode=full_analysis, workers 必含 risk "
                "(风控角色不可缺, 系统会自动补回)"
            )
            user_msg = f"用户问题: {question}"
            # 2026-08-12 (NL2DSL): 把用户筛选条件带给 supervisor, 让它能区分
            # "筛选条件类问题" (如资金流入但没涨) 与一般热点扫描, 派发更有针对性。
            _nl2dsl = getattr(self, "_nl2dsl", None) or {}
            _filters = _nl2dsl.get("filters") or []
            if _filters:
                _conds = "; ".join(
                    f"{f.get('domain')} {f.get('operator')} {f.get('value')}"
                    for f in _filters
                    if isinstance(f, dict)
                )
                user_msg += (
                    f"\n\n用户筛选条件 (NL2DSL 语义理解): {_conds}\n"
                    "路由提示: 这是筛选/条件类问题 (要找符合特定条件的板块), "
                    "优先派与条件数据域相关的 worker; 若条件涉及资金/情绪 → market "
                    "必派, 涉及事件/新闻 → event 必派, 涉及 ETF 技术面 → analysis 必派。"
                )
            if history:
                user_msg += f"\n\n历史对话摘要 (前一轮结论, 供追问参考):\n{history}"
            decision_obj = llm.chat(
                [
                    {"role": "system", "content": sys_msg},
                    {"role": "user", "content": user_msg},
                ],
                response_format=SupervisorRouteDecision,
            )
            if decision_obj is not None:
                decision = decision_obj.model_dump()
        except Exception as exc:  # noqa: BLE001 — 路由失败降级全派
            logger.warning("supervisor LLM route failed (%s); fallback to all", exc)
            decision = {
                "intent": "full_analysis",
                "workers": list(self.WORKER_KEYS),
                "mode": "full_analysis",
            }
        # 审计 P1-2 (2026-08-10, 用户确认): 决策模式必含 risk — 路由按
        # "决策/信息"两模式切, risk 补回是确定性逻辑 (langgraph-supervisor 的
        # post-model hook 思路)。
        decision = _ensure_risk_present(decision)
        _scope = str(decision.get("intent") or "").lower()
        _protected_quant_scope = _is_out_of_scope_protected(question)
        _raw_workers = decision.get("workers")
        if isinstance(_raw_workers, list):
            _event_workers = [w for w in _raw_workers if w in self.WORKER_KEYS]
        else:
            _event_workers = list(self.WORKER_KEYS)
        if not _event_workers and not (
            _scope == "out_of_scope" and not _protected_quant_scope
        ):
            _event_workers = list(self.WORKER_KEYS)
        writer(
            (
                "supervisor_decision",
                {
                    "intent": decision.get("intent", "full_analysis"),
                    "workers": _event_workers,
                    "mode": decision.get("mode", "full_analysis"),
                },
            )
        )
        # 2026-08-10 (审计 P1-2): RouteDecisionRecord — 把路由决策落 raw_messages,
        # 供 _parse_output 做 info_only 确定性强制 (关推荐通道) 与审计回看。
        _route_record = {
            "type": "RouteDecisionRecord",
            "source": "System_Agent",
            "intent": str(decision.get("intent") or ""),
            "workers": _event_workers,
            "mode": str(decision.get("mode") or ""),
        }
        # 2026-08-09 (System Agent 拒答): 非量化问题 → 直接 emit System 拒答,
        # 图在 dispatch_round1 短路到 END, 不派任何 worker/Moderator。
        # 2026-08-13 (q9 e2e): LLM 路由不稳定 — "分析一下 2026-08-05 的板块
        # 轮动情况" 被误判 out_of_scope (qwen 对无强量化词句式的误判)。
        # 加关键词保护: 问题含板块/轮动/ETF/行情/涨幅/热点等量化词时, 即使
        # LLM 判 out_of_scope 也强制全派 (拒答只能用于真正无关话题)。
        if _scope == "out_of_scope" and not _protected_quant_scope:
            _agent = "System_Agent"
            _ts = _now_iso()
            writer(("speaking", {"agent": _agent}))
            writer(
                (
                    "speak",
                    {
                        "agent": _agent,
                        "text": OUT_OF_SCOPE_REPLY,
                        "call_id": "",
                        "model": "",
                        "ts": _ts,
                        "token_usage": {},
                        "machine_json": False,
                    },
                )
            )
            return {
                "route_decision": decision,
                "raw_messages": [
                    {
                        "type": "TextMessage",
                        "source": _agent,
                        "ts": _ts,
                        "model": "",
                        "latency_ms": 0,
                        "content": OUT_OF_SCOPE_REPLY,
                        "call_id": "",
                        "token_usage": {},
                        "input_turn_ids": [],
                    },
                    _route_record,
                ],
            }
        return {"route_decision": decision, "raw_messages": [_route_record]}

    def _select_workers(self, state: RoundtableState) -> list[str]:
        """Route workers (supervisor 决策, 兜底全派)."""
        decision = state.get("route_decision") or {}
        workers = list(decision.get("workers") or [])
        valid = tuple(w for w in workers if w in self.WORKER_KEYS)
        return list(valid) or list(self.WORKER_KEYS)

    def _worker_send_base(self, state: RoundtableState) -> dict[str, Any]:
        """Send payload 携带 worker 节点需要的数据 (LangGraph Send 不继承父 state)."""
        return {
            "question": str(state.get("question") or ""),
            "trade_date": str(state.get("trade_date") or ""),
            "top_sectors": list(state.get("top_sectors") or []),
            "gainers": list(state.get("gainers") or []),
            "etf_pool": list(state.get("etf_pool") or []),
            "reports": dict(state.get("reports") or {}),
            # 2026-08-13: 跨轮工具记忆 — Round 2 读 Round 1 已查数据, 不重复调工具
            "tool_memory": dict(state.get("tool_memory") or {}),
        }

    def _fanout_round1(self, state: RoundtableState):
        # 2026-08-09 (System Agent 拒答): 非量化问题 → 单路径短路到 END。
        # 2026-08-13: 含量化关键词时保护 (LLM 误判 out_of_scope 不短路)。
        decision = state.get("route_decision") or {}
        _scope = str(decision.get("intent") or "").lower()
        if _scope == "out_of_scope" and not _is_out_of_scope_protected(
            str(state.get("question") or "")
        ):
            return "out_of_scope"
        from langgraph.types import Send

        base = self._worker_send_base(state)
        return [
            Send(f"worker_{k}", {**base, "worker": k})
            for k in self._select_workers(state)
        ]

    def _fanout_round2(self, state: RoundtableState):
        from langgraph.types import Send

        base = self._worker_send_base(state)
        base.update({"moderator_questions": state.get("moderator_questions") or ""})
        return [
            Send(f"round2_{k}", {**base, "worker": k})
            for k in self._select_workers(state)
        ]

    @staticmethod
    def _node_dispatch_round1(state: RoundtableState) -> dict[str, Any]:
        return {}

    @staticmethod
    def _node_dispatch_round2(state: RoundtableState) -> dict[str, Any]:
        return {}

    # ── Worker 节点 (round1 并行) ─────────────────────────────────────

    def _node_collect_round1(self, state: RoundtableState) -> dict[str, Any]:
        """合并 round1 报告; ADR-0011 NEUTRAL 强制路径标记."""
        stances = state.get("stances") or {}
        data_status = state.get("data_status") or {}
        force_neutral = any(
            str(stances.get(k) or "").lower() == "neutral"
            and str(data_status.get(k) or "").lower() == "insufficient"
            for k in self.WORKER_KEYS
        )
        return {"force_neutral": force_neutral}

    def _node_moderator_questions(self, state: RoundtableState) -> dict[str, Any]:
        agent_name = "Auditor_Agent"
        if not (state.get("reports") or {}):
            return {"moderator_questions": ""}
        system_message, user_message = self._moderator_questions_prompt(state)
        raw_msgs: list[dict[str, Any]] = []
        content, _thought, _usage, _model = self._stream_llm_for_agent(
            agent_name, system_message, user_message, raw_msgs, max_tokens=4096
        )
        return {"moderator_questions": content, "raw_messages": raw_msgs}

    def _node_round2(self, key: str):
        def _run(state: RoundtableState) -> dict[str, Any]:
            agent_name = self._worker_agent_name(key)
            system_message, user_message = self._round2_prompt(key, state)
            raw_msgs: list[dict[str, Any]] = []
            content, _thought, _usage, _model = self._stream_llm_for_agent(
                agent_name,
                system_message,
                user_message,
                raw_msgs,
                max_tokens=self._worker_max_tokens(key),
            )
            return {"round2": {key: content}, "raw_messages": raw_msgs}

        return _run

    @staticmethod
    def _node_collect_round2(state: RoundtableState) -> dict[str, Any]:
        return {}

    def _collect_evidence_sources(self, state: RoundtableState) -> str:
        """确定性证据源 = 工具真实返回 + 注入 worker 的确定性 context 视图.

        注意: 不含 worker 报告 (报告是 LLM 输出, 本身可能幻觉 — 不能当证据)。
        供证据门禁 (_strip_unevidenced_claims) 判定声明是否有依据。
        """
        parts: list[str] = []
        tm = state.get("tool_memory") or {}
        for _records in tm.values():
            for _rec in _records or []:
                parts.extend(str(r) for r in (_rec.get("results") or []))
        try:
            specs = self._worker_specs_from_state(state)
            for _spec in specs.values():
                if isinstance(_spec, dict) and _spec.get("view"):
                    parts.append(str(_spec["view"]))
        except Exception:  # noqa: BLE001 - 证据源构建失败不影响主流程
            pass
        return "\n".join(parts)

    def _node_moderator_finalize(self, state: RoundtableState) -> dict[str, Any]:
        agent_name = "Auditor_Agent"
        system_message, user_message = self._moderator_finalize_prompt(state)
        raw_msgs: list[dict[str, Any]] = []
        # 1) 长报告 (流式, 人读): 只写报告正文 (引用 4 agent 数字 + ev ID),
        #    不输出 JSON — JSON 由结构化通道单独负责。
        content, _thought, usage, model = self._stream_llm_for_agent(
            agent_name, system_message, user_message, raw_msgs, max_tokens=8192
        )
        # 2) 结构化终裁 JSON (机读): response_format 约束 (2026-08-08, 业界
        #    structured outputs 标准) — 此前长报告 + 自由 JSON 导致 Moderator
        #    省略 summary/verdict, 解析兜底链越写越长 (balanced brace / keyword
        #    anchor / Markdown 提取 / 缺字段补值), 治标不治本。
        structured_text = self._call_structured_moderator_verdict(
            system_message, user_message, raw_msgs, usage, model
        )
        final = self._parse_final_decision(structured_text, state, raw_msgs)
        # 2026-08-10 (e2e): 结构化终裁降级兜底 — 把降级 JSON 落 raw_msgs
        # (Auditor TextMessage), 供 _parse_output 的 _extract_auditor_payload 读取。
        if final.get("_degraded"):
            _clean = {k: v for k, v in final.items() if not k.startswith("_")}
            raw_msgs.append(
                {
                    "type": "TextMessage",
                    "source": agent_name,
                    "ts": _now_iso(),
                    "model": model,
                    "latency_ms": 0,
                    "content": json.dumps(_clean, ensure_ascii=False),
                    "call_id": "",
                    "token_usage": usage,
                    "input_turn_ids": [],
                }
            )
            logger.warning(
                "moderator final JSON degraded to report-text extraction (%s)",
                _clean.get("final_decision"),
            )
        # 3) 证据门禁 (审计 P0-2, 2026-08-10): 无工具证据的精确声明
        #    (PDF 页码/sha256/回测胜率/权重/孤儿数字) 从终裁剥离 + 记 violation。
        _evidence_src = self._collect_evidence_sources(state)
        _final_clean, _violations = _strip_unevidenced_claims_from_dict(
            dict(final), evidence_sources=_evidence_src
        )
        _content_clean, _v2 = _strip_unevidenced_claims(
            content, evidence_sources=_evidence_src
        )
        _violations += _v2
        if _violations:
            from langgraph.config import get_stream_writer

            writer = get_stream_writer()
            # 同步修正 raw_messages 里 Auditor 长报告文本 (审计轨迹干净)
            for _rec in reversed(raw_msgs):
                if (
                    isinstance(_rec, dict)
                    and _rec.get("source") == agent_name
                    and _rec.get("content")
                ):
                    _rec["content"] = _content_clean
                    break
            raw_msgs.append(
                {
                    "type": "EvidenceGateRecord",
                    "source": agent_name,
                    "violations": _violations,
                }
            )
            writer(("evidence_gate", {"agent": agent_name, "violations": _violations}))
        # 2026-08-10 (e2e 修复): 无论结构化/降级路径, 确保 raw_msgs 最后一条
        # Auditor TextMessage 是**规范终裁 JSON** — _parse_output 的
        # _extract_auditor_payload 从原始消息提取, free-text 降级时提取偶发失败
        # (实测 moderator_json_missing: 结构化 JSON 完整生成但 raw_msgs 是散文)。
        _clean_final = {k: v for k, v in _final_clean.items() if not k.startswith("_")}
        _final_json_text = json.dumps(_clean_final, ensure_ascii=False)
        _replaced = False
        for _rec in reversed(raw_msgs):
            if (
                isinstance(_rec, dict)
                and _rec.get("source") == agent_name
                and _rec.get("type") == "TextMessage"
            ):
                _rec["content"] = _final_json_text
                _replaced = True
                break
        if not _replaced:
            raw_msgs.append(
                {
                    "type": "TextMessage",
                    "source": agent_name,
                    "ts": _now_iso(),
                    "model": model,
                    "latency_ms": 0,
                    "content": _final_json_text,
                    "call_id": "",
                    "token_usage": usage,
                    "input_turn_ids": [],
                }
            )
        return {"final_decision": _final_clean, "raw_messages": raw_msgs}

    def _call_structured_moderator_verdict(
        self,
        system_message: str,
        user_message: str,
        raw_msgs: list[dict[str, Any]],
        usage: dict[str, int],
        model: str,
    ) -> str:
        """结构化终裁 JSON 调用 (LLMClient.chat + response_format).

        用 Pydantic schema 约束 Moderator 终裁 JSON (summary/verdict/
        final_decision/pressure/etf_recommendations 全字段必填), 从源头消灭
        格式漂移; 无有效 JSON 时按 ADR-0019 fail-fast。
        """
        from langgraph.config import get_stream_writer

        from .schemas import ModeratorFinalVerdict

        writer = get_stream_writer()
        llm = self._build_llm()
        messages = [
            {"role": "system", "content": system_message},
            {
                "role": "user",
                "content": user_message
                + "\n\n(结构化通道: 只输出机读 JSON, 严格符合 schema, "
                "不要 Markdown 围栏, 不要任何前后文字)",
            },
        ]
        writer(("speaking", {"agent": "Auditor_Agent"}))
        # 2026-08-10 (e2e): MiniMax-M3 结构化输出偶发截断 (Unterminated string) —
        # 重试 1 次再降级自由文本, 降低整轮失败概率。
        obj = None
        for _attempt in range(2):
            try:
                obj = llm.chat(
                    messages, response_format=ModeratorFinalVerdict, max_tokens=2048
                )
                break
            except Exception as exc:  # noqa: BLE001 - 重试后仍失败才降级
                logger.warning(
                    "structured moderator verdict attempt %d failed (%s)",
                    _attempt + 1,
                    type(exc).__name__,
                )
        if obj is None:
            try:
                text = str(llm.chat(messages, max_tokens=2048))
            except Exception:
                text = "{}"
        else:
            if hasattr(obj, "model_dump"):
                text = json.dumps(obj.model_dump(mode="json"), ensure_ascii=False)
            else:
                text = str(obj)
        ts = _now_iso()
        writer(
            (
                "speak",
                {
                    "agent": "Auditor_Agent",
                    "text": text,
                    "call_id": "",
                    "model": model,
                    "ts": ts,
                    "token_usage": usage,
                    # 2026-08-08: 结构化终裁 JSON (机读), 前端应跳过渲染
                    # (长报告已展示, 避免双通道出现两条终裁)。
                    "machine_json": True,
                },
            )
        )
        raw_msgs.append(
            {
                "type": "TextMessage",
                "source": "Auditor_Agent",
                "ts": ts,
                "model": model,
                "latency_ms": 0,
                "content": text,
                "call_id": "",
                "token_usage": usage,
                "input_turn_ids": [],
            }
        )
        return text

    # ── 子类契约: worker prompt / 元数据提取 ──────────────────────────
    def _worker_agent_name(self, key: str) -> str:
        """Return the SSE agent name for a worker key."""
        raise NotImplementedError

    def _worker_max_tokens(self, key: str) -> int:
        return 4096

    def _worker_prompt(self, key: str, state: RoundtableState) -> tuple[str, str]:
        """Return (system_message, user_message) for a round1 worker."""
        raise NotImplementedError

    def _round2_prompt(self, key: str, state: RoundtableState) -> tuple[str, str]:
        """Return (system_message, user_message) for a round2 worker."""
        raise NotImplementedError

    def _moderator_questions_prompt(self, state: RoundtableState) -> tuple[str, str]:
        """Return (system_message, user_message) for Moderator 提问."""
        raise NotImplementedError

    def _moderator_finalize_prompt(self, state: RoundtableState) -> tuple[str, str]:
        """Return (system_message, user_message) for Moderator 终裁."""
        raise NotImplementedError

    def _parse_final_decision(
        self,
        content: str,
        state: RoundtableState,
        raw_messages: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """解析 Moderator 终裁 JSON; ADR-0011 NEUTRAL 强制覆盖; 失败抛错."""
        from .schemas import ModeratorFinalVerdict

        payload: dict[str, Any] = {}
        # 2026-08-10 (e2e): 先剥全部 think 块 — MiniMax CoT 可能混在报告中间/结尾
        content = _strip_think_blocks(content)
        for candidate in _extract_balanced_json(_strip_markdown_code_fence(content)):
            try:
                obj = json.loads(candidate)
                if isinstance(obj, dict) and obj.get("final_decision"):
                    payload = obj
                    break
            except json.JSONDecodeError:
                continue
        missing: list[str] = []
        final_decision = str(payload.get("final_decision") or "").strip().upper()
        pressure = str(payload.get("pressure") or "").strip().lower()
        recs = payload.get("etf_recommendations")
        if not payload:
            missing.append("Auditor_Agent JSON object")
        if final_decision not in {"RECOMMEND", "WATCH", "REJECT"}:
            missing.append("final_decision(RECOMMEND|WATCH|REJECT)")
        if pressure not in {"upgrade", "neutral", "downgrade"}:
            missing.append("pressure(upgrade|neutral|downgrade)")
        if not isinstance(recs, list):
            missing.append("etf_recommendations(list)")
        if missing:
            raise RoundtableRunError(
                "Auditor final JSON missing or invalid; missing/invalid fields: "
                + ", ".join(missing),
                error_code="moderator_json_missing",
                raw_messages=raw_messages,
            )
        # ADR-0011: NEUTRAL 强制 — round1 任一 worker stance=neutral 且
        # data_status=insufficient → final_decision 强制 WATCH + pressure=neutral。
        if bool(state.get("force_neutral")):
            final_decision = "WATCH"
            pressure = "neutral"
            payload["final_decision"] = "WATCH"
            payload["pressure"] = "neutral"
            # 同步改写 Auditor 的 speak 记录, 保证 _parse_output / 前端
            # verdict 卡拿到的是强制后的裁定 (而不是 Moderator 原始输出)。
            for rec in reversed(raw_messages or []):
                if rec.get("source") == "Auditor_Agent":
                    rec["content"] = json.dumps(payload, ensure_ascii=False)
                    break
        try:
            verdict = ModeratorFinalVerdict.model_validate(payload)
            return verdict.model_dump(mode="json")
        except Exception as exc:
            # 2026-08-08 长报告模式兜底: LLM 先写完整报告再附 JSON 时, 可能
            # 省略 summary/verdict (内容已在报告正文)。用 content 里剥离 JSON
            # 后的报告正文补默认值, 而不是直接抛 moderator_parse_error。
            if "summary" not in payload or "verdict" not in payload:
                report = re.sub(r"```json[\s\S]*?```", "", content or "").strip()
                if not report or report.startswith("{"):
                    report = (content or "")[:400]
                payload.setdefault("summary", report[:60] or "裁定见上方报告")
                payload.setdefault("verdict", report[:200] or "不构成交易建议")
                try:
                    verdict = ModeratorFinalVerdict.model_validate(payload)
                    return verdict.model_dump(mode="json")
                except Exception as exc2:
                    raise RoundtableRunError(
                        reason=f"moderator_parse_error: {type(exc2).__name__}: {exc2}",
                        error_code="moderator_parse_error",
                        raw_messages=raw_messages,
                    ) from exc2
            raise RoundtableRunError(
                reason=f"moderator_parse_error: {type(exc).__name__}: {exc}",
                error_code="moderator_parse_error",
                raw_messages=raw_messages,
            ) from exc

    def _parse_output_or_raise(self, raw_messages, *, reason_prefix: str, **kwargs):
        """Parse output; on failure raise :class:`RoundtableRunError` (red line 2).

        ADR-0019: 解析失败不再返回 fallback result, 直接抛异常 — 调用方
        (console SSE) 捕获后 yield error 事件.
        """
        try:
            result = self._parse_output(raw_messages, **kwargs)
            # ADR-0018/0023: 结构化终止标记 — LangGraph 收敛 = moderator_final.
            if hasattr(result, "termination_kind") and not result.termination_kind:
                result.termination_kind = (
                    "moderator_final"
                    if reason_prefix == "graphflow"
                    else f"{reason_prefix}_ok"
                )
            return result
        except Exception as exc:
            logger.error("Moderator parse failed: %s", exc)
            raise RoundtableRunError(
                reason=f"moderator_parse_error: {type(exc).__name__}: {exc}",
                error_code="moderator_parse_error",
                raw_messages=raw_messages,
            ) from exc

    def _node_worker(self, key: str):
        def _run(state: RoundtableState) -> dict[str, Any]:
            agent_name = self._worker_agent_name(key)
            system_message, user_message = self._worker_prompt(key, state)
            raw_msgs: list[dict[str, Any]] = []
            tools_schema = (
                self._worker_tools_schema(key) if self._tools_enabled() else None
            )
            try:
                content = ""
                tool_calls: list[dict[str, Any]] = []
                tool_results_text: str = ""
                # 2026-08-13: worker 跨轮工具记忆 — 本轮工具结果存 memory,
                # Round 2 追问时从记忆读, 不重复调工具 (提速 + 防幻觉)。
                tool_memory: list[dict[str, Any]] = []
                # 原生 function calling 循环 (ADR-0029): think(带 tools) →
                # LLM 原生返回 tool_calls → 白名单执行 → **文本回注** (工具
                # 结果拼进 user 消息, 不依赖 role=tool 协议 — MiniMax 2013
                # 不兼容 assistant tool_calls 回注) → 再 think。
                # 最多 think + 2 轮工具, 防止模型无限调工具。
                for _round in range(3):
                    _user = (
                        user_message
                        + "\n\n【工具返回 (白名单确定性执行, 请据此修正报告)】\n"
                        + tool_results_text
                        if tool_results_text
                        else user_message
                    )
                    content, _t, _u, _m = self._stream_llm_for_agent(
                        agent_name,
                        system_message,
                        _user,
                        raw_msgs,
                        max_tokens=self._worker_max_tokens(key),
                        tools=tools_schema,
                        tool_calls_out=tool_calls,
                    )
                    if not tool_calls:
                        break
                    results = self._execute_native_tool_calls(
                        key, agent_name, tool_calls, raw_msgs
                    )
                    tool_results_text = "\n".join(
                        f"[{tc.get('name')}] {r}" for tc, r in zip(tool_calls, results)
                    )
                    tool_memory.append(
                        {
                            "calls": [
                                {
                                    "name": tc.get("name") or "",
                                    "arguments": (tc.get("arguments") or "")[:500],
                                }
                                for tc in tool_calls
                            ],
                            "results": [str(r)[:1200] for r in results],
                        }
                    )
                    tool_calls = []
                # 2026-08-10 (fix): ADR-0029 工具循环 range(3) 可能被工具调用
                # 耗尽 (Event 强制前置 search_news/web_search 工具需求最大) —
                # 最后一轮 LLM 只返回 tool_calls 无正文, 或正文为空 → 最终报告
                # 从未发出: 前端 Event 卡停在中间态 ("表格生成中…" / "没发言完"),
                # reports[key] 缺失 → Moderator 视为未派发。
                # 追加「强制总结轮」: 不带 tools, 强制输出最终完整报告。
                if not content.strip() or tool_calls:
                    _final_user = (
                        (tool_results_text or user_message)
                        + "\n\n【工具核实已完成。现在请输出最终完整报告: 按 report_template "
                        "输出 ## 结论 + 分析证据表 + 推荐/结论 + 触发条件 + 数据不足, "
                        "不要再调用任何工具, 不要输出 JSON 块以外的内容。】"
                    )
                    content, _t, _u, _m = self._stream_llm_for_agent(
                        agent_name,
                        system_message,
                        _final_user,
                        raw_msgs,
                        max_tokens=self._worker_max_tokens(key),
                    )
                    tool_calls = []

            except Exception as exc:
                raise RoundtableRunError(
                    reason=f"worker_{key}_error: {type(exc).__name__}: {exc}",
                    error_code=f"worker_{key}_error",
                    raw_messages=list(state.get("raw_messages") or []),
                ) from exc
            # 2026-08-10 (fix): ADR-0029 工具循环最后一轮 LLM 可能只返回
            # tool_calls 无正文 (think→tool_calls→执行→再 think), content 被
            # 最后一次空正文覆盖 → reports[key]="" → Moderator 视为该 worker
            # 未派发 (缺报告不提问, 圆桌漏一个席位, 且前端轮次推进受扰)。
            # 保留最后一次非空正文 (raw_msgs 只记录非空 speak)。
            if not content.strip():
                for _rec in reversed(raw_msgs):
                    if (
                        isinstance(_rec, dict)
                        and _rec.get("source") == agent_name
                        and _rec.get("content")
                    ):
                        content = str(_rec["content"])
                        break
            stance, data_status = self._extract_worker_meta(content)
            if stance:
                logger.info(
                    "worker %s stance=%s data_status=%s", key, stance, data_status
                )
            # 2026-08-10 (审计 P1-3): 真实统计落 raw_messages —
            # 1) 最后一条 worker TextMessage 带 data_status;
            # 2) 有工具调用时追加 ToolCallRecord (工具名列表), 供 _parse_output
            #    汇总 tool_calls_total / data_status 进 result, console 不再估算。
            for _rec in reversed(raw_msgs):
                if isinstance(_rec, dict) and _rec.get("source") == agent_name:
                    _rec["data_status"] = data_status
                    break
            tool_count = sum(len(tm.get("calls") or []) for tm in tool_memory)
            if tool_count:
                raw_msgs.append(
                    {
                        "type": "ToolCallRecord",
                        "source": agent_name,
                        "tool_calls": [
                            c.get("name") or ""
                            for tm in tool_memory
                            for c in (tm.get("calls") or [])
                        ],
                    }
                )
            return {
                "reports": {key: content},
                "stances": {key: stance},
                "data_status": {key: data_status},
                "tool_memory": {key: tool_memory},
                "raw_messages": raw_msgs,
            }

        return _run

    # ── 原生 function calling (ADR-0029) ──────────────────────────────
    @staticmethod
    def _tools_enabled() -> bool:
        """ATA_ROUNDTABLE_TOOLS 默认开 (原生工具); "0" 关闭."""
        import os as _os

        return str(
            _os.environ.get("ATA_ROUNDTABLE_TOOLS", "1")
        ).strip().lower() not in {"0", "false", "no", "off"}

    @staticmethod
    def _filter_tool_args(fn: Any, args: dict[str, Any]) -> dict[str, Any]:
        """只传函数签名接受的参数 (LLM 可能多传)."""
        import inspect

        try:
            sig = inspect.signature(fn)
            names = set(sig.parameters)
        except (TypeError, ValueError):
            return dict(args)
        return {k: v for k, v in (args or {}).items() if k in names}

    def _worker_tools_schema(self, key: str) -> list[dict[str, Any]]:
        """白名单工具 → OpenAI tools schema (原生 function calling)."""
        import inspect

        from ..tool_nodes.registry import get_agent_tools

        schemas: list[dict[str, Any]] = []
        for fn in get_agent_tools(key):
            doc = str(getattr(fn, "__doc__", "") or "").split("\n")[0][:120]
            properties: dict[str, Any] = {}
            required: list[str] = []
            try:
                sig = inspect.signature(fn)
                for name, param in sig.parameters.items():
                    if name in ("self", "cls"):
                        continue
                    properties[name] = {"type": "string"}
                    if param.default is inspect.Parameter.empty:
                        required.append(name)
            except (TypeError, ValueError):
                pass
            schemas.append(
                {
                    "type": "function",
                    "function": {
                        "name": fn.__name__,
                        "description": doc or fn.__name__,
                        "parameters": {
                            "type": "object",
                            "properties": properties,
                            "required": required,
                            "additionalProperties": False,
                        },
                    },
                }
            )
        return schemas

    def _execute_native_tool_calls(
        self,
        key: str,
        agent_name: str,
        tool_calls: list[dict[str, Any]],
        raw_msgs: list[dict[str, Any]],
    ) -> list[str]:
        """执行 LLM 原生 tool_calls (白名单); 发 tool_call 事件; 返回结果文本列表."""
        from langgraph.config import get_stream_writer

        from ..tool_nodes.registry import get_agent_tools

        tools = get_agent_tools(key)
        by_name = {f.__name__: f for f in tools}
        writer = get_stream_writer()
        results: list[str] = []
        for tc in tool_calls[:3]:
            name = str(tc.get("name") or "")
            fn = by_name.get(name)
            writer(
                (
                    "tool_call",
                    {"agent": agent_name, "calls": [{"tool": name, "status": "call"}]},
                )
            )
            if fn is None:
                results.append(f"[{name}] 不在白名单, 拒绝")
                writer(
                    (
                        "tool_call",
                        {
                            "agent": agent_name,
                            "calls": [{"tool": name, "status": "error"}],
                        },
                    )
                )
                continue
            status = "error"
            try:
                raw_args = tc.get("arguments") or "{}"
                args = json.loads(raw_args) if raw_args.strip() else {}
                if not isinstance(args, dict):
                    args = {}
                out = fn(**self._filter_tool_args(fn, args))
                results.append(json.dumps(out, ensure_ascii=False, default=str)[:800])
                status = "ok"
                writer(
                    (
                        "tool_call",
                        {
                            "agent": agent_name,
                            "calls": [{"tool": name, "status": "ok"}],
                        },
                    )
                )
            except Exception as exc:  # noqa: BLE001 — 工具失败回注, 不阻断 worker
                results.append(f"[{name}] 执行失败: {exc}")
                writer(
                    (
                        "tool_call",
                        {
                            "agent": agent_name,
                            "calls": [{"tool": name, "status": "error"}],
                        },
                    )
                )
            raw_msgs.append(
                {
                    "type": "tool_call",
                    "source": agent_name,
                    "tool_calls": [
                        {
                            "name": name,
                            "arguments": tc.get("arguments") or "{}",
                            "status": status,
                        }
                    ],
                }
            )
        logger.info("worker %s native tool round: %d calls", key, len(tool_calls))
        return results

    def _worker_agent_name(self, key: str) -> str:
        """Return the SSE agent name for a worker key."""
        raise NotImplementedError

    def _worker_max_tokens(self, key: str) -> int:
        return 4096

    def _worker_prompt(self, key: str, state: RoundtableState) -> tuple[str, str]:
        """Return (system_message, user_message) for a round1 worker."""
        raise NotImplementedError

    def _round2_prompt(self, key: str, state: RoundtableState) -> tuple[str, str]:
        """Return (system_message, user_message) for a round2 worker."""
        raise NotImplementedError

    def _moderator_questions_prompt(self, state: RoundtableState) -> tuple[str, str]:
        """Return (system_message, user_message) for Moderator 提问."""
        raise NotImplementedError

    def _moderator_finalize_prompt(self, state: RoundtableState) -> tuple[str, str]:
        """Return (system_message, user_message) for Moderator 终裁."""
        raise NotImplementedError

    def _stream_llm_for_agent(
        self,
        agent_name: str,
        system_message: str,
        user_message: str,
        raw_msgs: list[dict[str, Any]],
        *,
        max_tokens: int = 4096,
        tools: list[dict[str, Any]] | None = None,
        assistant_reply: str | None = None,
        assistant_tool_calls: list[dict[str, Any]] | None = None,
        tool_results: list[dict[str, Any]] | None = None,
        tool_calls_out: list[dict[str, Any]] | None = None,
    ) -> tuple[str, str, dict[str, int], str]:
        """调 ``LLMClient.chat_stream``, 转发 speaking/token/thought/speak 事件.

        ADR-0029 原生 function calling:
        - ``tools``: OpenAI tools schema (传了 LLM 才能原生触发 tool_calls)
        - ``assistant_reply`` + ``assistant_tool_calls`` + ``tool_results``:
          工具回注轮, 拼 OpenAI 协议消息 (assistant 带 tool_calls + role=tool 结果)
        - ``tool_calls_out``: 收集 LLM 原生 tool_calls (name/arguments), 供执行

        Returns ``(content, thought, usage, model)``。失败原样抛出 (由节点
        包成 :class:`RoundtableRunError`)。
        """
        from langgraph.config import get_stream_writer

        writer = get_stream_writer()
        llm = self._build_llm()
        writer(("speaking", {"agent": agent_name}))
        if assistant_reply is not None and tool_results is not None:
            # OpenAI 工具回注协议: assistant 消息带 tool_calls + role=tool 结果
            messages = [
                {"role": "system", "content": system_message},
                {"role": "user", "content": user_message},
                {
                    "role": "assistant",
                    "content": assistant_reply or None,
                    "tool_calls": [
                        {
                            "id": tc.get("id") or f"call_{i}",
                            "type": "function",
                            "function": {
                                "name": tc.get("name") or "",
                                "arguments": tc.get("arguments") or "{}",
                            },
                        }
                        for i, tc in enumerate(assistant_tool_calls or [])
                    ],
                },
                *tool_results,
            ]
        else:
            messages = [
                {"role": "system", "content": system_message},
                {"role": "user", "content": user_message},
            ]
        texts: list[str] = []
        thoughts: list[str] = []
        usage: dict[str, int] = {}
        model = str(getattr(llm, "model", "") or "")
        try:
            gen = llm.chat_stream(messages, max_tokens=max_tokens, tools=tools)
            while True:
                try:
                    channel, chunk = next(gen)
                except StopIteration as exc:
                    summary = exc.value or {}
                    usage = summary.get("usage") or {}
                    model = summary.get("model") or model
                    if tool_calls_out is not None:
                        tool_calls_out.extend(summary.get("tool_calls") or [])
                    break
                if not chunk:
                    continue
                if channel == "thought":
                    thoughts.append(chunk)
                    writer(
                        ("thought", {"agent": agent_name, "text": chunk, "delta": True})
                    )
                elif channel == "tool_call":
                    # 原生 tool_call 事件已由 tool_calls_out 收集, 这里不重复
                    continue
                else:
                    texts.append(chunk)
                    writer(("token", {"agent": agent_name, "text": chunk}))
        except Exception:
            logger.error("LLM stream failed for %s", agent_name)
            raise
        content = "".join(texts)
        ts = _now_iso()
        if content.strip():
            # 2026-08-13 (probe): 工具轮次 LLM 可能只返回 tool_calls 无正文 →
            # 不发空 speak (前端会渲染空发言卡, 且 _number_rounds 误计轮次)。
            writer(
                (
                    "speak",
                    {
                        "agent": agent_name,
                        "text": content,
                        "call_id": "",
                        "model": model,
                        "ts": ts,
                        "token_usage": usage,
                    },
                )
            )
            raw_msgs.append(
                {
                    "type": "TextMessage",
                    "source": agent_name,
                    "ts": ts,
                    "model": model,
                    "latency_ms": 0,
                    "content": content,
                    "call_id": "",
                    "token_usage": usage,
                    "input_turn_ids": [],
                }
            )
        return content, "".join(thoughts), usage, model

    def _extract_worker_meta(self, content: str) -> tuple[str, str]:
        """从 worker 报告尾部 JSON 块提取 (stance, data_status)."""
        block = self._parse_agent_json_block(content)
        if not block:
            return "", "ok"
        stance = str(block.get("stance") or "").lower()
        # Risk 合法词汇 downgrade/veto 不得被静默置空 (2026-08-12 P1-1 修复)
        if stance not in {
            "support",
            "caution",
            "block",
            "neutral",
            "downgrade",
            "veto",
        }:
            stance = ""
        data_status = str(block.get("data_status") or "ok").lower()
        return stance, data_status

    def _number_rounds(
        self,
        raw_messages: list[dict[str, Any]],
        *,
        team_size: int = TEAM_SIZE,
    ) -> list[RoundtableDialogueTurn]:
        """Segment messages into rounds: ``team_size`` consecutive distinct
        agents = 1 round.

        Red line 4: the round counter is incremented whenever a speaker
        already seen in the current segment re-appears. This guarantees that
        the audit-trail ``round`` field matches the real AutoGen conversation
        rather than always reporting 1.
        """
        records: list[RoundtableDialogueTurn] = []
        if not raw_messages:
            return records
        current_round = 1
        recent: list[str] = []
        for msg in raw_messages:
            content = (
                _stringify(msg.get("content", "")).replace("TERMINATE", "").strip()
            )
            if not content:
                continue
            source = str(msg.get("source") or "")
            speaker = _speaker_label(source)
            if speaker in recent and len(recent) >= team_size:
                current_round += 1
                recent = []
            recent.append(speaker)
            records.append(
                RoundtableDialogueTurn(
                    round=current_round,
                    sector="batch",
                    speaker=speaker,  # type: ignore[arg-type]
                    message=content[:500],
                    references=[],
                )
            )
        return records

    def _round_history(
        self,
        dialogue_records: list[RoundtableDialogueTurn],
    ) -> list[dict[str, Any]]:
        grouped: dict[int, list[RoundtableDialogueTurn]] = {}
        for turn in dialogue_records:
            grouped.setdefault(turn.round, []).append(turn)
        return [
            {
                "round": round_number,
                "sector": turns[0].sector if turns else "batch",
                "turn_count": len(turns),
                "turns": [turn.model_dump(mode="json") for turn in turns],
            }
            for round_number, turns in sorted(grouped.items())
        ]

    @staticmethod
    def _parse_agent_json_block(content: str) -> dict[str, Any] | None:
        """Pull a trailing ``{...}`` JSON block out of a free-form message.

        Used for the per-agent stance JSON trailer (double-insurance against
        string-matching). We don't require Markdown fences; we scan all
        balanced JSON objects, prefer a dict carrying ``agent``/``stance``
        keys, and fall back to the outermost trailing object.
        """
        if not content:
            return None
        decoder = json.JSONDecoder()
        best: dict[str, Any] | None = None
        best_len = -1
        # 扫所有 "{" 起始位置: 优先 stance 块 (含 agent/stance 键, 跳过工具块);
        # 无 stance 块 → 回退到跨度最长 (最外层) 的 dict (2026-08-12 P0-1 修复).
        for start in (m.start() for m in re.finditer(r"\{", content)):
            try:
                obj, _end = decoder.raw_decode(content[start:])
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            if "agent" in obj or "stance" in obj:
                return obj
            if _end > best_len:
                best, best_len = obj, _end
        return best

    def _stance_from_json_block(self, content: str) -> str | None:
        block = self._parse_agent_json_block(content)
        if not block:
            return None
        stance = str(block.get("stance") or "").lower()
        if stance in {"support", "caution", "block"}:
            return stance
        return None

    def _extract_stance_with_llm(
        self,
        raw_messages: list[dict[str, Any]],
    ) -> dict[str, str]:
        """Cheap LLM-based stance re-extraction (double-check).

        Red line 3: never string-match alone. We invoke the configured
        ``LLMClient`` (or a mock) with a short JSON-only prompt and ask it
        to pick a stance for every speaker. Any disagreement with the JSON
        block primary stance is logged as a warning, and the **primary
        stance (JSON block) wins**. Tests can monkeypatch this method.
        """
        from ..llm.client import LLMClient

        # Build a compact transcript: one line per agent message.
        transcript_lines: list[str] = []
        for msg in raw_messages:
            source = _speaker_label(str(msg.get("source") or ""))
            content = (
                _stringify(msg.get("content", "")).replace("TERMINATE", "").strip()
            )
            if not content or source == "Moderator":
                continue
            transcript_lines.append(f"[{source}] {content[:240]}")
        transcript = "\n".join(transcript_lines) or "(empty)"

        prompt = (
            "对以下每个 agent 发言给出 stance (support|caution|block)。"
            '仅输出 JSON: {"Market": "...", "Event": "...", '
            '"Analysis": "...", "Risk": "..."}。\n'
            f"发言:\n{transcript}"
        )
        try:
            client = LLMClient()
            raw = client.chat(prompt)
        except Exception as exc:  # pragma: no cover - tests use a mock
            logger.debug("LLM stance extractor failed (%s); returning empty", exc)
            return {}

        match = re.search(r"\{[^{}]*\"Market\"[^{}]*\}", raw or "", flags=re.S)
        if not match:
            return {}
        try:
            obj = json.loads(match.group())
        except json.JSONDecodeError:
            return {}
        if not isinstance(obj, dict):
            return {}
        result: dict[str, str] = {}
        for agent in ("Market", "Event", "Analysis", "Risk"):
            stance = str(obj.get(agent) or "").lower()
            if stance in {"support", "caution", "block"}:
                result[agent] = stance
        return result

    def detect_stance_disagreements(
        self,
        raw_messages: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Compare JSON-block primary stances vs. LLM secondary stances.

        Returns a list of ``{agent, primary, secondary}`` disagreements.
        Per red-line 3 the primary (JSON block) wins, but the disagreement
        is appended to ``warnings`` so the audit trail records it.
        """
        primary_by_agent: dict[str, str] = {}
        for msg in raw_messages:
            source = _speaker_label(str(msg.get("source") or ""))
            if source == "Moderator":
                continue
            content = _stringify(msg.get("content", ""))
            stance = self._stance_from_json_block(content)
            if stance:
                primary_by_agent[source] = stance
        if not primary_by_agent:
            return []
        secondary = self._extract_stance_with_llm(raw_messages)
        disagreements: list[dict[str, Any]] = []
        for agent, primary in primary_by_agent.items():
            sec = secondary.get(agent)
            if sec and sec != primary:
                disagreements.append(
                    {
                        "agent": agent,
                        "primary": primary,
                        "secondary": sec,
                        "winner": primary,
                    }
                )
        return disagreements
