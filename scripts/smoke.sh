#!/usr/bin/env bash
set -euo pipefail

# Git Bash launched from PowerShell may inherit a Windows-only PATH. Ensure
# POSIX tools used below (date/sleep/curl/grep) are discoverable.
if [ -d "/usr/bin" ]; then
    export PATH="/usr/bin:/bin:$PATH"
fi

# ════════════════════════════════════════════════════════════
# 钱盾·圆桌 e2e 烟测
# 验证：1) web 起来  2) /healthz 通  3) /readyz 通  4) /api/v1/system/metrics 通
# 跨平台：Windows (Git Bash) + Linux + macOS
# 配套：docs/LAUNCH.md § 1.1, docs/research/launch-readiness-2026-07-31.md
# ════════════════════════════════════════════════════════════

# ── 参数 ──
HOST="${ATA_WEB_HOST:-127.0.0.1}"
PORT="${ATA_WEB_PORT:-8767}"
BASE_URL="http://${HOST}:${PORT}"
TIMEOUT="${SMOKE_TIMEOUT:-30}"
STARTUP_WAIT="${SMOKE_STARTUP_WAIT:-5}"
# v7: ATA_WEB_AUTH_TOKEN 已删除 (开源项目不要求)

# ── 烟测运行目录：不要依赖用户 home 目录可写 ──
SMOKE_DIR="${ATA_SMOKE_DIR:-data/smoke}"
mkdir -p "$SMOKE_DIR/cache" "$SMOKE_DIR/results"
export ATA_MEMORY_PATH="${ATA_MEMORY_PATH:-$SMOKE_DIR/memory.jsonl}"
export ATA_DATA_CACHE_DIR="${ATA_DATA_CACHE_DIR:-$SMOKE_DIR/cache}"
export ATA_RESULTS_DIR="${ATA_RESULTS_DIR:-$SMOKE_DIR/results}"

# ── 颜色 ──
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m'

pass() { echo -e "${GREEN}✓ $1${NC}"; }
fail() { echo -e "${RED}✗ $1${NC}"; exit 1; }
info() { echo -e "${YELLOW}→ $1${NC}"; }

# ── 跨平台 Python venv 路径探测 ──
if [ -x ".venv/Scripts/python.exe" ]; then
    PYTHON=".venv/Scripts/python.exe"      # Windows (Git Bash / MSYS)
elif [ -x ".venv/bin/python" ]; then
    PYTHON=".venv/bin/python"              # Linux / macOS
else
    PYTHON="python"                        # 兜底：系统 python
fi

# ── 端口预清：如果上一轮 smoke / web 进程没干净退出，释放 $PORT ──
if command -v lsof >/dev/null 2>&1; then
    STALE_PIDS="$(lsof -ti :"$PORT" 2>/dev/null || true)"
    if [ -n "$STALE_PIDS" ]; then
        info "Port $PORT busy (PIDs: $STALE_PIDS); terminating stale process(es)"
        # shellcheck disable=SC2086
        kill -9 $STALE_PIDS 2>/dev/null || true
        sleep 0.5
    fi
elif command -v fuser >/dev/null 2>&1; then
    if fuser "$PORT/tcp" >/dev/null 2>&1; then
        info "Port $PORT busy; fuser -k"
        fuser -k "$PORT/tcp" 2>/dev/null || true
        sleep 0.5
    fi
fi

# ── 1. 启动 web console（后台） ──
info "Preflight check (provider / api key / data dirs)"
PREFLIGHT_ARGS=("scripts/preflight_check.py" "--no-color")
if [ "${SMOKE_STRICT:-0}" = "1" ]; then
    PREFLIGHT_ARGS+=("--strict")
fi
if ! "$PYTHON" "${PREFLIGHT_ARGS[@]}"; then
    rc=$?
    if [ "$rc" = "1" ]; then
        fail "preflight 有 ERROR, 烟测直接退出 (修 .env 后再跑)"
    else
        fail "preflight --strict 下有 WARN (SMOKE_STRICT=0 可放宽)"
    fi
fi
pass "preflight 通过"

info "Starting web console at $BASE_URL (python=$PYTHON)"
"$PYTHON" -m advanced_trading_agent.web.console --host "$HOST" --port "$PORT" &
PID=$!
trap 'kill "$PID" 2>/dev/null || true' EXIT

# 等待启动
info "Waiting ${STARTUP_WAIT}s for startup..."
sleep "$STARTUP_WAIT"

# ── 2. /healthz ──
info "Test: /healthz"
if curl -sf --max-time "$TIMEOUT" "$BASE_URL/healthz" > /dev/null; then
  pass "/healthz returns 200"
else
  fail "/healthz failed"
fi

