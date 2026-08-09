"""审计修复 e2e 探针 — 单/多问题跑真实圆桌 (审计 Task 9 收尾验证).

用法:
  .venv/Scripts/python scripts/e2e_audit_probe.py [--date 2026-08-07] [question ...]
输出: tmp_e2e_fix/<ts>/<qid>.jsonl (全事件) + <qid>.md (报告摘要)
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, "src")

TOP_SECTORS = [
    {"sector": "证券", "score": 3.6, "change_pct": 0.0, "hotness": "weak",
     "note": "宽度=0 (涨幅≥3%成分股为0), 动量 1M 2.6/10"},
    {"sector": "半导体", "score": 8.0, "change_pct": 2.1, "hotness": "hot",
     "note": "涨停 3 只, 主力净流入 +2.3亿"},
    {"sector": "医药", "score": 6.0, "change_pct": 1.2, "hotness": "mid",
     "note": "首板 2 只, 净流入 +0.8亿"},
]

ETF_POOL = [
    {"code": "513090.SH", "name": "香港证券ETF", "sector": "证券",
     "amount": 29.99e8, "premium_discount": 0.0034, "change_pct": 0.0},
    {"code": "512480.SH", "name": "半导体ETF", "sector": "半导体",
     "amount": 18.5e8, "premium_discount": 0.0012, "change_pct": 2.1},
    {"code": "513310.SH", "name": "中韩半导体ETF", "sector": "半导体",
     "amount": 161.95e8, "premium_discount": 0.0008, "change_pct": 3.4},
    {"code": "512010.SH", "name": "医药ETF", "sector": "医药",
     "amount": 6.2e8, "premium_discount": -0.0005, "change_pct": 1.2},
]

GAINERS = [
    {"code": "688111.SH", "name": "半导体龙头", "change_pct": 5.2, "sector": "半导体"},
    {"code": "600570.SH", "name": "金融科技", "change_pct": 3.1, "sector": "证券"},
]

QUESTIONS = {
    # q6 审计场景: 纯信息类 → info_only (event+market), 不产出推荐, 无伪造
    "info_policy_news": "最近有什么政策或新闻影响医药板块？",
    # q5 审计场景: 双代码实体绑定 — 禁止 512480/513310 混用
    "entity_binding": "对比 512480.SH 和 513310.SH 哪个半导体 ETF 更值得买入？",
    # 决策类: 必含 risk (full_analysis)
    "decision_hotspot": "今天哪些板块值得关注，帮我选出观察池",
}


def _qid(name: str) -> str:
    return name


async def run_one(rt, name: str, question: str, trade_date: str, outdir: str) -> dict:
    events: list[tuple[str, object]] = []
    t0 = time.time()
    result = None
    try:
        async for kind, payload in rt.run_stream(
            question=question,
            trade_date=trade_date,
            top_sectors=TOP_SECTORS,
            gainers=GAINERS,
            etf_pool=ETF_POOL,
            conversation_id=f"e2e-{name}",
        ):
            events.append((kind, payload))
            if kind == "result":
                result = payload
    except Exception as exc:  # noqa: BLE001
        print(f"!!! {name} RAISED {type(exc).__name__}: {exc}", flush=True)
    elapsed = int(time.time() - t0)
    with open(f"{outdir}/{name}.jsonl", "w", encoding="utf-8") as f:
        for kind, payload in events:
            if kind == "result":
                _p = getattr(payload, "to_summary_dict", lambda: {"_note": str(payload)})()
            else:
                _p = payload
            f.write(
                json.dumps(
                    {"kind": kind, "payload": _p}, ensure_ascii=False, default=str
                )
                + "\n"
            )
    with open(f"{outdir}/{name}.md", "w", encoding="utf-8") as f:
        f.write(f"# {name} · {question}\n交易日: {trade_date} · 耗时: {elapsed}s\n\n")
        if result is not None:
            f.write(
                f"mode={getattr(result, 'mode', '')} · "
                f"final_decision={getattr(result, 'final_decision', '')} · "
                f"pressure={getattr(result, 'pressure', '')} · "
                f"tool_calls_total={getattr(result, 'tool_calls_total', 0)} · "
                f"data_status={dict(getattr(result, 'data_status', {}))} · "
                f"evidence_gate={list(getattr(result, 'evidence_gate_violations', []))} · "
                f"warnings={list(result.warnings or [])}\n\n"
            )
            f.write(
                "## etf_recommendations\n"
                + json.dumps([r.to_dict() for r in result.etf_recommendations], ensure_ascii=False)
                + "\n\n"
            )
        for kind, payload in events:
            if kind == "supervisor_decision":
                f.write("## supervisor_decision\n" + json.dumps(payload, ensure_ascii=False) + "\n\n")
        f.write("## 发言 (speak)\n")
        for kind, payload in events:
            if kind == "speak" and isinstance(payload, dict) and payload.get("text"):
                f.write(f"### {payload.get('agent')}\n{payload['text']}\n\n---\n\n")
    print(f"done {name} in {elapsed}s", flush=True)
    return {"name": name, "elapsed": elapsed, "events": events, "result": result}


async def main() -> int:
    argv = sys.argv[1:]
    trade_date = "2026-08-07"
    if argv and argv[0] == "--date":
        trade_date = argv[1]
        argv = argv[2:]
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    outdir = f"tmp_e2e_fix/{ts}"
    os.makedirs(outdir, exist_ok=True)

    from advanced_trading_agent.roundtable.market_hotspot import (
        MarketHotspotRoundtable,
    )

    rt = MarketHotspotRoundtable(provider="minimax", model="MiniMax-M3")

    names = argv or list(QUESTIONS)
    summary = []
    for name in names:
        question = QUESTIONS.get(name, name)
        print(f"▶ {name}: {question}", flush=True)
        summary.append(await run_one(rt, name, question, trade_date, outdir))

    with open(f"{outdir}/SUMMARY.md", "w", encoding="utf-8") as f:
        f.write("# e2e 摘要\n\n")
        for s in summary:
            f.write(f"- {s['name']}: {s['elapsed']}s\n")
    print(f"\n全部完成 → {outdir}/", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
