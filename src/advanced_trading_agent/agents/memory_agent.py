"""Single JSONL-backed memory store for trading decisions and conversation history.

- Trading decisions: stored as pending at trade time, resolved later with outcomes
- Conversation history: stored for follow-up Q&A context
- Both use the same JSONL store, distinguished by the ``kind`` field.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import Any

from ..config import config
from ..core.atomic_write import append_jsonl, atomic_write_jsonl
from ..llm.client import LLMClient
from .schemas import DecisionType, MemoryRecall, SystemDecision

logger = logging.getLogger(__name__)

# Hard cap on the number of distinct conversation groups retained by the
# memory store. When the cap is exceeded, the oldest group (by first_active)
# is evicted to make room for the newest. Spec pinned at 50; tests
# (test_memory_agent_conversations.py) assert this exact value.
MAX_CONVERSATIONS = 50

# 双层记忆 (2026-08-12): 窗口原文 + LLM 摘要压缩。
# 窗口层保留最近 N 轮完整 Q/A; 更早的轮次由 LLM 总结成会话摘要 (长期记忆),
# 注入时用 "摘要 + 最近 N 轮原文", 避免长会话丢早期结论 / token 线性膨胀。
SUMMARY_WINDOW = 6  # 保留最近 6 轮原文
SUMMARY_ROUND_THRESHOLD = 10  # 累计轮数超过 → 触发总结
SUMMARY_TOKEN_THRESHOLD = 5000  # 累计 token (估算) 超过 → 触发总结
SUMMARY_MAX_OLD = 12  # 单次总结最多处理旧轮数 (分批渐进压缩)


class MemoryStore:
    """Thread-safe JSONL-backed memory store for decisions and conversations."""

    def __init__(self, path: str | None = None):
        configured = path or config.get("memory_path", "")
        self._path = Path(configured).expanduser() if configured else None
        if self._path:
            self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()

    # ------------------------------------------------------------------
    # Trading decision memory (Phase A → B)
    # ------------------------------------------------------------------

    def store_decision(
        self, ticker: str, trade_date: str, decision: SystemDecision
    ) -> None:
        """Phase A: store a pending decision for later reflection."""
        from ..strategy_rules import current_rulebook

        fingerprint = current_rulebook().fingerprint
        if decision.decision == DecisionType.NEUTRAL:
            event = {
                "kind": "decision_event",
                "event_type": "neutral_decision",
                "date": trade_date,
                "ticker": ticker,
                "decision": decision.decision.value,
                "neutral_sources": list(decision.neutral_sources),
                "data_dimensions_degraded": list(decision.data_dimensions_degraded),
                "decision_data": decision.model_dump(mode="json"),
                "rulebook_fingerprint": fingerprint,
                "updated_at": datetime.now().isoformat(),
            }
            with self._lock:
                entries = self.load()
                if any(
                    e.get("kind") == "decision_event"
                    and e.get("event_type") == "neutral_decision"
                    and e.get("date") == trade_date
                    and e.get("ticker") == ticker
                    for e in entries
                ):
                    return
                entries.append(event)
                append_jsonl(self._path, [event])
            return

        entry = {
            "kind": "decision",
            "date": trade_date,
            "ticker": ticker,
            "decision": decision.decision.value,
            "pending": True,
            "decision_data": decision.model_dump(mode="json"),
            "rulebook_fingerprint": fingerprint,
            "outcome": {},
            "reflection": {},
            "updated_at": datetime.now().isoformat(),
        }
        with self._lock:
            entries = self.load()
            if any(
                e.get("kind") == "decision"
                and e.get("date") == trade_date
                and e.get("ticker") == ticker
                for e in entries
            ):
                return
            entries.append(entry)
            append_jsonl(self._path, [entry])

    def get_context(
        self, ticker: str, n_same: int = 5, as_of: str | None = None
    ) -> str:
        """Return point-in-time resolved historical context as formatted text."""
        entries = [
            e
            for e in self.load_entries()
            if not e.get("pending") and self._visible_as_of(e, as_of)
        ]
        same = [e for e in reversed(entries) if e["ticker"] == ticker][:n_same]
        if not same:
            return ""
        parts = [f"Past analyses of {ticker}:"]
        for e in same:
            d = e.get("decision_data", {})
            reasons = d.get("reasons", [])
            if isinstance(reasons, list):
                reasons = "; ".join(reasons)
            lesson = (e.get("reflection") or {}).get("lesson", "")
            suffix = f" | lesson: {lesson}" if lesson else ""
            parts.append(f"[{e['date']}] {e['decision']}: {reasons}{suffix}")
        return "\n".join(parts)

    # ------------------------------------------------------------------
    # Conversation memory (Q&A context, merged from ConversationMemoryStore)
    # ------------------------------------------------------------------

    def store_conversation(
        self,
        question: str,
        answer: str,
        trade_date: str,
        target_type: str,
        target: str,
        evidence: dict[str, Any] | None = None,
        conversation_id: str | None = None,
    ) -> None:
        """Persist one analyst Q&A exchange.

        Args:
            question: the user's question.
            answer: the system's answer.
            trade_date: the trading day for this exchange.
            target_type: "ticker" | "sector" | "market" — the routing key.
            target: the actual ticker / sector / market symbol.
            evidence: optional supporting data.
            conversation_id: groups multiple Q&A rows under the same thread.
                When omitted, a stable hash of the question (sha256, not the
                per-process salted builtin hash()) is used as the implicit
                group id so the same question buckets together across restarts.
        """
        if not conversation_id:
            # 用 hashlib 定盐而非内置 hash(): str 的 hash() 按进程加盐
            # (PYTHONHASHSEED), 跨重启会得到不同的会话分组
            digest = hashlib.sha256(question.encode("utf-8")).hexdigest()[:8]
            conversation_id = f"q-{digest}"
        entry = {
            "kind": "conversation",
            "conversation_id": conversation_id,
            "question": question,
            "answer": answer,
            "trade_date": trade_date,
            "target_type": target_type,
            "target": target,
            "evidence": evidence or {},
            "created_at": datetime.now().isoformat(),
        }
        with self._lock:
            entries = self.load()
            entries.append(entry)
            before = len(entries)
            self._enforce_max_conversations(entries)
            if len(entries) < before:
                # 裁剪了旧对话组 → 重写整个文件
                atomic_write_jsonl(self._path, entries)
            else:
                # 未裁剪 → 追加式, 避免每次 O(N) 全量重写
                append_jsonl(self._path, [entry])
        # 2026-08-12 (双层记忆): 轮数/token 超阈值 → 后台压缩旧轮为摘要。
        # 失败静默 (不阻塞回答, 下次 persist 再触发)。
        try:
            self.maybe_summarize(str(conversation_id))
        except Exception as exc:  # noqa: BLE001 - 压缩失败不影响主流程
            logger.debug("conversation summarize trigger failed: %s", exc)

    # ------------------------------------------------------------------
    # Conversation history API (used by web console history drawer)
    # ------------------------------------------------------------------

    @staticmethod
    def _conversation_id(entry: dict[str, Any]) -> str:
        """Extract a conversation-group id from a conversation entry."""
        cid = entry.get("conversation_id")
        if cid:
            return str(cid)
        # Legacy entries (pre-2026-07) used no group id; fall back to the
        # question so list_conversations() still buckets them.
        return f"legacy::{entry.get('question', '')[:32]}"

    def list_conversations(self) -> list[dict[str, Any]]:
        """Group memory rows by conversation_id and return summaries.

        v3.x: 不只挑 ``kind="conversation"`` — 也聚合 ``decision`` / ``decision_event``,
        让 web 抽屉 / 复盘 tab 的"近期会话"和"近期裁定"看到全部记忆。
        决策/事件类没有 ``conversation_id`` 字段, 兜底为 ``"decision::<date>::<ticker>"``。

        Returns a list of dicts, ordered by ``last_active`` descending:

            {
                "id": "conv-A",
                "title": "<truncated first question>",
                "count": 2,
                "first_active": "<iso ts>",
                "last_active": "<iso ts>",
                "trade_dates": ["2026-07-15", ...],
                "kinds": ["conversation"],  # 或 ["decision", "decision_event"]
            }

        Older groups beyond ``MAX_CONVERSATIONS`` are dropped.
        """
        groups: dict[str, list[tuple[int, dict[str, Any]]]] = {}
        for idx, entry in enumerate(self.load()):
            kind = entry.get("kind")
            # 聚合: conversation 用 conversation_id, decision / decision_event 兜底
            if kind == "conversation":
                cid = self._conversation_id(entry)
            elif kind in ("decision", "decision_event"):
                d = str(entry.get("date") or entry.get("created_at") or "")
                t = str(entry.get("ticker") or "")
                cid = f"decision::{d}::{t}" if (d or t) else f"decision::{idx}"
            else:
                continue
            groups.setdefault(cid, []).append((idx, entry))

        summaries: list[dict[str, Any]] = []
        for cid, indexed_items in groups.items():
            indexed_items.sort(
                key=lambda pair: (str(pair[1].get("created_at", "")), pair[0])
            )
            items = [entry for _, entry in indexed_items]
            kinds = sorted({e.get("kind", "unknown") for e in items})
            # 标题: 优先用 question; 否则用 date + ticker
            first_q = next(
                (e.get("question", "") for e in items if e.get("question")),
                "",
            )
            if first_q:
                title = first_q if len(first_q) <= 20 else first_q[:24] + "..."
            else:
                d = items[0].get("date", "")
                t = items[0].get("ticker", "")
                title = f"{d} · {t}" if t else d or "(无标题)"
            summaries.append(
                {
                    "id": cid,
                    "title": title,
                    "count": len(items),
                    "first_active": items[0].get("created_at", "")
                    or items[0].get("updated_at", ""),
                    "last_active": items[-1].get("created_at", "")
                    or items[-1].get("updated_at", ""),
                    "_last_seq": indexed_items[-1][0],
                    "trade_dates": sorted(
                        {
                            str(e.get("trade_date", ""))
                            for e in items
                            if e.get("trade_date")
                        }
                    ),
                    "kinds": kinds,
                }
            )
        summaries.sort(key=lambda s: (s["last_active"], s["_last_seq"]), reverse=True)
        for summary in summaries:
            summary.pop("_last_seq", None)
        return summaries[:MAX_CONVERSATIONS]

    def get_conversation_summary(self, conversation_id: str) -> str:
        """读该会话的长期摘要 (LLM 压缩产物), 无则空串."""
        if not conversation_id:
            return ""
        for entry in self.load():
            if (
                entry.get("kind") == "conv_summary"
                and entry.get("conversation_id") == conversation_id
            ):
                return str(entry.get("summary") or "")
        return ""

    def _last_summarized_seq(self, conversation_id: str) -> int:
        """该会话已总结到的轮次序号 (0 = 未总结)."""
        if not conversation_id:
            return 0
        for entry in self.load():
            if (
                entry.get("kind") == "conv_summary"
                and entry.get("conversation_id") == conversation_id
            ):
                try:
                    return int(entry.get("last_seq") or 0)
                except (TypeError, ValueError):
                    return 0
        return 0

    def summarize_conversation(
        self, conversation_id: str, llm: Any | None = None
    ) -> bool:
        """把该会话"未总结的旧轮次" LLM 总结, 合并进会话摘要 (双层记忆).

        - 保留最近 ``SUMMARY_WINDOW`` 轮原文不动
        - 总结区间 = [已总结序号, len-WINDOW), 单次最多 ``SUMMARY_MAX_OLD`` 轮
        - 结果存 ``conv_summary`` 条目 (JSONL), 记录 ``last_seq`` 防重复总结
        - LLM 失败静默返回 False (下次再触发)
        """
        if not conversation_id:
            return False
        try:
            entries = [
                e
                for e in self.load()
                if e.get("kind") == "conversation"
                and self._conversation_id(e) == conversation_id
            ]
        except Exception:  # noqa: BLE001 - 防御
            return False
        if len(entries) <= SUMMARY_WINDOW:
            return False
        last_seq = self._last_summarized_seq(conversation_id)
        if last_seq >= len(entries) - SUMMARY_WINDOW:
            return False  # 没有可总结的新旧轮
        to_summarize = entries[last_seq : len(entries) - SUMMARY_WINDOW]
        to_summarize = to_summarize[:SUMMARY_MAX_OLD]
        if not to_summarize:
            return False
        if llm is None:
            try:
                from ..core._common import get_llm

                llm = get_llm()
            except Exception:  # noqa: BLE001 - 无 LLM 不总结
                return False
        lines = []
        for e in to_summarize:
            lines.append(
                f"问: {str(e.get('question') or '')[:200]}\n"
                f"答: {str(e.get('answer') or '')[:500]}"
            )
        prev_summary = self.get_conversation_summary(conversation_id)
        prompt = (
            "你是对话总结器。把以下对话轮次压缩成结构化摘要 (≤300字):\n"
            "- 关键结论 (每个标的/板块的立场与理由)\n"
            "- 立场/决策变化 (如从 WATCH 变 RECOMMEND, 原因)\n"
            "- 重要数据点 (资金/涨幅/估值数字)\n"
            "- 未解决的矛盾点\n"
            f"已有摘要 (继续合并, 不要丢失已有结论):\n{prev_summary if prev_summary else '(无)'}\n\n"
            "待总结的新轮次:\n" + "\n\n".join(lines)
        )
        try:
            summary = str(
                llm.chat(
                    [("system", "你是对话总结器, 只输出结构化摘要"), ("user", prompt)],
                    temperature=0.2,
                    max_tokens=600,
                )
            )
        except Exception as exc:  # noqa: BLE001 - 失败下次再总结
            logger.warning("conversation summarize failed: %s", exc)
            return False
        new_last_seq = last_seq + len(to_summarize)
        with self._lock:
            entries_all = self.load()
            found = False
            for e in entries_all:
                if (
                    e.get("kind") == "conv_summary"
                    and e.get("conversation_id") == conversation_id
                ):
                    e["summary"] = summary
                    e["last_seq"] = new_last_seq
                    e["updated_at"] = datetime.now().isoformat()
                    found = True
                    break
            if not found:
                entries_all.append(
                    {
                        "kind": "conv_summary",
                        "conversation_id": conversation_id,
                        "summary": summary,
                        "last_seq": new_last_seq,
                        "created_at": datetime.now().isoformat(),
                    }
                )
            # summary 是更新语义 (非追加), 全量重写
            atomic_write_jsonl(self._path, entries_all)
        return True

    def maybe_summarize(self, conversation_id: str, llm: Any | None = None) -> bool:
        """store_conversation 后触发: 轮数或累计 token 超阈值 → 总结旧轮.

        不阻塞回答 (LLM 失败静默, 下次再触发); 返回是否实际总结了。
        """
        if not conversation_id:
            return False
        try:
            entries = [
                e
                for e in self.load()
                if e.get("kind") == "conversation"
                and self._conversation_id(e) == conversation_id
            ]
            if len(entries) <= SUMMARY_ROUND_THRESHOLD:
                total_chars = sum(
                    len(str(e.get("question") or "")) + len(str(e.get("answer") or ""))
                    for e in entries
                )
                if total_chars // 2 < SUMMARY_TOKEN_THRESHOLD:
                    return False
            return self.summarize_conversation(conversation_id, llm=llm)
        except Exception as exc:  # noqa: BLE001 - 触发失败不影响主流程
            logger.debug("maybe_summarize failed: %s", exc)
            return False

    def get_conversation(self, conversation_id: str) -> list[dict[str, Any]]:
        """Return ordered Q&A entries for a single conversation group.

        Unknown / empty ids return an empty list (defensive — never raises).
        """
        if not conversation_id:
            return []
        result: list[dict[str, Any]] = []
        for entry in self.load():
            if entry.get("kind") != "conversation":
                continue
            if self._conversation_id(entry) != conversation_id:
                continue
            result.append(
                {
                    "ts": entry.get("created_at", ""),
                    "role": "assistant",
                    "question": entry.get("question", ""),
                    "answer": entry.get("answer", ""),
                    "trade_date": entry.get("trade_date", ""),
                }
            )
        result.sort(key=lambda e: e["ts"])
        return result

    def delete_conversation(self, conversation_id: str) -> int:
        """Remove every row in the target conversation group.

        Returns the number of rows removed. Other groups are untouched.
        """
        if not conversation_id:
            return 0
        with self._lock:
            entries = self.load()
            kept = [
                e
                for e in entries
                if e.get("kind") != "conversation"
                or self._conversation_id(e) != conversation_id
            ]
            removed = len(entries) - len(kept)
            if removed:
                atomic_write_jsonl(self._path, kept)
            return removed

    def clear_all(self, kinds: list[str] | None = None) -> dict[str, int]:
        """Remove memory rows, optionally filtered by ``kind``.

        Args:
            kinds: 要清空的 kind 列表, e.g. ``["decision", "decision_event"]``.
                None 表示清空全部 (conversation + decision + decision_event)。

        Returns:
            {"removed": <int>, "kept": <int>, "per_kind": {kind: count}}
        """
        with self._lock:
            entries = self.load()
            if kinds is None:
                kept: list[dict[str, Any]] = []
                removed_count = len(entries)
            else:
                kind_set = set(kinds)
                kept = [e for e in entries if e.get("kind") not in kind_set]
                removed_count = len(entries) - len(kept)
            per_kind: dict[str, int] = {}
            for e in entries:
                k = e.get("kind", "unknown")
                per_kind[k] = per_kind.get(k, 0) + 1
            for k in list(per_kind.keys()):
                per_kind[f"{k}_kept"] = sum(1 for e in kept if e.get("kind") == k)
            if removed_count:
                atomic_write_jsonl(self._path, kept)
            return {
                "removed": removed_count,
                "kept": len(kept),
                "per_kind": per_kind,
            }

    # ------------------------------------------------------------------
    # Test-only / advanced writers
    # ------------------------------------------------------------------

    def _write_index_entries(self, entries: list[dict[str, Any]]) -> None:
        """Overwrite the JSONL store with ``entries`` verbatim.

        Used by tests to pin ``created_at`` timestamps for deterministic
        ordering checks. Not intended for production writes — production
        paths always go through :meth:`store_conversation` /
        :meth:`store_decision` so the locking + max-cap invariants hold.
        """
        with self._lock:
            atomic_write_jsonl(self._path, list(entries))

    def _enforce_max_conversations(self, entries: list[dict[str, Any]]) -> None:
        """In-place: drop oldest conversation groups beyond MAX_CONVERSATIONS.

        Decision entries are never evicted by this method.
        """
        conv_index: dict[str, tuple[str, int]] = {}
        for idx, e in enumerate(entries):
            if e.get("kind") == "conversation":
                conv_index.setdefault(
                    self._conversation_id(e),
                    (str(e.get("created_at", "")), idx),
                )
        if len(conv_index) <= MAX_CONVERSATIONS:
            return
        # Newest groups by first_active timestamp, then original write order.
        sorted_ids = sorted(conv_index.items(), key=lambda kv: kv[1], reverse=True)
        keep_ids = {cid for cid, _ in sorted_ids[:MAX_CONVERSATIONS]}
        entries[:] = [
            e
            for e in entries
            if e.get("kind") != "conversation" or self._conversation_id(e) in keep_ids
        ]

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def load(self) -> list[dict[str, Any]]:
        """Load all entries (decisions + conversations) from the JSONL store."""
        if not self._path or not self._path.exists():
            return []
        rows: list[dict[str, Any]] = []
        for line in self._path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("Skipping malformed memory line")
                continue
            if isinstance(parsed, dict):
                rows.append(parsed)
        return rows

    def load_entries(self) -> list[dict[str, Any]]:
        """Load all decision entries."""
        return [e for e in self.load() if e.get("kind") == "decision"]

    @staticmethod
    def _visible_as_of(entry: dict[str, Any], as_of: str | None) -> bool:
        if not as_of:
            return True
        reflection_as_of = (entry.get("reflection") or {}).get("as_of")
        if not reflection_as_of:
            return False
        try:
            d1 = datetime.fromisoformat(reflection_as_of).date()
            d2 = datetime.fromisoformat(as_of).date()
            return d1 <= d2
        except (ValueError, TypeError):
            return False

    # ------------------------------------------------------------------
    # Outcome 闭环 (ADR-0035)
    # ------------------------------------------------------------------

    def resolve_pending(self, *, daily_store=None, horizons=None, benchmark: str | None = None) -> dict[str, Any]:
        """结算所有 pending decision 到 outcome (ADR-0035).

        Returns ``ResolverSummary`` dict-like: ``{resolved, errors, ...}``.
        单条失败不阻塞其他; 异常被吞, log warning.
        """
        # Lazy import: outcome_resolver import memory_agent → 避免循环
        from .outcome_resolver import (
            DEFAULT_BENCHMARK as _BM,
            DEFAULT_HORIZONS as _HZ,
            resolve_pending_outcomes,
        )
        return resolve_pending_outcomes(
            self,
            daily_store=daily_store,
            horizons=tuple(horizons) if horizons else _HZ,
            benchmark=benchmark or _BM,
        )


def create_memory_agent(llm: LLMClient):
    """Create Memory Agent node for System Agent context injection."""

    def memory_node(state: dict[str, Any]) -> dict[str, Any]:
        ticker = state.get("company_of_interest", "")
        trade_date = state.get("trade_date")
        store = MemoryStore()
        context = store.get_context(ticker, as_of=trade_date)
        entries = store.load_entries()
        # 最新在前 (与 get_context 的 reversed 一致): 喂给 roundtable 的应是
        # 最近 3 条同标的案例, 不是文件序最旧的 3 条.
        same_ticker = [
            e
            for e in reversed(entries)
            if e["ticker"] == ticker and not e.get("pending")
        ]

        from .contract import basic_self_check, build_node_audit_update

        recall = MemoryRecall(
            success_cases=[
                {
                    "date": e["date"],
                    "reasons": e.get("decision_data", {}).get("reasons", []),
                }
                for e in same_ticker[:3]
                if e["decision"] == "推荐"
            ],
            failure_cases=[
                {
                    "date": e["date"],
                    "reasons": e.get("decision_data", {}).get("objections", []),
                }
                for e in same_ticker[:3]
                if e["decision"] in ("拒绝", "观察")
            ],
            agent_accuracy={},
            historical_warnings=[],
            reasoning=f"召回 {sum(1 for e in same_ticker if e['decision'] == '推荐')} 成功, "
            f"{sum(1 for e in same_ticker if e['decision'] in ('拒绝', '观察'))} 失败",
        )

        return build_node_audit_update(
            sender="Memory Agent",
            memory_context=context,
            memory_recall=recall.model_dump(),
            evidence=[
                f"entries={len(entries)}",
                f"same_ticker_resolved={len(same_ticker)}",
            ],
            self_check=basic_self_check(
                evidence=[],
                passed_rules=["resolved_entries_only_recalled"],
                warnings=[] if context else ["无可用历史记忆"],
                confidence=len(same_ticker),
            ),
        )

    return memory_node
