"""SSE 事件契约层 — verdict metadata / 统计累加 / KPI 证据网格构造 (审计 Task 9).

2026-08-10 (架构拆分, 方案 A): 从 ``web/console.py`` 拆出的纯函数模块 —
只负责「事件 payload 长什么样」, 不负责 API 路由、编排或数据准备。
console.py 以 re-export 方式引用 (``from .event_contracts import ...``),
保证现有调用 (``console._accumulate_run_stats`` 等) 与测试不破。
"""

from __future__ import annotations

from typing import Any

# v5 UI: 8-cell KPI grid backed by ``data_source.items`` + the most recent
# market scan cache. Each KPI is ``{id, label, value, unit, delta, status}``
# where ``status`` is one of ``ok | warn | err | plan``. The UI never invents
# numbers: missing data renders as ``status="missing"`` and value=null.
_KPI_DEFS: list[dict[str, Any]] = [
    {"id": "leading_sector", "label": "领涨板块", "icon": "🔥"},
    {"id": "limit_up_count", "label": "涨停家数", "icon": "📈"},
    {"id": "main_fund_flow", "label": "主力净流入", "icon": "💰"},
    {"id": "sector_news", "label": "板块新闻", "icon": "📰"},
    {"id": "northbound", "label": "北向资金", "icon": "🌐"},
    {"id": "dragon_tiger", "label": "龙虎榜", "icon": "🐉"},
    {"id": "limit_up_ratio", "label": "涨停/跌停", "icon": "⚖️"},
    {"id": "data_coverage", "label": "数据覆盖", "icon": "🛰"},
]


