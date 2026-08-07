"""Debug: run the market hotspot e2e (chat-first two-step) and save events to JSONL."""

import json
import os
import sys
import time
import uuid
from urllib import request
from urllib.error import HTTPError

import pytest

pytestmark = [pytest.mark.network, pytest.mark.e2e]

DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
if not DEEPSEEK_API_KEY:
    pytest.skip(
        "DEEPSEEK_API_KEY not set; live E2E test skipped", allow_module_level=True
    )

BASE = "http://127.0.0.1:8771/api/v1/roundtable"


def main() -> int:
    started = time.time()
    cid = f"conv-e2e-save-{uuid.uuid4().hex[:8]}"
    body = json.dumps(
        {
            "message": "市场热点",
            "trade_date": "2026-07-30",
            "provider": "deepseek",
            "model": "deepseek-chat",
            "conversation_id": cid,
        }
    ).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "X-LLM-API-Key": DEEPSEEK_API_KEY,
    }
    try:
        req = request.Request(f"{BASE}/run", data=body, method="POST", headers=headers)
        with request.urlopen(req, timeout=30) as resp:
            accept = json.loads(resp.read().decode("utf-8"))
    except HTTPError as e:
        print(f"POST {e.code}: {e.reason}", file=sys.stderr)
        print(e.read().decode("utf-8", errors="replace"), file=sys.stderr)
        return 2
    cid = accept.get("data", {}).get("conversation_id") or cid

    events: list[dict] = []
    stream_url = f"{BASE}/stream?conversation_id={cid}"
    with request.urlopen(
        request.Request(stream_url, method="GET"), timeout=450
    ) as resp:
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
                buf = buf[sep + 2 :]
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
                        f"[{elapsed:6.1f}s] {ev.get('type', '?'):<24} "
                        f"role={str(ev.get('role', ''))[:22]:<22}",
                        flush=True,
                    )

    elapsed = time.time() - started
    print(f"\n=== total {elapsed:.1f}s, {len(events)} events ===", flush=True)

    with open("tmp_market_hotspot_debug.jsonl", "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    print(f"saved tmp_market_hotspot_debug.jsonl ({len(events)} events)")

    # Print all agent_evidence summaries
    for i, e in enumerate(events):
        if e.get("type") == "agent_evidence":
            print(f"\n=== agent_evidence #{i} role={e.get('role')} ===")
            print((e.get("summary") or "")[:2000])

    # Print verdict sources
    for i, e in enumerate(events):
        if e.get("type") == "verdict":
            print(f"\n=== verdict event #{i} ===")
            print(json.dumps(e, ensure_ascii=False, indent=2)[:1500])

    return 0


if __name__ == "__main__":
    sys.exit(main())
