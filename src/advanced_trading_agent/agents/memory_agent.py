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
from typing import Any, Callable

from ..config import config
from ..core.atomic_write import append_jsonl, atomic_write_jsonl
from ..llm.client import LLMClient
from .schemas import DecisionType, MemoryRecall, SystemDecision

logger = logging.getLogger(__name__)

OutcomeLoader = Callable[[dict[str, Any]], dict[str, Any] | None]

# Hard cap on the number of distinct conversation groups retained by the
# memory store. When the cap is exceeded, the oldest group (by first_active)
# is evicted to make room for the newest. Spec pinned at 50; tests
# (test_memory_agent_conversations.py) assert this exact value.
MAX_CONVERSATIONS = 50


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

    def resolve_pending(
        self,
        *,
        outcomes: dict[str, dict[str, Any]] | None = None,
        outcome_loader: OutcomeLoader | None = None,
        as_of: str | None = None,
        llm: LLMClient | None = None,
    ) -> list[dict[str, Any]]:
        """Phase B: resolve pending decisions with actual outcomes."""
        with self._lock:
            entries = self.load()
            resolved: list[dict[str, Any]] = []
            for entry in entries:
                if entry.get("kind") != "decision" or not entry.get("pending"):
                    continue
                outcome = self._find_outcome(entry, outcomes or {}, outcome_loader)
                if outcome is None:
                    continue
                reflection = self._build_reflection(
                    entry=entry,
                    outcome=outcome,
                    as_of=as_of or datetime.now().date().isoformat(),
                    llm=llm,
                )
                entry["pending"] = False
                entry["outcome"] = outcome
                entry["reflection"] = reflection
                entry["updated_at"] = datetime.now().isoformat()
                resolved.append(entry)
            if resolved:
                atomic_write_jsonl(self._path, entries)
        return resolved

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

    def recall_conversation(self, target: str = "", limit: int = 5) -> str:
        """Return recent conversation history filtered by target."""
        entries = [e for e in self.load() if e.get("kind") == "conversation"]
        if target:
            entries = [
                e
                for e in entries
                if target in str(e.get("target", ""))
                or target in str(e.get("question", ""))
            ]
        selected = entries[-limit:]
        if not selected:
            return ""
        lines = ["历史对话记忆（仅用于上下文，不代表回测验证）:"]
        for item in selected:
            lines.append(
                f"- {item.get('created_at', '')[:19]} "
                f"{item.get('target_type', '')}:{item.get('target', '')} "
                f"Q={item.get('question', '')[:80]} A={item.get('answer', '')[:120]}"
            )
        return "\n".join(lines)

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

    def _write_markdown_entries(self, entries: list[dict[str, Any]]) -> None:
        """Optional markdown mirror — currently a no-op alias of the JSONL writer.

        Some legacy callers used to write a human-readable ``.md`` mirror
        alongside the JSONL. We keep the seam so external tests / scripts
        don't break, but a single JSONL source of truth is enough.
        """
        self._write_index_entries(entries)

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
    def _find_outcome(
        entry: dict[str, Any],
        outcomes: dict[str, dict[str, Any]],
        outcome_loader: OutcomeLoader | None,
    ) -> dict[str, Any] | None:
        if outcome_loader is not None:
            return outcome_loader(entry)
        date_key = f"{entry.get('date', '')}|{entry.get('ticker', '')}"
        ticker_key = str(entry.get("ticker", ""))
        return outcomes.get(date_key) or outcomes.get(ticker_key)

    @staticmethod
    def _hit_decision(decision: str, outcome: dict[str, Any]) -> bool:
        excess = float(outcome.get("excess_return", 0) or 0)
        absolute = float(outcome.get("absolute_return", 0) or 0)
        if decision == "推荐":
            return excess > 0
        if decision == "拒绝":
            return excess <= 0 or absolute <= 0
        return abs(excess) <= 0.03

    def _build_reflection(
        self,
        *,
        entry: dict[str, Any],
        outcome: dict[str, Any],
        as_of: str,
        llm: LLMClient | None,
    ) -> dict[str, Any]:
        decision = str(entry.get("decision", ""))
        hit = self._hit_decision(decision, outcome)
        base = {
            "as_of": as_of,
            "hit": hit,
            "actual_horizon_days": outcome.get("horizon_days"),
            "absolute_return": outcome.get("absolute_return"),
            "excess_return": outcome.get("excess_return"),
            "lesson": self._deterministic_lesson(decision, hit, outcome),
        }
        if llm is None:
            return base
        prompt = (
            "请基于交易决策与事后收益做简洁复盘，只输出 JSON 字符串字段 lesson。"
            f"\n决策: {entry.get('decision_data', {})}"
            f"\n结果: {outcome}"
            f"\n是否命中: {hit}"
        )
        try:
            content = llm.chat(
                [
                    ("system", "你是交易系统复盘员，只做事后归因，不改写历史决策。"),
                    ("human", prompt),
                ]
            )
            parsed = json.loads(str(content))
            if isinstance(parsed, dict) and parsed.get("lesson"):
                base["lesson"] = str(parsed["lesson"])
        except Exception as e:
            logger.warning("LLM reflection failed, using deterministic lesson: %s", e)
        return base

    @staticmethod
    def _deterministic_lesson(decision: str, hit: bool, outcome: dict[str, Any]) -> str:
        excess = float(outcome.get("excess_return", 0) or 0)
        if hit:
            return f"{decision} 决策命中，事后超额收益 {excess:+.2%}。"
        return (
            f"{decision} 决策未命中，事后超额收益 {excess:+.2%}，后续同类信号需降权。"
        )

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
