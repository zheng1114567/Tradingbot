"""Debug: run the market hotspot e2e and save all events to JSONL."""
import json
import os
import sys
import time
from urllib import request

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
        URL, data=body, method="POST",
        headers={"Content-Type": "application/json"},
    )
    events: list[dict] = []
    with request.urlopen(req, timeout=450) as resp:
        buf = b""
        while True:
            chunk = resp.read(4096)
            if not chunk:
                break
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
                    print(f"[{elapsed:6.1f}s] {ev.get('type','?'):<26} agent={str(ev.get('agent',''))[:22]:<22}", flush=True)

    elapsed = time.time() - started
    print(f"\n=== total {elapsed:.1f}s, {len(events)} events ===", flush=True)

    # Save the events to JSONL
    with open("tmp_market_hotspot_debug.jsonl", "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    print(f"saved tmp_market_hotspot_debug.jsonl ({len(events)} events)")

    # Print all auditor content
    for i, e in enumerate(events):
        if e.get("type") == "agent_speak" and e.get("agent") == "Auditor Agent":
            print(f"\n=== Auditor Agent event #{i} ===")
            print(e.get("text", "")[:2000])

    # Print etf_recommendation details
    for i, e in enumerate(events):
        if e.get("type") == "etf_recommendation":
            print(f"\n=== etf_recommendation event #{i} ===")
            print(json.dumps(e, ensure_ascii=False, indent=2)[:1500])

    return 0


if __name__ == "__main__":
    sys.exit(main())
