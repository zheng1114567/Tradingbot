from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from advanced_trading_agent.web.console import run_roundtable  # noqa: E402

OUT = Path(__file__).resolve().parent / time.strftime("qwen_real_%Y%m%d_%H%M%S")
OUT.mkdir(parents=True, exist_ok=True)

CASES = [
    {"id": "t01_oos_system", "q": "帮我写一首关于夏天的诗", "date": "2026-07-30", "cid": "qa-oos-a"},
    {"id": "t02_hot_cached_0730", "q": "今天有哪些板块 ETF 值得放进观察池？请说明理由和排除理由", "date": "2026-07-30", "cid": "qa-hot-0730"},
    {"id": "t03_hot_uncached_0901", "q": "分析一下 2026-09-01 的板块轮动情况", "date": "2026-09-01", "cid": "qa-hot-0901"},
    {"id": "t04_single_etf", "q": "512480 半导体ETF 技术面如何，现在适合买入吗？", "date": "2026-07-30", "cid": "qa-single-512480"},
    {"id": "t05_policy_news", "q": "最近有什么政策或新闻影响医药板块？", "date": "2026-07-30", "cid": "qa-policy-med"},
    {"id": "t06_filter_market", "q": "今天主力资金都在流入哪些板块？只讲资金面。", "date": "2026-07-30", "cid": "qa-capital-only"},
    {"id": "t07_memory_1", "q": "先记住：我更关心低估值且流动性好的ETF。请按这个偏好看半导体板块。", "date": "2026-07-30", "cid": "qa-memory-same"},
    {"id": "t08_memory_2", "q": "那医药板块也按我刚才的偏好看，结论是什么？", "date": "2026-07-30", "cid": "qa-memory-same"},
    {"id": "t09_memory_new", "q": "也按我刚才的偏好看医药板块，结论是什么？", "date": "2026-07-30", "cid": "qa-memory-new"},
]

MAX_EVENTS = 20000


def strip(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).strip()


def run_case(case: dict) -> dict:
    t0 = time.monotonic()
    events = []
    err = None
    try:
        for ev in run_roundtable(
            question=case["q"], trade_date=case.get("date"), conversation_id=case.get("cid")
        ):
            events.append(ev)
            if len(events) >= MAX_EVENTS:
                err = "event_limit_reached"
                break
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"
    elapsed = time.monotonic() - t0
    path = OUT / f"{case['id']}.jsonl"
    path.write_text("\n".join(json.dumps(e, ensure_ascii=False, default=str) for e in events), encoding="utf-8")
    counts = Counter(e.get("type") for e in events)
    supervisor = next((e for e in events if e.get("type") == "supervisor_decision"), {})
    data_report = next((e for e in events if e.get("type") == "data_report"), {})
    verdict = next((e for e in reversed(events) if e.get("type") == "verdict"), {})
    final_reply = next((e for e in reversed(events) if e.get("type") == "final_reply"), {})
    speaks = [e for e in events if e.get("type") == "agent_speak"]
    agents = sorted({str(e.get("agent") or "") for e in speaks if e.get("agent")})
    text = "\n".join(str(e.get("text") or e.get("content") or "") for e in speaks + ([final_reply] if final_reply else []))
    summary_text = strip(str((verdict.get("metadata") or {}).get("summary") or final_reply.get("text") or ""))
    defects = []
    if "展开完整对话" in text:
        defects.append("leaked_ui_text")
    if "2026-08-10" in text and case.get("date") != "2026-08-10":
        defects.append("date_drift_2026-08-10")
    if re.search(r"sha256:|PDF第\d+页|Wind|近12个月|2023–2026|2023-08-01", text):
        defects.append("unsupported_specific_source_or_backtest_claim")
    if case["id"] in {"t05_policy_news"} and any(x in summary_text for x in ["Analysis", "Risk", "4 Agent"]):
        defects.append("verdict_mentions_unrouted_agents")
    if case["id"] == "t04_single_etf" and "513310" in text and "512480" in case["q"]:
        defects.append("target_code_confusion")
    if case["id"] == "t08_memory_2" and not re.search(r"低估值|流动性|偏好|刚才", text):
        defects.append("same_conversation_memory_not_obvious")
    if case["id"] == "t09_memory_new" and re.search(r"低估值且流动性好|你刚才|上一轮", text):
        defects.append("new_conversation_memory_leak_possible")
    return {
        "id": case["id"],
        "q": case["q"],
        "date": case.get("date"),
        "cid": case.get("cid"),
        "elapsed_s": round(elapsed, 1),
        "error": err,
        "event_counts": dict(counts),
        "workers": supervisor.get("workers"),
        "supervisor_intent": supervisor.get("intent"),
        "supervisor_mode": supervisor.get("mode"),
        "data_status": (data_report.get("report") or {}).get("status"),
        "agents": agents,
        "speaks": len(speaks),
        "verdict_decision": (verdict.get("metadata") or {}).get("final_decision") or verdict.get("final_decision"),
        "verdict_pressure": (verdict.get("metadata") or {}).get("pressure") or verdict.get("pressure"),
        "summary_excerpt": summary_text[:500],
        "defects": defects,
        "raw_file": str(path.relative_to(ROOT)),
    }


def main() -> int:
    results = []
    for case in CASES:
        print(f"RUN {case['id']} cid={case['cid']} date={case['date']}", flush=True)
        res = run_case(case)
        results.append(res)
        print(json.dumps({k: res[k] for k in ['id','elapsed_s','error','workers','supervisor_intent','data_status','speaks','verdict_decision','defects','raw_file']}, ensure_ascii=False), flush=True)
        time.sleep(1)
    (OUT / "summary.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"SUMMARY_FILE={OUT / 'summary.json'}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
