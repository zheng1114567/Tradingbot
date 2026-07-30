"""AutoGen-backed multi-agent roundtable for market hotspot + ETF recommendation.

This is a real AutoGen 4-agent + Auditor GroupChat (NOT a string-template fake):

* :class:`MarketHotspotAutogenRoundtable` 继承 :class:`BaseAutoGenRoundtable`,
  但只构造 4 个 specialist + Auditor (没有独立 Moderator, 由 Auditor 承担
  综合 + 收口的职责)。
* 数据上下文: top sectors 列表 + 涨幅榜 + ETF 候选 (每板块 1-2 只)。
* 真实 ``RoundRobinGroupChat`` 跑 1-2 轮 (默认 max_turns=8)。
* Auditor 在最后一轮必须输出结构化 JSON 块 (etf_recommendations 数组, 每项
  含 code/name/reason); 解析失败回退到全 ETF 候选。
* 输出 SSE 友好的 ``MarketHotspotRoundtableResult``, 包含
  ``etf_recommendations`` 字段供 web console 渲染卡片。
* 所有输出附带 ``"不构成交易建议"`` 免责声明; 圆桌只做研究, 不下单。
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from ..data_agent.etf_watchlist import (
    RoundtableAgentOutput,
    RoundtableDialogueTurn,
)
from .base_autogen_roundtable import (
    BaseAutoGenRoundtable,
    BaseRoundtableResult,
    RoundtableStatus,
    TEAM_SIZE,
    _speaker_label,
    _stringify,
)


# Speaker remap: market-hotspot uses "Auditor_Agent" (4th specialist, doubles
# as Moderator). ``RoundtableDialogueTurn.speaker`` is a Literal that only
# accepts the original 5 names, so we map "Auditor" → "Moderator" for the
# dialogue record (the agent_outputs keep the original "Auditor" label).
_SPEAKER_REMAP = {
    "Market_Agent": "Market",
    "Analysis_Agent": "Analysis",
    "Auditor_Agent": "Moderator",  # Auditor doubles as Moderator here
    "Risk_Agent": "Risk",
}

logger = logging.getLogger(__name__)


# Market hotspot uses 4 specialists (no separate Moderator) — the Auditor
# doubles as the final-synthesis role and emits the structured JSON.
MARKET_HOTSPOT_TEAM_SIZE = 4

# Public disclaimer embedded in the verdict text and in the SSE event payload.
DISCLAIMER = (
    "本结论仅为研究输出, 不构成交易建议; 系统不下单、不接券商接口。"
)


@dataclass
class ETFRecommendation:
    """A single ETF pick from the roundtable."""

    code: str = ""
    name: str = ""
    reason: str = ""
    sector: str = ""
    rank: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "reason": self.reason,
            "sector": self.sector,
            "rank": self.rank,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ETFRecommendation":
        return cls(
            code=str(data.get("code", "") or ""),
            name=str(data.get("name", "") or ""),
            reason=str(data.get("reason", "") or ""),
            sector=str(data.get("sector", "") or ""),
            rank=int(data.get("rank", 0) or 0),
        )


@dataclass
class MarketHotspotRoundtableResult(BaseRoundtableResult):
    """Market-hotspot AutoGen result envelope.

    Adds the ETF recommendation list to the standard base envelope. Web
    console reads ``etf_recommendations`` and emits a single SSE
    ``etf_recommendation`` event with the disclaimer attached.
    """

    provider: str = "autogen"
    mode: str = "market_hotspot_roundtable"
    trade_date: str = ""
    top_sectors: list[dict[str, Any]] = field(default_factory=list)
    gainers: list[dict[str, Any]] = field(default_factory=list)
    etf_pool: list[dict[str, Any]] = field(default_factory=list)
    etf_recommendations: list[ETFRecommendation] = field(default_factory=list)
    verdict: str = ""
    disclaimer: str = DISCLAIMER

    def to_summary_dict(self) -> dict[str, Any]:
        base = super().to_summary_dict()
        base.update({
            "trade_date": self.trade_date,
            "top_sectors": self.top_sectors,
            "gainers": self.gainers,
            "etf_pool": self.etf_pool,
            "etf_recommendations": [item.to_dict() for item in self.etf_recommendations],
            "verdict": self.verdict,
            "disclaimer": self.disclaimer,
        })
        return base


# ---------------------------------------------------------------------------
# Data-context helpers
# ---------------------------------------------------------------------------


def _is_valid_etf_code(code: str) -> bool:
    """Return True for ETF codes matching 5XXXXX.SH or 1XXXXX.SZ."""
    if not code:
        return False
    code = code.strip().upper()
    return bool(re.match(r"^5\d{5}\.SH$", code) or re.match(r"^1\d{5}\.SZ$", code))


def _build_sector_context(top_sectors: list[dict[str, Any]]) -> str:
    """Render the top-sectors list into a multi-line context block."""
    if not top_sectors:
        return "(无板块数据)"
    lines = []
    for idx, item in enumerate(top_sectors[:8], start=1):
        sector = str(item.get("sector") or item.get("name") or "-")
        score = item.get("score")
        change = item.get("change_pct")
        score_part = f" 评分 {score:.1f}" if isinstance(score, (int, float)) else ""
        change_part = f" 涨跌 {change:+.2f}%" if isinstance(change, (int, float)) else ""
        lines.append(f"  {idx}. {sector}{score_part}{change_part}")
    return "\n".join(lines)


def _build_gainers_context(gainers: list[dict[str, Any]]) -> str:
    """Render the top-gainers list into a multi-line context block."""
    if not gainers:
        return "(无涨幅榜数据)"
    lines = []
    for idx, item in enumerate(gainers[:10], start=1):
        code = str(item.get("code") or item.get("ticker") or "-")
        name = str(item.get("name") or "-")
        change = item.get("change_pct")
        sector = str(item.get("sector") or "")
        change_part = f" {change:+.2f}%" if isinstance(change, (int, float)) else ""
        sector_part = f" ({sector})" if sector else ""
        lines.append(f"  {idx}. {code} {name}{sector_part}{change_part}")
    return "\n".join(lines)


def _build_etf_pool_context(etf_pool: list[dict[str, Any]]) -> str:
    """Render the ETF candidate list into a multi-line context block.

    Only includes ETFs whose code matches the standard 5XXXXX.SH / 1XXXXX.SZ
    pattern — this is the data the agents must pick from.
    """
    if not etf_pool:
        return "(无 ETF 候选)"
    lines = []
    for idx, item in enumerate(etf_pool[:20], start=1):
        code = str(item.get("code") or "-")
        name = str(item.get("name") or "-")
        sector = str(item.get("sector") or "")
        score = item.get("score")
        sector_part = f" [{sector}]" if sector else ""
        score_part = f" 评分 {score:.1f}" if isinstance(score, (int, float)) else ""
        lines.append(f"  {idx}. {code} {name}{sector_part}{score_part}")
    return "\n".join(lines)


def _coerce_etf_recommendations(
    raw: list[Any],
    *,
    fallback_pool: list[dict[str, Any]],
) -> list[ETFRecommendation]:
    """Coerce the auditor JSON into ETFRecommendation objects.

    Filters by the standard 5XXXXX.SH / 1XXXXX.SZ pattern and falls back to
    the first items in ``fallback_pool`` (so the SSE event is never empty).
    """
    out: list[ETFRecommendation] = []
    for rank, item in enumerate(raw or [], start=1):
        if not isinstance(item, dict):
            continue
        rec = ETFRecommendation.from_dict({**item, "rank": rank})
        if not _is_valid_etf_code(rec.code):
            continue
        if not rec.name:
            rec.name = next(
                (str(p.get("name") or "") for p in fallback_pool
                 if str(p.get("code") or "").upper() == rec.code),
                "",
            )
        if not rec.reason:
            rec.reason = "板块热度靠前; 候选 ETF 流动性可接受"
        out.append(rec)
        if len(out) >= 6:
            break

    # Fallback: if moderator JSON missing or invalid, top-N from the pool
    if not out:
        for rank, item in enumerate(fallback_pool[:3], start=1):
            code = str(item.get("code") or "").upper()
            if not _is_valid_etf_code(code):
                continue
            out.append(ETFRecommendation(
                code=code,
                name=str(item.get("name") or ""),
                reason=f"板块 {item.get('sector') or '-'} 评分 {item.get('score', 0):.1f}",
                sector=str(item.get("sector") or ""),
                rank=rank,
            ))
    return out


# ---------------------------------------------------------------------------
# Roundtable implementation
# ---------------------------------------------------------------------------


class MarketHotspotAutogenRoundtable(BaseAutoGenRoundtable):
    """Real AutoGen 4-agent roundtable for market hotspot + ETF picks.

    Agents:
      * Market_Agent   — 市场情绪/资金面/板块强度
      * Analysis_Agent — 因子/技术面/动量拥挤度
      * Auditor_Agent  — 审计 + 综合 + 输出结构化 ETF 推荐
      * Risk_Agent     — 风险否决 (流动性/停牌/集中度)

    Auditor 同时担任 "Moderator" 角色: 最后一轮必须输出 JSON 块
    ``{ "etf_recommendations": [{"code", "name", "reason"}] }``.
    """

    TEAM_SIZE = MARKET_HOTSPOT_TEAM_SIZE  # type: ignore[misc]

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        # Cap max_turns at 8 (= 2 rounds of 4 agents) so the LLM cost is
        # bounded; the 4-agent roster still produces real AutoGen output even
        # in a single round.
        if not self.max_turns or self.max_turns > 8:
            self.max_turns = 8
        self._trade_date: str = ""
        self._top_sectors: list[dict[str, Any]] = []
        self._gainers: list[dict[str, Any]] = []
        self._etf_pool: list[dict[str, Any]] = []
        self._question: str = ""

    # ----- subclass-specific prompt construction ----------------------
    def _build_task_prompt(  # type: ignore[override]
        self,
        *,
        question: str,
        trade_date: str,
        top_sectors: list[dict[str, Any]] | None = None,
        gainers: list[dict[str, Any]] | None = None,
        etf_pool: list[dict[str, Any]] | None = None,
        **_unused: Any,
    ) -> str:
        self._question = question
        self._trade_date = trade_date
        self._top_sectors = list(top_sectors or [])
        self._gainers = list(gainers or [])
        self._etf_pool = list(etf_pool or [])

        sectors_block = _build_sector_context(self._top_sectors)
        gainers_block = _build_gainers_context(self._gainers)
        etf_block = _build_etf_pool_context(self._etf_pool)

        return (
            f"请召开「市场热点 + ETF 推荐」圆桌。\n"
            f"用户问题: {question}\n"
            f"交易日: {trade_date}\n\n"
            f"## Top 板块 (按评分)\n{sectors_block}\n\n"
            f"## 涨幅榜 (按涨跌幅)\n{gainers_block}\n\n"
            f"## ETF 候选池 (优先从这里挑; 为空时用通用 A 股 ETF 知识补)\n{etf_block}\n\n"
            "请按 Market → Analysis → Auditor → Risk 顺序发言 1-2 轮。"
            "Auditor 在最后一轮必须严格输出一个 JSON 块 (不要 Markdown 包装), "
            "字段如下:\n"
            "{\n"
            '  "etf_recommendations": [\n'
            '    {"code": "5XXXXX.SH 或 1XXXXX.SZ", "name": "...", '
            '"reason": "为什么选它"}\n'
            "  ]\n"
            "}\n\n"
            "硬性约束:\n"
            "- ETF code 必须是 5XXXXX.SH 或 1XXXXX.SZ 格式。\n"
            "- 推荐数量 1-3 只, 每只给出不超过 30 字的中文 reason。\n"
            "- 优先从 ETF 候选池里选; 候选池为空时, 用通用 A 股 ETF 知识 "
            "(宽基 510300/510500、半导体 512480/159995、AI 159819、新能源 "
            "515030/515790、医药 512170、消费 159928、证券 512880 等) 选 1-3 只。\n"
            "- 必须在 verdict text 中写出「不构成交易建议」这句免责声明。\n"
        )

    def _build_moderator_contract(self) -> str:  # type: ignore[override]
        # Auditor 兼任 Moderator: 强制 JSON 输出 + 免责声明
        return (
            "最终输出要求：最后一轮只输出一个 JSON 对象 (不要 Markdown 包装):\n"
            "{\n"
            '  "etf_recommendations": [\n'
            '    {"code": "5XXXXX.SH 或 1XXXXX.SZ", "name": "...", "reason": "..."}\n'
            "  ]\n"
            "}\n"
            "顶层字段必须包含 etf_recommendations。\n"
            "code 必须严格匹配 ^5\\d{5}\\.SH$ 或 ^1\\d{5}\\.SZ$。\n"
            "选 1-3 只, 每只 reason 不超过 30 个中文字符。\n"
            "verdict 文本必须包含「不构成交易建议」。"
        )

    def _build_agents(  # type: ignore[override]
        self,
        model_client: Any,
        *,
        question: str,
        trade_date: str,
        top_sectors: list[dict[str, Any]] | None = None,
        gainers: list[dict[str, Any]] | None = None,
        etf_pool: list[dict[str, Any]] | None = None,
        **_unused: Any,
    ) -> list[Any]:
        from autogen_agentchat.agents import AssistantAgent

        top_sectors = list(top_sectors or [])
        gainers = list(gainers or [])
        etf_pool = list(etf_pool or [])

        # Render compact context blocks for the prompts
        sector_names = ", ".join(
            str(s.get("sector") or s.get("name") or "-")
            for s in top_sectors[:5]
        ) or "无"
        etf_codes = ", ".join(
            str(e.get("code") or "-") for e in etf_pool[:10]
        ) or "无候选"
        gainer_names = ", ".join(
            f"{g.get('code') or g.get('ticker') or '-'}"
            f"{g.get('name') or ''}"
            f"({g.get('change_pct', 0):+.1f}%)"
            for g in gainers[:5]
        ) or "无"

        system_context = (
            f"用户问题: {question}\n"
            f"交易日: {trade_date}\n"
            f"Top 板块: {sector_names}\n"
            f"涨幅榜: {gainer_names}\n"
            f"ETF 候选池 (必须从这些代码里选): {etf_codes}\n"
        )

        participant_contract = self._build_participant_contract()

        market = AssistantAgent(
            name="Market_Agent",
            model_client=model_client,
            system_message=(
                "你是 Market Agent (市场情绪 + 资金面), 评估当前交易日热点板块强度。\n"
                f"{system_context}\n"
                "评估标准: 板块涨幅/资金流入/北向/龙虎榜, 给出 1-2 个最热的板块及理由。\n"
                f"{participant_contract}"
            ),
        )

        analysis = AssistantAgent(
            name="Analysis_Agent",
            model_client=model_client,
            system_message=(
                "你是 Analysis Agent (因子 + 技术面), 从量化角度评估板块可持续性。\n"
                f"{system_context}\n"
                "评估标准: 动量/拥挤度/估值分位/技术形态, 给出 1-2 个因子面最强的板块。\n"
                f"{participant_contract}"
            ),
        )

        # Auditor 同时担任 Moderator 角色, 必须输出结构化 JSON
        auditor = AssistantAgent(
            name="Auditor_Agent",
            model_client=model_client,
            system_message=(
                "你是 Auditor Agent (审计 + 综合), 负责交叉核对 Market / Analysis "
                "/ Risk 的意见, 给出最终 ETF 推荐。\n"
                f"{system_context}\n"
                f"{self._build_moderator_contract()}\n"
                "你必须在最后一轮严格输出 JSON (不要 Markdown 包装), 选 1-3 只 ETF, "
                "并把免责声明「不构成交易建议」写入 verdict 文本。"
            ),
        )

        risk = AssistantAgent(
            name="Risk_Agent",
            model_client=model_client,
            system_message=(
                "你是 Risk Agent (风控否决), 评估候选 ETF 的可交易性。\n"
                f"{system_context}\n"
                "否决条件 (任一触发即 block):\n"
                "- ETF 流动性 < 500 万元日成交\n"
                "- 溢价率 > 2% 或 折价率 < -2%\n"
                "- ETF 跟踪误差 > 0.5%\n"
                "- 同一板块 ETF 集中度 > 50% (全组合层面)\n"
                "- 你认为不可交易\n"
                f"{participant_contract}\n"
                "最后一轮 STANCE: <support|caution|block> + 简短理由。"
            ),
        )

        return [market, analysis, auditor, risk]

    # ----- parse output -----------------------------------------------
    def _parse_output(  # type: ignore[override]
        self,
        raw_messages: list[dict[str, Any]],
        *,
        question: str,
        trade_date: str,
        top_sectors: list[dict[str, Any]] | None = None,
        gainers: list[dict[str, Any]] | None = None,
        etf_pool: list[dict[str, Any]] | None = None,
        **_unused: Any,
    ) -> MarketHotspotRoundtableResult:
        top_sectors = list(top_sectors or [])
        gainers = list(gainers or [])
        etf_pool = list(etf_pool or [])

        warnings: list[str] = []
        # Extract auditor JSON block — last auditor message wins.
        auditor_payload = self._extract_auditor_payload(raw_messages)
        if not auditor_payload:
            warnings.append("auditor_json_missing")
        etf_recs = _coerce_etf_recommendations(
            auditor_payload.get("etf_recommendations", []) if auditor_payload else [],
            fallback_pool=etf_pool,
        )

        # Phase 2: Risk veto is now *real* — any ETF the Risk Agent
        # explicitly block-stanced in its last message is removed from
        # the recommendation list.  The pre-Phase-2 behaviour of
        # silently downgrading via warning is replaced by an actual
        # filter so the front-end never displays a Risk-blocked pick.
        risk_blocked_codes = self._collect_risk_blocked_etfs(
            raw_messages, etf_pool
        )
        if risk_blocked_codes:
            warnings.append(
                "risk_veto: " + ", ".join(risk_blocked_codes)
            )
            etf_recs = [r for r in etf_recs if r.code not in risk_blocked_codes]

        # Build round history / agent outputs
        dialogue_records = self._number_rounds_market_hotspot(raw_messages)
        round_history = self._round_history(dialogue_records)
        agent_outputs = self._agent_outputs_from_market_hotspot(raw_messages)
        disagreements = self.detect_stance_disagreements(raw_messages)
        if disagreements:
            warnings.append(
                "stance_disagreements: " + ", ".join(
                    f"{d['agent']}={d['primary']}!={d['secondary']}" for d in disagreements
                )
            )

        # Decide the run-level status.  The pre-Phase-2 code silently
        # downgraded via warning when all candidates were Risk-blocked;
        # the Phase-2 audit trail reports a structured ``degraded`` /
        # ``error_code="all_candidates_risk_blocked"`` instead.
        status = RoundtableStatus.COMPLETED
        error_code = ""
        if risk_blocked_codes and not etf_recs:
            status = RoundtableStatus.DEGRADED
            error_code = "all_candidates_risk_blocked"
            warnings.append(
                f"all_candidates_risk_blocked: {risk_blocked_codes}"
            )

        verdict_text = self._build_verdict_text(etf_recs, raw_messages)

        return MarketHotspotRoundtableResult(
            summary=verdict_text,
            agent_outputs=agent_outputs,
            dialogue_records=dialogue_records,
            round_history=round_history,
            raw_messages=raw_messages,
            final_decisions=[rec.to_dict() for rec in etf_recs],
            llm_provider=self.provider,
            model=self.model,
            warnings=warnings,
            stance_disagreements=disagreements,
            trade_date=trade_date,
            top_sectors=top_sectors,
            gainers=gainers,
            etf_pool=etf_pool,
            etf_recommendations=etf_recs,
            verdict=verdict_text,
            disclaimer=DISCLAIMER,
            status=status,
            error_code=error_code,
            termination_reason=(
                "risk_veto" if status == RoundtableStatus.DEGRADED else "converged"
            ),
        )

    # ----- public entrypoint ------------------------------------------
    def run(  # type: ignore[override]
        self,
        *,
        question: str,
        trade_date: str,
        top_sectors: list[dict[str, Any]] | None = None,
        gainers: list[dict[str, Any]] | None = None,
        etf_pool: list[dict[str, Any]] | None = None,
    ) -> MarketHotspotRoundtableResult:
        result = super().run(
            question=question,
            trade_date=trade_date,
            top_sectors=top_sectors or [],
            gainers=gainers or [],
            etf_pool=etf_pool or [],
        )
        if isinstance(result, MarketHotspotRoundtableResult):
            return result
        if isinstance(result, BaseRoundtableResult):
            coerced = MarketHotspotRoundtableResult(
                summary=result.summary,
                raw_messages=result.raw_messages,
                error=result.error,
                warnings=result.warnings,
                stance_disagreements=result.stance_disagreements,
                llm_provider=result.llm_provider,
                model=result.model,
                trade_date=trade_date,
                top_sectors=list(top_sectors or []),
                gainers=list(gainers or []),
                etf_pool=list(etf_pool or []),
                status=result.status,
                error_code=result.error_code,
                termination_reason=result.termination_reason,
            )
            coerced.agent_outputs = result.agent_outputs
            coerced.dialogue_records = result.dialogue_records
            coerced.round_history = result.round_history
            coerced.final_decisions = result.final_decisions
            return coerced
        return MarketHotspotRoundtableResult(
            summary=str(result),
            trade_date=trade_date,
            error=result.error if hasattr(result, "error") else "",
        )

    # ----- helpers ----------------------------------------------------
    def _agent_outputs_from_market_hotspot(
        self,
        raw_messages: list[dict[str, Any]],
    ) -> list[RoundtableAgentOutput]:
        """Per-speaker output extraction for market-hotspot (skips Auditor).

        The Auditor doubles as a Moderator and emits the structured ETF JSON
        instead of a stance; we drop it from agent_outputs to keep the
        ``RoundtableAgentOutput`` Literal happy. Non-agent sources (e.g.
        AutoGen's initial user task) are also dropped.
        """
        outputs: list[RoundtableAgentOutput] = []
        seen: set[str] = set()
        for msg in raw_messages:
            source = str(msg.get("source") or "")
            if source == "Auditor_Agent":
                continue
            label = _SPEAKER_REMAP.get(source)
            if not label or label not in {"Market", "Event", "Analysis", "Risk"}:
                continue
            if label in seen:
                continue
            content = _stringify(msg.get("content", "")).replace("TERMINATE", "").strip()
            if not content:
                continue
            outputs.append(
                RoundtableAgentOutput(
                    agent=label,  # type: ignore[arg-type]
                    sector="market_hotspot",
                    stance=self._stance_from_json_block(content) or "caution",
                    summary=content[:300],
                    evidence=[],
                    objections=[],
                )
            )
            seen.add(label)
        return outputs

    def _number_rounds_market_hotspot(
        self,
        raw_messages: list[dict[str, Any]],
    ) -> list[RoundtableDialogueTurn]:
        """Segment messages into rounds and remap Auditor → Moderator.

        Identical to the base segmenter except:
          * the speaker label is mapped through ``_SPEAKER_REMAP`` so it passes
            the ``RoundtableDialogueTurn`` Literal validator (which only knows
            the 5 original names)
          * any source that isn't one of the 4 specialists is dropped (e.g.
            AutoGen's initial "user" task message)
        """
        records: list[RoundtableDialogueTurn] = []
        if not raw_messages:
            return records
        current_round = 1
        recent: list[str] = []
        team_size = MARKET_HOTSPOT_TEAM_SIZE
        for msg in raw_messages:
            content = _stringify(msg.get("content", "")).replace("TERMINATE", "").strip()
            if not content:
                continue
            source = str(msg.get("source") or "")
            label = _SPEAKER_REMAP.get(source)
            if not label:
                # Drop non-agent messages (user task, system, etc.)
                continue
            if label in recent and len(recent) >= team_size:
                current_round += 1
                recent = []
            recent.append(label)
            records.append(
                RoundtableDialogueTurn(
                    round=current_round,
                    sector="market_hotspot",
                    speaker=label,  # type: ignore[arg-type]
                    message=content[:500],
                    references=[],
                )
            )
        return records

    @staticmethod
    def _extract_auditor_payload(raw_messages: list[dict[str, Any]]) -> dict[str, Any]:
        """Pull the trailing JSON block from the last Auditor_Agent message.

        Walks from the back so we get the most recent (post-discussion)
        auditor output. Tries in order:
          1. ``_parse_agent_json_block`` (catches fenced ```json ...``` blocks)
          2. Keyword-anchored extract: find the LAST ``"etf_recommendations"``
             occurrence, walk back to the opening ``{`` and forward to the
             matching ``}``, then decode. This skips the auditor's
             "thinking process" prelude that may also contain example JSON.
          3. Whole-message decode (last resort).
        """
        for msg in reversed(raw_messages):
            source = str(msg.get("source") or "")
            if source != "Auditor_Agent":
                continue
            content = _stringify(msg.get("content", ""))

            # Strategy 1: base class fenced + brace-walker.
            block = BaseAutoGenRoundtable._parse_agent_json_block(content)
            if isinstance(block, dict) and "etf_recommendations" in block:
                return block

            # Strategy 2: keyword-anchored balanced-brace walk, starting
            # from the LAST occurrence of "etf_recommendations" (so we skip
            # the auditor's "Here's a thinking process" prose and any
            # example JSON inside the thinking).
            keyword = '"etf_recommendations"'
            last_kw = content.rfind(keyword)
            if last_kw >= 0:
                # Walk back to the nearest '{' before the keyword.
                start = content.rfind("{", 0, last_kw)
                if start >= 0:
                    depth = 0
                    end = -1
                    in_string = False
                    escape = False
                    for i in range(start, len(content)):
                        ch = content[i]
                        if in_string:
                            if escape:
                                escape = False
                            elif ch == "\\":
                                escape = True
                            elif ch == '"':
                                in_string = False
                            continue
                        if ch == '"':
                            in_string = True
                        elif ch == "{":
                            depth += 1
                        elif ch == "}":
                            depth -= 1
                            if depth == 0:
                                end = i + 1
                                break
                    if end > 0:
                        snippet = content[start:end]
                        try:
                            obj = json.loads(snippet)
                        except json.JSONDecodeError:
                            obj = None
                        if isinstance(obj, dict) and "etf_recommendations" in obj:
                            return obj

            # Strategy 3: whole-message decode.
            try:
                obj = json.loads(content.strip())
                if isinstance(obj, dict) and "etf_recommendations" in obj:
                    return obj
            except json.JSONDecodeError:
                continue
        return {}

    @staticmethod
    def _collect_risk_warnings(raw_messages: list[dict[str, Any]]) -> list[str]:
        out: list[str] = []
        for msg in raw_messages:
            source = _speaker_label(str(msg.get("source") or ""))
            if source != "Risk":
                continue
            content = _stringify(msg.get("content", ""))
            stance = BaseAutoGenRoundtable._parse_agent_json_block(content)
            if isinstance(stance, dict):
                stance = stance.get("stance")
            stance = str(stance or "").lower() if stance else ""
            if stance == "block":
                out.append("risk_agent_block: 见 Risk Agent 最后一轮发言")
                break
        return out

    def _collect_risk_blocked_etfs(
        self,
        raw_messages: list[dict[str, Any]],
        etf_pool: list[dict[str, Any]],
    ) -> list[str]:
        """Return ETF codes the Risk Agent explicitly vetoed.

        Phase 2: replace the pre-Phase-2 silent "downgrade via warning"
        with an actual filter.  We walk every Risk Agent message, parse
        its trailing stance JSON block, and on ``stance == "block"``
        extract any 6-digit ETF code mentioned in the message.  Only
        codes that also appear in ``etf_pool`` (so we never accidentally
        veto a code that wasn't a real candidate) are returned.

        The function is pure / static-ish: it does not mutate any input
        and returns a sorted list of unique codes so the order is stable
        for tests.
        """
        pool_codes: set[str] = set()
        for item in etf_pool or []:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code", "") or "").strip()
            if code:
                pool_codes.add(code)
        if not pool_codes:
            return []

        blocked: set[str] = set()
        for msg in raw_messages or []:
            source = _speaker_label(str(msg.get("source") or ""))
            if source != "Risk":
                continue
            content = _stringify(msg.get("content", ""))
            if not content:
                continue
            stance = self._stance_from_json_block(content)
            if stance != "block":
                continue
            for code in re.findall(r"\d{6}", content):
                if code in pool_codes:
                    blocked.add(code)
        return sorted(blocked)

    def _build_verdict_text(
        self,
        etf_recs: list[ETFRecommendation],
        raw_messages: list[dict[str, Any]],
    ) -> str:
        """Compose the final verdict text. Always ends with the disclaimer."""
        lines: list[str] = ["# 市场热点 + ETF 推荐"]
        if etf_recs:
            lines.append("\n## 推荐 ETF")
            for rec in etf_recs:
                lines.append(
                    f"- **{rec.code} {rec.name}**"
                    + (f" ({rec.sector})" if rec.sector else "")
                    + f"\n  理由: {rec.reason or '板块热度靠前'}"
                )
        else:
            lines.append("\n## 推荐 ETF\n- (本次未达成有效推荐)")

        # Append the auditor's free-form reasoning (last auditor message)
        for msg in reversed(raw_messages):
            source = _speaker_label(str(msg.get("source") or ""))
            if source == "Auditor":
                content = _stringify(msg.get("content", ""))
                content = re.sub(r"```json[\s\S]*?```", "", content).strip()
                content = content.replace("TERMINATE", "").strip()
                if content:
                    lines.append("\n## Auditor 总结\n" + content[:800])
                break

        lines.append("\n" + DISCLAIMER)
        return "\n".join(lines)


__all__ = [
    "MarketHotspotAutogenRoundtable",
    "MarketHotspotRoundtableResult",
    "ETFRecommendation",
    "DISCLAIMER",
    "_is_valid_etf_code",
    "MARKET_HOTSPOT_TEAM_SIZE",
]
