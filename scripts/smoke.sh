#!/usr/bin/env bash
set -euo pipefail

# ════════════════════════════════════════════════════════════
# 钱盾·圆桌 e2e 烟测
# 验证：1) web 起来  2) /healthz 通  3) /readyz 通  4) /api/v1/system/metrics 通
# 跨平台：Windows (Git Bash) + Linux + macOS
# 配套：docs/LAUNCH.md § 1.1, docs/research/launch-readiness-2026-07-31.md
# ════════════════════════════════════════════════════════════

# ── 参数 ──
HOST="${ATA_WEB_HOST:-127.0.0.1}"
PORT="${ATA_WEB_PORT:-8766}"
TOKEN="${ATA_WEB_AUTH_TOKEN:-}"
BASE_URL="http://${HOST}:${PORT}"
TIMEOUT="${SMOKE_TIMEOUT:-30}"
STARTUP_WAIT="${SMOKE_STARTUP_WAIT:-5}"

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

# ── 颜色 ──
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m'

pass() { echo -e "${GREEN}✓ $1${NC}"; }
fail() { echo -e "${RED}✗ $1${NC}"; exit 1; }
info() { echo -e "${YELLOW}→ $1${NC}"; }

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
export ATA_WEB_AUTH_TOKEN="${TOKEN:-smoke-token-$(date +%s)}"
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
if curl -sf --max-time "$TIMEOUT" "$BASE_URL/readyz" | grep -q '"ok": true'; then
  pass "/readyz ok"
else
  fail "/readyz not ready"
fi

# ── 4. /api/v1/system/metrics (auth) ──
info "Test: /api/v1/system/metrics"
if curl -sf --max-time "$TIMEOUT" -H "Authorization: Bearer $ATA_WEB_AUTH_TOKEN" \
    "$BASE_URL/api/v1/system/metrics" | grep -q "process_start_time_seconds"; then
  pass "/api/v1/system/metrics returns Prometheus format"
else
  fail "/api/v1/system/metrics format wrong"
fi

# ── 5. 鉴权拒绝 (无 token) ──
info "Test: auth required"
AUTH_STATUS="$(curl -s --max-time "$TIMEOUT" -o /dev/null -w '%{http_code}' \
    "$BASE_URL/api/v1/system/status" || true)"
if echo "$AUTH_STATUS" | grep -qE "401|403"; then
  pass "auth required (no token → $AUTH_STATUS)"
else
  fail "auth not enforced (got $AUTH_STATUS, expected 401/403)"
fi

# ── 6. / 主页 ──
info "Test: /"
if curl -sf --max-time "$TIMEOUT" "$BASE_URL/" | grep -q "钱盾"; then
  pass "/ returns HTML"
else
  fail "/ failed"
fi

# ── 7. OpenAPI (可选) ──
if curl -sf --max-time "$TIMEOUT" "$BASE_URL/openapi.json" > /dev/null 2>&1; then
  pass "/openapi.json available"
else
  info "/openapi.json not available (Layer 1-E 还没启 OpenAPI)"
fi

echo
echo -e "${GREEN}════════════════════════════════════════════${NC}"
echo -e "${GREEN}  smoke test passed ✓${NC}"
echo -e "${GREEN}════════════════════════════════════════════${NC}"
