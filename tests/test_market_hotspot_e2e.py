"""End-to-end live test for market hotspot roundtable (chat-first contract).

Sends a real two-step request to the running console (port 8771):
  POST /api/v1/roundtable/run  (JSON accept) -> conversation_id
  GET  /api/v1/roundtable/stream?conversation_id=...  (SSE)
and asserts the front-end SSE contract:
  1. >= 4 agent_evidence events covering market / analysis / risk roles
  2. a verdict event whose sources include a 5XXXXX.SH or 1XXXXX.SZ code
  3. verdict reasoning contains "不构成交易建议"
  4. a final_reply event
  5. total elapsed < 300s
"""

import json
import os
import re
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


def _sse_events(url: str, headers: dict, timeout: int) -> list[dict]:
    events: list[dict] = []
    _t0 = time.monotonic()
    req = request.Request(url, method="GET", headers=headers)
    with request.urlopen(req, timeout=timeout) as resp:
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
                    print(
                        f"[{time.monotonic() - _t0:6.1f}] {ev.get('type', '?'):<22}",
                        flush=True,
                    )
    return events


def main() -> int:
    started = time.time()
    cid = f"conv-e2e-{uuid.uuid4().hex[:8]}"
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
    print(f"accepted conversation_id={cid}", flush=True)
    events = _sse_events(f"{BASE}/stream?conversation_id={cid}", {}, 300)

    elapsed = time.time() - started
    print(f"\n=== total {elapsed:.1f}s, {len(events)} events ===", flush=True)

    # 1. 4+ agent_evidence events with expected roles
    evidences = [e for e in events if e.get("type") == "agent_evidence"]
    roles = {e.get("role", "") for e in evidences}
    print(f"agent_evidence count: {len(evidences)}; roles: {roles}")
    assert len(evidences) >= 4, f"expected >=4 agent_evidence, got {len(evidences)}"
    for expected in ("market", "analysis", "risk"):
        assert expected in roles, f"missing role {expected} in {roles}"

    # 2. verdict with at least one valid ETF source code
    verdicts = [e for e in events if e.get("type") == "verdict"]
    assert verdicts, "no verdict event"
    v = verdicts[0]
    sources = v.get("sources") or []
    codes = [s.get("text", "") for s in sources if isinstance(s, dict)]
    valid = any(re.match(r"^(5\d{5}\.SH|1\d{5}\.SZ)", c) for c in codes)
    print(f"verdict sources: {len(sources)}")
    assert valid, f"no valid ETF code in verdict sources: {sources}"

    # 3. disclaimer lives in the verdict reasoning
    assert "不构成交易建议" in (v.get("reasoning") or ""), v.get("reasoning", "")[:200]

    # 4. final_reply present
    finals = [e for e in events if e.get("type") == "final_reply"]
    assert finals, "no final_reply event"
    print(f"final_reply summary: {(finals[0].get('summary') or '')[:80]}")

    # 5. elapsed
    assert elapsed < 300, f"elapsed {elapsed:.1f}s exceeds 300s"
    print(f"elapsed: {elapsed:.1f}s")

    with open("tmp_market_hotspot_e2e.jsonl", "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    print("saved tmp_market_hotspot_e2e.jsonl")

    print("\n=== PASS ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
