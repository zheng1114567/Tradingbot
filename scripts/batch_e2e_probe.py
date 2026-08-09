"""E2E probe v2: 支持指定历史/未来日期 + 完整保存聊天记录.

用法:
  python scripts/batch_e2e_probe.py q1 [--date 2026-07-30]
  python scripts/batch_e2e_probe.py all
  python scripts/batch_e2e_probe.py q9 --date 2026-08-05

输出:
  tmp_e2e_<qid>_<date>.jsonl  — 全部事件 (含完整 agent 发言)
  tmp_e2e_<qid>_<date>.md     — 完整聊天记录 (人读)
  tmp_e2e_summary.jsonl       — 汇总行
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, "src")

from advanced_trading_agent.web.console import run_roundtable

QUESTIONS = [
    ("q1", "今天有哪些板块 ETF 值得放进观察池？请说明理由和排除理由"),
    ("q2", "帮我找今天值得放进观察池的板块 ETF，并说明排除理由"),
    ("q3", "证券板块今天怎么样，值得关注吗？"),
    ("q4", "半导体板块最近强势吗，适合现在介入吗？"),
    ("q5", "512480 半导体ETF 技术面如何，现在适合买入吗？"),
    ("q6", "最近有什么政策或新闻影响医药板块？"),
    ("q7", "今天主力资金都在流入哪些板块？"),
    ("q8", "那相比之下新能源板块呢？"),
    ("q9", "分析一下 2026-08-05 的板块轮动情况"),
    ("q10", "近期哪些板块 ETF 有流动性风险或估值过高，需要避开？"),
]

OUT = Path("tmp_e2e")
OUT.mkdir(exist_ok=True)


def _strip_tags(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s or "")


def _parse_args(argv: list[str]) -> tuple[list[tuple[str, str]], str | None]:
    args = list(argv)
    date = None
    if "--date" in args:
        i = args.index("--date")
        date = args[i + 1]
        del args[i : i + 2]
    sel = args[0] if args else "q1"
    if sel == "all":
        qs = QUESTIONS
    else:
        qs = [q for q in QUESTIONS if q[0] == sel]
        if not qs:
            print(f"unknown qid: {sel}; available: {[q[0] for q in QUESTIONS]}")
            sys.exit(2)
    return qs, date


def _collect(q: str, date: str | None, cid: str) -> tuple[list[dict], float]:
    t0 = time.monotonic()
    events: list[dict] = []
    try:
        for ev in run_roundtable(question=q, trade_date=date, conversation_id=cid):
            events.append(ev)
    except Exception as exc:  # noqa: BLE001
        print(f"[{cid}] RAISED {type(exc).__name__}: {exc}", flush=True)
    return events, time.monotonic() - t0


def _summarize(qid: str, q: str, events: list[dict], elapsed: float) -> dict:
    td = ""
    dp_status = ""
    dp_gaps: list[str] = []
    dp_summary = ""
    workers: list[str] = []
    speaks = [e for e in events if e.get("type") in ("agent_speak", "speak")]
    errors = [e for e in events if e.get("type") == "error"]
    for e in events:
        if e.get("type") in ("intent_meta", "session_meta") and e.get("trade_date"):
            td = str(e.get("trade_date") or td)
        if e.get("type") == "data_report":
            r = e.get("report") or {}
            dp_status = r.get("status") or ""
            dp_gaps = list(r.get("gaps") or [])
            dp_summary = str(r.get("summary") or "")[:80]
        if e.get("type") == "supervisor_decision":
            workers = list(e.get("workers") or [])

    agent_texts: dict[str, str] = {}
    for e in speaks:
        agent = str(e.get("agent") or "")
        txt = str(e.get("text") or e.get("content") or e.get("summary") or "")
        agent_texts[agent] = agent_texts.get(agent, "") + "\n" + txt
    missing_marks = sum(a.count("[数据缺失") for a in agent_texts.values())
    has_tables = sum(1 for a in agent_texts.values() if "|---|---" in a)
    err_msgs = [str(e.get("message", ""))[:100] for e in errors]
    return {
        "qid": qid, "q": q, "td": td, "elapsed_s": round(elapsed, 1),
        "dp_status": dp_status, "dp_gaps": dp_gaps, "dp_summary": dp_summary,
        "workers": workers, "speaks": len(speaks),
        "missing_marks": missing_marks, "has_tables": has_tables,
        "errors": err_msgs,
        "agents": {k: _strip_tags(v) for k, v in agent_texts.items()},
    }


def _write_md(qid: str, date: str | None, q: str, result: dict) -> Path:
    md_path = OUT / f"{qid}_{date or 'none'}.md"
    lines = [
        f"# {qid} · {q}",
        f"交易日: {result['td']} · DataPrep: {result['dp_status']} · 耗时: {result['elapsed_s']}s",
        f"workers: {result['workers']} · speaks: {result['speaks']} · [数据缺失]×{result['missing_marks']} · 表格×{result['has_tables']}",
        "",
    ]
    for agent, text in (result.get("agents") or {}).items():
        lines += [f"## {agent}", "", text.strip(), ""]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path


def main() -> int:
    qs, date = _parse_args(sys.argv[1:])
    all_summaries: list[dict] = []
    for qid, q in qs:
        cid = f"e2e-{qid}-{date or 'none'}-{int(time.time())}"
        events, elapsed = _collect(q, date, cid)
        result = _summarize(qid, q, events, elapsed)
        all_summaries.append(result)
        # 完整事件 + 人读记录
        (OUT / f"{qid}_{date or 'none'}.jsonl").write_text(
            "\n".join(json.dumps(e, ensure_ascii=False, default=str) for e in events),
            encoding="utf-8",
        )
        md_path = _write_md(qid, date, q, result)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        print(f"  -> {md_path}", flush=True)
        time.sleep(1)

    with open("tmp_e2e_summary.jsonl", "w", encoding="utf-8") as f:
        for r in all_summaries:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    print("\n=== SUMMARY ===")
    for r in all_summaries:
        flag = ""
        if r["dp_status"] == "insufficient":
            flag = " ❌ DataPrep insufficient"
        elif r["errors"]:
            flag = " ❌ errors"
        elif r["speaks"] <= 1:
            flag = " ❌ 只有拒答/无发言"
        print(
            f"[{r['qid']}] td={r['td']} dp={r['dp_status'] or '—':<12} "
            f"w={len(r['workers'])} speaks={r['speaks']} "
            f"missing={r['missing_marks']} tbl={r['has_tables']}{flag}  {r['q'][:24]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
