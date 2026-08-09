# 钱盾·圆桌 e2e 烟测 (PowerShell)
# 配套：scripts/smoke.sh (跨平台 bash 版本) + docs/LAUNCH.md § 1.1
$ErrorActionPreference = 'Stop'

# ── 参数 ──
# v7: ATA_WEB_AUTH_TOKEN 已删除 (开源项目无 token)
$WebHost = if ($env:ATA_WEB_HOST) { $env:ATA_WEB_HOST } else { '127.0.0.1' }
$Port = if ($env:ATA_WEB_PORT) { $env:ATA_WEB_PORT } else { '8767' }
$BaseUrl = "http://${WebHost}:${Port}"

# ── 烟测运行目录：不要依赖用户 home 目录可写 ──
$SmokeDir = Join-Path (Get-Location) 'data\smoke'
New-Item -ItemType Directory -Force -Path $SmokeDir | Out-Null
if (-not $env:ATA_MEMORY_PATH) {
    $env:ATA_MEMORY_PATH = Join-Path $SmokeDir 'memory.jsonl'
}
if (-not $env:ATA_DATA_CACHE_DIR) {
    $env:ATA_DATA_CACHE_DIR = Join-Path $SmokeDir 'cache'
}
if (-not $env:ATA_RESULTS_DIR) {
    $env:ATA_RESULTS_DIR = Join-Path $SmokeDir 'results'
}

# ── 探测 venv python 路径（Windows 优先）──
if (Test-Path -LiteralPath '.venv\Scripts\python.exe') {
    $PythonExe = (Resolve-Path '.venv\Scripts\python.exe').Path
} else {
    $PythonExe = (Get-Command python -ErrorAction Stop).Source
}

# ── 端口预清：如果上一轮 smoke / web 进程没干净退出，释放 $Port ──
$PortInUse = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($PortInUse) {
    $StalePids = $PortInUse | Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($StalePid in $StalePids) {
        Write-Host "→ Port $Port busy (PID $StalePid); terminating stale process" -ForegroundColor DarkYellow
        try { Stop-Process -Id $StalePid -Force -ErrorAction Stop }
        catch { Write-Host "  ! failed to kill PID ${StalePid}: $_" -ForegroundColor Red }
    }
    # 给 OS 一点时间回收 socket
    Start-Sleep -Milliseconds 500
}

# PowerShell 5 / Windows can inherit both Path and PATH from parent tools.
# Start-Process builds a case-insensitive environment dictionary and fails
# before launching. Normalize to a single Path key in this process first.
$PathValue = [System.Environment]::GetEnvironmentVariable('Path', 'Process')
if (-not $PathValue) {
    $PathValue = [System.Environment]::GetEnvironmentVariable('PATH', 'Process')
}
if ($PathValue) {
    [System.Environment]::SetEnvironmentVariable('PATH', $null, 'Process')
    [System.Environment]::SetEnvironmentVariable('Path', $PathValue, 'Process')
}

# ── Preflight: 启动 web 前先验 LLM / 数据 / auth 配 (provider-key 错配是高频坑) ──
Write-Host "→ Preflight check" -ForegroundColor Yellow
$PreflightArgs = @('scripts/preflight_check.py', '--no-color')
if ($env:SMOKE_STRICT -eq '1') { $PreflightArgs += '--strict' }
$PreflightProc = Start-Process -FilePath $PythonExe -ArgumentList $PreflightArgs -NoNewWindow -PassThru -Wait
$PreflightExit = $PreflightProc.ExitCode
if ($PreflightExit -eq 1) {
    Write-Host "✗ preflight 有 ERROR, 烟测直接退出 (修 .env 后再跑)" -ForegroundColor Red
    exit 1
} elseif ($PreflightExit -eq 2) {
    Write-Host "✗ preflight --strict 下有 WARN, 烟测退出 (SMOKE_STRICT=0 可放宽)" -ForegroundColor Red
    exit 2
} else {
    Write-Host "✓ preflight 通过" -ForegroundColor Green
}

Write-Host "→ Starting web console at $BaseUrl (python=$PythonExe)" -ForegroundColor Yellow
$Proc = Start-Process -FilePath $PythonExe `
    -ArgumentList @('-m', 'advanced_trading_agent.web.console', '--host', $WebHost, '--port', $Port) `
    -PassThru -NoNewWindow

