"""完整链路观测 e2e — 真实 console 路径 (DataPrep 语义理解 + 圆桌 LLM 发言).

用法: .venv/Scripts/python scripts/e2e_observe_full.py "问题" [--date 2026-08-07]
输出: tmp_e2e_observe/<ts>/events.jsonl (全部 SSE 事件) +
      dataprep_trace.jsonl (DataPrep 工具+LLM 推理) +
      speeches.md (所有 agent 完整发言)
分析重点: agent 是否说\"数据缺失/数据不足\"、表格格式、数据来源、是否捏造。
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, "src")

import advanced_trading_agent.web.console as console


def main() -> int:
    argv = sys.argv[1:]
    question = argv[0] if argv else "分析今天医药板块的表现"
    trade_date = None
    if "--date" in argv:
        trade_date = argv[argv.index("--date") + 1]
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    outdir = f"tmp_e2e_observe/{ts}"
    os.makedirs(outdir, exist_ok=True)

    # ── DataPrep 语义理解 + 工具决策 (真实 LLM) ──
    from advanced_trading_agent.agents.data_prep_agent import DataPrepReactAgent
    from advanced_trading_agent.llm.client import LLMClient

    llm = LLMClient(provider="minimax", model="MiniMax-M3")
    prep = DataPrepReactAgent(llm=llm)
    t0 = time.time()
    report, trace = prep.prepare(
        question,
        trade_date=trade_date,
        domains={"market_hotspot", "sector_valuation", "etf_daily", "news"},
        semantic={"intent": "market_hotspot"},
    )
    with open(f"{outdir}/dataprep_trace.jsonl", "w", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "status": report.status if report else None,
                    "coverage_score": report.coverage_score if report else None,
                    "gaps": report.gaps if report else None,
                    "summary": report.summary if report else None,
                    "elapsed_s": round(time.time() - t0, 1),
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        for t in trace:
            f.write(json.dumps(t, ensure_ascii=False) + "\n")

    # ── 圆桌完整 SSE 事件 (LLM 发言/推理/工具) ──
    t0 = time.time()
    events = list(
        console.run_roundtable(
            question,
            trade_date=trade_date,
            provider="minimax",
            model="MiniMax-M3",
            api_key=os.environ.get("MINIMAX_API_KEY", ""),
        )
    )
    with open(f"{outdir}/events.jsonl", "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False, default=str) + "\n")

    # ── speeches.md: 所有 agent 完整发言 ──
    with open(f"{outdir}/speeches.md", "w", encoding="utf-8") as f:
        f.write(f"# 观测: {question} (交易日 {trade_date or 'auto'})\n\n")
        for e in events:
            if e.get("type") == "agent_speak" and e.get("text"):
                f.write(f"## {e.get('agent')}\n{e['text']}\n\n---\n\n")
            elif e.get("type") == "verdict":
                f.write(f"## VERDICT\n{e.get('text', '')}\n\n")
    print(f"done → {outdir}/ ({time.time()-t0:.0f}s)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