# ── 3. /readyz ──
info "Test: /readyz"
if curl -sf --max-time "$TIMEOUT" "$BASE_URL/readyz" | grep -Eq '"ok"[[:space:]]*:[[:space:]]*true'; then
  pass "/readyz ok"
else
  fail "/readyz not ready"
fi

# ── 4. /api/v1/system/metrics (无 auth, v7 开放) ──
info "Test: /api/v1/system/metrics"
if curl -sf --max-time "$TIMEOUT" "$BASE_URL/api/v1/system/metrics" | grep -q "process_start_time_seconds"; then
  pass "/api/v1/system/metrics returns Prometheus format"
else
  fail "/api/v1/system/metrics format wrong"
fi

# ── 5. / 主页 ──
info "Test: /"
if curl -sf --max-time "$TIMEOUT" "$BASE_URL/" | grep -q "钱盾"; then
  pass "/ returns HTML"
else
  fail "/ failed"
fi

# ── 6. OpenAPI (可选) ──
if curl -sf --max-time "$TIMEOUT" "$BASE_URL/openapi.json" > /dev/null 2>&1; then
  pass "/openapi.json available"
else
  info "/openapi.json not available (Layer 1-E 还没启 OpenAPI)"
fi

# ── 7. GraphFlow 圆桌契约（deterministic, no LLM/network） ──
info "Test: GraphFlow roundtable contract"
if "$PYTHON" - <<'PY'
from unittest.mock import MagicMock

from advanced_trading_agent.roundtable.base_autogen_roundtable import _is_moderator_final_json
from advanced_trading_agent.roundtable.market_hotspot_autogen import MarketHotspotAutogenRoundtable


class Msg:
    def __init__(self, source, content):
        self.source = source
        self.content = content


assert _is_moderator_final_json([
    Msg("Auditor_Agent", '{"final_decision":"WATCH","pressure":"neutral"}')
]) is True
assert _is_moderator_final_json([
    Msg("System_Moderator", '{"final_decision":"RECOMMEND"}')
]) is False

client = MagicMock()
client.model_info = {
    "function_calling": True,
    "json_output": True,
    "vision": False,
    "family": "unknown",
}
rt = MarketHotspotAutogenRoundtable(max_turns=8)
agents = rt._build_agents(
    client,
    question="市场热点",
    trade_date="2026-08-07",
    top_sectors=[],
    gainers=[],
    etf_pool=[],
)
assert [a.name for a in agents] == [
    "Market_Agent",
    "Analysis_Agent",
    "Event_Agent",
    "Risk_Agent",
    "Auditor_Agent",
]
contract = rt._build_moderator_contract()
assert "final_decision" in contract
assert "pressure" in contract
PY
then
  pass "GraphFlow contract: five seats + structured termination"
else
  fail "GraphFlow roundtable contract failed"
fi

# Sprint 0 T8: envelope summary guard (ADR-0030/0031)
if "$python_exe" - <<'PY'
from advanced_trading_agent.data_agent.envelope import DataEnvelope, ENVELOPE_VERSION
from advanced_trading_agent.data_agent.envelope_writer import write_with_envelope, proxy_filename
from advanced_trading_agent.data_agent.envelope_summary import compute_envelope_summary
from advanced_trading_agent.agents.outcome_resolver import resolve_pending_outcomes, _resolve_one_pending
import tempfile, json
from pathlib import Path

env = DataEnvelope.from_record({"x": 1}, method="get_daily", source="eastmoney",
                                source_endpoint="x", upstream_family="eastmoney_push2",
                                as_of_date="2026-08-10")
assert env.envelope_version == ENVELOPE_VERSION == "v1"
assert env.raw_hash != ""

import pathlib
p = pathlib.Path("foo_2026-08-10.json")
assert "proxy" in proxy_filename(p)
assert proxy_filename(pathlib.Path("foo_2026-08-10_proxy.json")) == "foo_2026-08-10_proxy.json"

with tempfile.TemporaryDirectory() as d:
    p = Path(d) / "test_2026-08-10.json"
    main, meta = write_with_envelope(path=p, records=[{"x": 1}], method="get_daily",
                                      source="eastmoney", source_endpoint="x",
                                      upstream_family="eastmoney_push2",
                                      as_of_date="2026-08-10", is_proxy=False)
    assert main.exists() and meta.exists()
    assert json.loads(meta.read_text())["envelope_version"] == "v1"

s = compute_envelope_summary()
assert "is_proxy_count" in s
assert "legacy_unknown_count" in s
print("envelope guards ok")
PY
then
  pass "Envelope summary guards: round-trip + proxy + summary"
else
  fail "Envelope summary guards failed"
fi

echo
echo -e "${GREEN}════════════════════════════════════════════${NC}"
echo -e "${GREEN}  smoke test passed ✓${NC}"
echo -e "${GREEN}════════════════════════════════════════════${NC}"
