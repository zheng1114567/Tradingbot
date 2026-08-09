"""Run a real roundtable with cached inputs, capture all events + full speeches.

Usage: .venv/Scripts/python scripts/run_roundtable_probe.py
Outputs: tmp_roundtable_probe.jsonl (all events) + tmp_roundtable_probe.md (speeches)
"""
from __future__ import annotations

import asyncio
import json
import sys
from datetime import date

sys.path.insert(0, "src")

from advanced_trading_agent.roundtable.market_hotspot import MarketHotspotRoundtable

# Realistic cached inputs (2026-07-30/08-07 style). Use sector-level facts observed
# in the prod run: 证券 momentum weak, width=0; plus a couple of other sectors.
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
    {"code": "512010.SH", "name": "医药ETF", "sector": "医药",
     "amount": 6.2e8, "premium_discount": -0.0005, "change_pct": 1.2},
]

GAINERS = [
    {"code": "688111.SH", "name": "半导体龙头", "change_pct": 5.2, "sector": "半导体"},
    {"code": "600570.SH", "name": "金融科技", "change_pct": 3.1, "sector": "证券"},
]


async def main() -> int:
    trade_date = "2026-08-07"
    rt = MarketHotspotRoundtable(provider="qwen", model="qwen-plus")
    events: list[tuple[str, object]] = []
    try:
        async for kind, payload in rt.run_stream(
            question="分析一下证券板块今天的表现，看看是否值得关注",
            trade_date=trade_date,
            top_sectors=TOP_SECTORS,
            gainers=GAINERS,
            etf_pool=ETF_POOL,
            conversation_id="probe-20260807-001",
        ):
            events.append((kind, payload))
            ts = getattr(payload, "get", lambda *a, **k: payload)
            print(f"[{kind}] {json.dumps(payload, ensure_ascii=False)[:160]}" if not isinstance(payload, tuple) else f"[{kind}]", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"\n!!! ROUNDTABLE RAISED: {type(exc).__name__}: {exc}", flush=True)
        # still dump what we have
    # persist
    with open("tmp_roundtable_probe.jsonl", "w", encoding="utf-8") as f:
        for kind, payload in events:
            rec = {"kind": kind, "payload": payload}
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    # build markdown transcript of full speeches
    md_lines: list[str] = []
    for kind, payload in events:
        if kind not in ("speak", "thought", "tool_call", "supervisor_decision", "result"):
            continue
        md_lines.append(f"## {kind}")
        if isinstance(payload, dict):
            for k in ("agent", "seat_id", "round", "stance", "final_decision", "pressure"):
                if payload.get(k):
                    md_lines.append(f"- {k}: {payload[k]}")
            text = payload.get("text") or payload.get("content") or payload.get("reasoning") or ""
            md_lines.append(text)
        else:
            md_lines.append(str(payload))
        md_lines.append("")
    with open("tmp_roundtable_probe.md", "w", encoding="utf-8") as f:
        f.write("\n".join(md_lines))
    speaks = [p for k, p in events if k == "speak"]
    print(f"\n=== events: {len(events)}, speaks: {len(speaks)} ===")
    print("saved tmp_roundtable_probe.jsonl + tmp_roundtable_probe.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