try {
    Start-Sleep -Seconds 5

    $rootPath = '/'
    $tests = @(
        @{ Name = '/healthz'; Path = '/healthz'; Auth = $false; ExpectStatus = 200 },
        @{ Name = '/readyz'; Path = '/readyz'; Auth = $false; Expect = '"ok"\s*:\s*true' },
        @{ Name = '/api/v1/system/metrics'; Path = '/api/v1/system/metrics'; Auth = $false; Expect = 'process_start_time_seconds' },
        @{ Name = '/api/v1/system/status'; Path = '/api/v1/system/status'; Auth = $false; ExpectStatus = 200 },
        @{ Name = '/'; Path = $rootPath; Auth = $false; Expect = '钱盾' }
    )

    $pass = 0
    $fail = 0
    foreach ($t in $tests) {
        Write-Host "→ Test: $($t.Name)" -ForegroundColor Yellow
        $headers = @{}
        try {
            $resp = Invoke-WebRequest -Uri "$BaseUrl$($t.Path)" -Headers $headers -UseBasicParsing -TimeoutSec 30
            $body = $resp.Content
            if ($t.ExpectStatus -and [int]$resp.StatusCode -eq [int]$t.ExpectStatus) {
                Write-Host "  ✓ $($t.Name) ok" -ForegroundColor Green
                $pass++
            } elseif ($t.Expect -and $body -match $t.Expect) {
                Write-Host "  ✓ $($t.Name) ok" -ForegroundColor Green
                $pass++
            } else {
                $expected = if ($t.ExpectStatus) { "status $($t.ExpectStatus)" } else { $t.Expect }
                Write-Host "  ✗ $($t.Name) mismatch (expected: $expected)" -ForegroundColor Red
                $fail++
            }
        } catch {
            $status = $_.Exception.Response.StatusCode.value__
            if ($t.Expect -match "$status" -and -not $t.Auth) {
                Write-Host "  ✓ $($t.Name) ok (status $status)" -ForegroundColor Green
                $pass++
            } else {
                Write-Host "  ✗ $($t.Name) failed: $_" -ForegroundColor Red
                $fail++
            }
        }
    }

    Write-Host "→ Test: GraphFlow roundtable contract" -ForegroundColor Yellow
    $ScenarioScript = @'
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
'@
    $ScenarioScript | & $PythonExe -
    if ($LASTEXITCODE -eq 0) {
        Write-Host "  ✓ GraphFlow contract: five seats + structured termination" -ForegroundColor Green
        $pass++
    } else {
        Write-Host "  ✗ GraphFlow roundtable contract failed" -ForegroundColor Red
        $fail++
    }

    # Sprint 0 T8: envelope summary guard (ADR-0030/0031)
    Write-Host "→ Test: envelope summary guards" -ForegroundColor Yellow
    $EnvScript = @'
from advanced_trading_agent.data_agent.envelope import DataEnvelope, ENVELOPE_VERSION
from advanced_trading_agent.data_agent.envelope_writer import write_with_envelope, proxy_filename
from advanced_trading_agent.data_agent.envelope_summary import compute_envelope_summary
from advanced_trading_agent.agents.outcome_resolver import resolve_pending_outcomes, _resolve_one_pending
import tempfile, json
from pathlib import Path

# Envelope round-trip
env = DataEnvelope.from_record({"x": 1}, method="get_daily", source="eastmoney",
                                source_endpoint="x", upstream_family="eastmoney_push2",
                                as_of_date="2026-08-10")
assert env.envelope_version == ENVELOPE_VERSION == "v1"
assert env.raw_hash != ""

# proxy_filename idempotence
import pathlib
p = pathlib.Path("foo_2026-08-10.json")
assert "proxy" in proxy_filename(p)
assert proxy_filename(pathlib.Path("foo_2026-08-10_proxy.json")) == "foo_2026-08-10_proxy.json"

# write_with_envelope writes sidecar
with tempfile.TemporaryDirectory() as d:
    p = Path(d) / "test_2026-08-10.json"
    main, meta = write_with_envelope(path=p, records=[{"x": 1}], method="get_daily",
                                      source="eastmoney", source_endpoint="x",
                                      upstream_family="eastmoney_push2",
                                      as_of_date="2026-08-10", is_proxy=False)
    assert main.exists() and meta.exists()
    assert json.loads(meta.read_text())["envelope_version"] == "v1"

# envelope_summary runs without crash
s = compute_envelope_summary()
assert "is_proxy_count" in s
assert "legacy_unknown_count" in s
print("envelope guards ok")
'@
    $EnvScript | & $PythonExe -
    if ($LASTEXITCODE -eq 0) {
        Write-Host "  ✓ Envelope summary guards: round-trip + proxy + summary" -ForegroundColor Green
        $pass++
    } else {
        Write-Host "  ✗ Envelope summary guards failed" -ForegroundColor Red
        $fail++
    }

    if ($fail -eq 0) {
        Write-Host "`n════════════════════════════════════════════" -ForegroundColor Green
        Write-Host "  smoke test passed ✓ ($pass/$pass)" -ForegroundColor Green
        Write-Host "════════════════════════════════════════════" -ForegroundColor Green
    } else {
        throw "$fail tests failed"
    }
} finally {
    if ($Proc -and -not $Proc.HasExited) {
        Stop-Process -Id $Proc.Id -Force
    }
}