def _evidence_kpi_from_data_items(
    data_items: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Build the v5 8-KPI evidence grid from a data_source payload.

    The function is intentionally read-only against the source payload:
    it normalizes names to KPI ids, extracts counts/percentages, and
    leaves unfilled cells as ``status="missing"``. It never invents
    numbers; that contract is enforced by the front-end as well.
    """
    items = data_items or []
    name_to_value: dict[str, Any] = {}
    for it in items:
        name = (it.get("name") or "").strip()
        if not name:
            continue
        name_to_value[name] = it
    # Pull a few extra metrics from the local scan cache if present
    try:
        from ..data_agent.local_cache import LocalCache

        cache = LocalCache()
        scan = cache.load("sector_scan") or {}
    except Exception:  # noqa: BLE001
        scan = {}

    def _match(*needles: str) -> dict[str, Any] | None:
        for needle in needles:
            for name, payload in name_to_value.items():
                if needle in name:
                    return payload
        return None

    def _coerce_status(payload: dict[str, Any] | None) -> str:
        if not payload:
            return "missing"
        st = str(payload.get("status") or "").lower()
        if st in ("ok", "ready", "live"):
            return "ok"
        if st in ("warn", "warning", "degraded", "stale"):
            return "warn"
        if st in ("err", "error", "failed", "down"):
            return "err"
        return "plan"

    out: list[dict[str, Any]] = []
    for spec in _KPI_DEFS:
        cell: dict[str, Any] = {
            "id": spec["id"],
            "label": spec["label"],
            "icon": spec["icon"],
            "value": None,
            "unit": "",
            "delta": None,
            "status": "missing",
        }
        sid = spec["id"]
        if sid == "leading_sector":
            top = scan.get("leading_sector") or _match("板块")
            if isinstance(top, dict):
                cell["value"] = top.get("name") or top.get("value")
                cell["delta"] = top.get("pct_chg")
                cell["status"] = _coerce_status(top)
            elif top:
                cell["value"] = str(top)
                cell["status"] = "ok"
        elif sid == "limit_up_count":
            payload = _match("涨停")
            if payload:
                cell["value"] = payload.get("count")
                cell["status"] = _coerce_status(payload)
            cell["delta"] = scan.get("limit_up_delta")
        elif sid == "main_fund_flow":
            payload = _match("资金", "主力")
            if payload:
                cell["value"] = payload.get("net_inflow") or payload.get("value")
                cell["unit"] = "亿"
                cell["status"] = _coerce_status(payload)
            elif scan.get("main_fund_flow") is not None:
                cell["value"] = scan.get("main_fund_flow")
                cell["unit"] = "亿"
                cell["status"] = "ok"
        elif sid == "sector_news":
            payload = _match("新闻", "事件")
            if payload:
                cell["value"] = payload.get("count")
                cell["status"] = _coerce_status(payload)
        elif sid == "northbound":
            payload = _match("北向", "northbound")
            if payload:
                cell["value"] = payload.get("net_inflow") or payload.get("value")
                cell["unit"] = "亿"
                cell["status"] = _coerce_status(payload)
            elif scan.get("northbound") is not None:
                cell["value"] = scan.get("northbound")
                cell["unit"] = "亿"
                cell["status"] = "ok"
        elif sid == "dragon_tiger":
            payload = _match("龙虎", "dragon")
            if payload:
                cell["value"] = payload.get("count")
                cell["status"] = _coerce_status(payload)
        elif sid == "limit_up_ratio":
            payload = _match("跌停", "sentiment", "情绪")
            if payload:
                cell["value"] = payload.get("ratio") or payload.get("value")
                cell["status"] = _coerce_status(payload)
        elif sid == "data_coverage":
            cov = scan.get("coverage_pct")
            if cov is not None:
                cell["value"] = float(cov)
                cell["unit"] = "%"
                cell["status"] = "ok" if cov >= 80 else "warn" if cov >= 50 else "err"
        out.append(cell)
    return out


def _accumulate_run_stats(result: Any) -> dict[str, Any]:
    """从 result 累加 token / tool_calls / data_integrity / rounds。

    字段语义 (2026-08-10 审计 P1-3 修订):

    - tokens_total:    raw_messages 里真实 token_usage 累加 (prompt+completion+
                        total 取其一); 无 token_usage 时回退 LLM 调用数 × 1500 估算。
    - tool_calls_total: result.tool_calls_total (Task 1: 引擎从 worker 工具循环
                        汇总) 优先; 回退 raw_messages 里 ToolCallRecord /
                        tool_call 记录的 tool_calls 长度累加。
    - data_integrity:  result.data_status 里 ok 占比 (真实口径); 无 data_status
                        时回退 coverage_score/100; 再无 → 0.5 中性默认。
    - rounds:          始终 = 2 (Plan-then-Execute 双轮, ADR-0018 v2)

    返回 keys: rounds / tokens_total / tool_calls_total / data_integrity
    """
    out: dict[str, Any] = {
        "rounds": 2,
        "tokens_total": 0,
        "tool_calls_total": 0,
        "data_integrity": 0.5,
    }
    if result is None:
        return out
    # 1. tokens: 优先累加真实 token_usage；没有 trace 时才退回估算。
    try:
        msgs = list(getattr(result, "raw_messages", []) or [])
        llm_calls = 0
        tokens_total = 0
        has_token_usage = False
        tool_calls_total = 0
        for msg in msgs:
            if not isinstance(msg, dict):
                continue
            source = str(msg.get("source") or msg.get("role") or "").lower()
            msg_type = str(msg.get("type") or "").lower()
            usage = msg.get("token_usage") or {}
            if isinstance(usage, dict):
                prompt_tokens = int(usage.get("prompt_tokens") or 0)
                completion_tokens = int(usage.get("completion_tokens") or 0)
                total_tokens = int(usage.get("total_tokens") or 0)
                usage_total = total_tokens or prompt_tokens + completion_tokens
                if usage_total:
                    tokens_total += usage_total
                    has_token_usage = True
            # assistant / final / moderator / auditor = LLM 产出端；tool_call 不算 LLM 调用
            if msg_type != "tool_call" and msg_type != "toolcallrecord" and (
                source
                in (
                    "assistant",
                    "final",
                    "moderator",
                    "auditor",
                    "moderator_agent",
                    "auditor_agent",
                    "market",
                    "event",
                    "analysis",
                    "risk",
                )
                or source.endswith("_agent")
            ):
                llm_calls += 1
            # 工具调用计数: ToolCallRecord (Task 1, 引擎落) / tool_call 记录
            tcs = msg.get("tool_calls")
            if msg_type in ("toolcallrecord", "tool_call") and isinstance(tcs, list):
                tool_calls_total += len(tcs)
        # 2026-08-10 (审计 P1-3): 引擎已把真实 tool_calls_total 写进 result → 优先
        _engine_total = int(getattr(result, "tool_calls_total", 0) or 0)
        if _engine_total:
            tool_calls_total = _engine_total
        if not has_token_usage:
            if llm_calls == 0 and msgs:
                # 兜底: 任何非 user/system/tool_call 消息都算 1 次 LLM 调用
                llm_calls = sum(
                    1
                    for m in msgs
                    if isinstance(m, dict)
                    and str(m.get("type") or "").lower()
                    not in ("tool_call", "toolcallrecord")
                    and str(m.get("source") or m.get("role") or "").lower()
                    not in ("user", "system", "human")
                )
            tokens_total = llm_calls * 1500
        out["tokens_total"] = tokens_total
        out["tool_calls_total"] = tool_calls_total
    except Exception:
        pass
    # 2. data_integrity: 真实 data_status → ok 占比 (2026-08-10 审计 P1-3)。
    try:
        ds = getattr(result, "data_status", None) or {}
        if ds:
            ok_count = sum(1 for v in ds.values() if str(v).lower() == "ok")
            out["data_integrity"] = round(ok_count / len(ds), 2)
        elif getattr(result, "coverage_score", None) is not None:
            try:
                out["data_integrity"] = round(float(result.coverage_score) / 100.0, 2)
            except (TypeError, ValueError):
                out["data_integrity"] = 0.5
    except Exception:
        pass
    return out


__all__ = [
    "_KPI_DEFS",
    "_evidence_kpi_from_data_items",
    "_accumulate_run_stats",
]
