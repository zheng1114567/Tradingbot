"""Reproduce the roundtable stream to find why DataPrep says insufficient."""
from __future__ import annotations

import json
import sys

sys.path.insert(0, "src")

from advanced_trading_agent.web.console import run_roundtable


def main() -> int:
    events: list[dict] = []
    for ev in run_roundtable(
        question="帮我找今天值得放进观察池的板块 ETF，并说明排除理由",
        trade_date=None,
        conversation_id="repro-001",
    ):
        events.append(ev)
        t = ev.get("type", "?")
        if t in ("intent_meta", "session_meta", "data_report", "error", "data_quality", "data_source"):
            print(f"[{t}] {json.dumps(ev, ensure_ascii=False, default=str)[:200]}", flush=True)
        elif t == "thinking_progress":
            print(f"[thinking] {ev.get('stage')}: {ev.get('message','')[:80]}", flush=True)
        elif t == "data_start":
            print(f"[data_start] scope={ev.get('data_scope')}", flush=True)
    with open("tmp_repro_events.jsonl", "w", encoding="utf-8") as f:
        for ev in events:
            f.write(json.dumps(ev, ensure_ascii=False, default=str) + "\n")
    errors = [e for e in events if e.get("type") == "error"]
    print(f"\n=== events={len(events)} errors={len(errors)} ===")
    for e in errors:
        print("ERROR:", e.get("message"))
    reports = [e for e in events if e.get("type") == "data_report"]
    if reports:
        r = reports[0].get("report", {})
        print("DataPrep status:", r.get("status"), "score:", r.get("coverage_score"))
        print("gaps:", r.get("gaps"))
        print("summary:", r.get("summary"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
