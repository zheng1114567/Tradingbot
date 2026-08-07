"""Seed two demo conversations for visual testing of the memory drawer.

Run as: python -m scripts.seed_demo_conversations
"""

from __future__ import annotations

import advanced_trading_agent.config as cfg
from advanced_trading_agent.agents.memory_agent import MemoryStore


def main() -> None:
    path = cfg.config.get("memory_path")
    print(f"seeding into: {path}")
    store = MemoryStore()
    a_questions = [
        "半导体板块为什么今天这么弱？是不是因为海外出口管制又升级了？",
        "那中微公司和北方华创现在可以抄底吗？",
        "风险点主要是哪些？",
    ]
    for i, q in enumerate(a_questions):
        store.store_conversation(
            question=q,
            answer=f"关于「{q[:12]}...」的回复（条目 {i + 1}）。当前数据覆盖评分较高，可继续观察。",
            trade_date="2026-07-15",
            target_type="sector",
            target="半导体",
            conversation_id="conv-A",
        )
    b_questions = [
        "新能源车今天反弹怎么看",
        "宁德时代能买吗",
        "回测覆盖的胜率怎么样",
    ]
    for i, q in enumerate(b_questions):
        store.store_conversation(
            question=q,
            answer=f"关于「{q[:10]}...」的回复（条目 {i + 1}）。当前数据覆盖评分较高，可继续观察。",
            trade_date="2026-07-15",
            target_type="ticker",
            target="300750.SZ",
            conversation_id="conv-B",
        )
    print("list:")
    for it in store.list_conversations():
        print("  ", it["id"], "count:", it["count"], "title:", it["title"])


if __name__ == "__main__":
    main()
