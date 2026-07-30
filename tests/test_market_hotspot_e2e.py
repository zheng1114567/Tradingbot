"""End-to-end live test for market hotspot roundtable.

Sends a real SSE POST to the running console (port 8771), captures events,
and asserts:
  1. >= 4 agent_speak events (from Market/Analysis/Auditor/Risk)
  2. exactly 1 etf_recommendation event
  3. the recommendation includes a code matching 5XXXXX.SH or 1XXXXX.SZ
  4. the verdict text contains "不构成交易建议"
  5. total elapsed < 300s
"""
import json
import os
import re
import sys
import time
from urllib import request
from urllib.error import HTTPError

import pytest

pytestmark = [pytest.mark.network, pytest.mark.e2e]

DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
if not DEEPSEEK_API_KEY:
    pytest.skip("DEEPSEEK_API_KEY not set; live E2E test skipped", allow_module_level=True)

URL = "http://127.0.0.1:8771/api/rt"
PAYLOAD = {
    "q": "市场热点",
    "trade_date": "2026-07-30",
    "live_confirmed": True,
    "provider": "deepseek",
    "model": "deepseek-chat",
    "api_key": DEEPSEEK_API_KEY,
}


def main() -> int:
    started = time.time()
    body = json.dumps(PAYLOAD).encode("utf-8")
    req = request.Request(
        URL,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    events: list[dict] = []
    last_event_at = started
    try:
        with request.urlopen(req, timeout=300) as resp:
            buf = b""
            while True:
                chunk = resp.read(4096)
                if not chunk:
                    break
                last_event_at = time.time()
                buf += chunk
                while True:
                    sep = buf.find(b"\n\n")
                    if sep < 0:
                        break
                    block = buf[: sep + 2].decode("utf-8", errors="replace")
                    buf = buf[sep + 2:]
                    for line in block.splitlines():
                        if not line.startswith("data: "):
                            continue
                        try:
                            ev = json.loads(line[6:])
                        except json.JSONDecodeError:
                            continue
                        events.append(ev)
                        elapsed = time.time() - started
                        print(
                            f"[{elapsed:6.1f}s] {ev.get('type','?'):<28} "
                            f"agent={ev.get('agent','')[:24]:<24} "
                            f"len={len(str(ev.get('text','')))}",
                            flush=True,
                        )
    except HTTPError as e:
        print(f"HTTP {e.code}: {e.reason}", file=sys.stderr)
        body = e.read().decode("utf-8", errors="replace")
        print(body, file=sys.stderr)
        return 2

    elapsed = time.time() - started
    print(f"\n=== total {elapsed:.1f}s, {len(events)} events ===", flush=True)

    # 1. 4+ agent_speak events
    agent_speaks = [e for e in events if e.get("type") == "agent_speak"]
    sources = {e.get("agent", "") for e in agent_speaks}
    print(f"agent_speak count: {len(agent_speaks)}; distinct agents: {sources}")
    assert len(agent_speaks) >= 4, f"expected >=4 agent_speak, got {len(agent_speaks)}"
    expected_agents = {"Market Agent", "Analysis Agent", "Auditor Agent", "Risk Agent"}
    missing = expected_agents - sources
    assert not missing, f"missing agents: {missing}"

    # 2. etf_recommendation event present
    etf_events = [e for e in events if e.get("type") == "etf_recommendation"]
    print(f"etf_recommendation events: {len(etf_events)}")
    assert len(etf_events) == 1, f"expected 1 etf_recommendation, got {len(etf_events)}"
    etf_ev = etf_events[0]
    items = etf_ev.get("items") or []
    print(f"  items: {len(items)}; codes: {[i.get('code') for i in items]}")
    print(f"  disclaimer: {etf_ev.get('disclaimer','')!r}")

    # 3. at least one valid ETF code
    valid = [i for i in items if re.match(r"^5\d{5}\.SH$", str(i.get("code", "")))
             or re.match(r"^1\d{5}\.SZ$", str(i.get("code", "")))]
    assert valid, f"no valid ETF code in {items}"
    print(f"  valid codes: {[i.get('code') for i in valid]}")

    # 4. disclaimer
    disclaimer_text = etf_ev.get("disclaimer", "")
    assert "不构成交易建议" in disclaimer_text, disclaimer_text
    verdict_events = [e for e in events if e.get("type") == "verdict"]
    assert verdict_events, "no verdict event"
    verdict_text = verdict_events[0].get("text", "")
    assert "不构成交易建议" in verdict_text, verdict_text
    print("verdict disclaimer: OK")

    # 5. elapsed
    assert elapsed < 300, f"elapsed {elapsed:.1f}s exceeds 300s"
    print(f"elapsed: {elapsed:.1f}s")

    # Save full SSE stream for inspection
    with open("tmp_market_hotspot_e2e.jsonl", "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    print("saved tmp_market_hotspot_e2e.jsonl")

    print("\n=== PASS ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
