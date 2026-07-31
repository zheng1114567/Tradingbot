# 钱盾·圆桌 e2e 烟测 (PowerShell)
# 配套：scripts/smoke.sh (跨平台 bash 版本) + docs/LAUNCH.md § 1.1
$ErrorActionPreference = 'Stop'

# ── 参数 ──
$AuthToken = if ($env:ATA_WEB_AUTH_TOKEN) { $env:ATA_WEB_AUTH_TOKEN } else { "smoke-token-$((Get-Date).Ticks)" }
$env:ATA_WEB_AUTH_TOKEN = $AuthToken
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
        @{ Name = '/api/v1/system/metrics'; Path = '/api/v1/system/metrics'; Auth = $true; Expect = 'process_start_time_seconds' },
        @{ Name = '/api/v1/system/status (no auth)'; Path = '/api/v1/system/status'; Auth = $false; Expect = '401|403' },
        @{ Name = '/'; Path = $rootPath; Auth = $false; Expect = '钱盾' }
    )

    $pass = 0
    $fail = 0
    foreach ($t in $tests) {
        Write-Host "→ Test: $($t.Name)" -ForegroundColor Yellow
        $headers = @{}
        if ($t.Auth) {
            $headers['Authorization'] = "Bearer $AuthToken"
            $headers['X-ATA-Web-Auth-Token'] = $AuthToken
        }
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

    Write-Host "→ Test: Round 2 decision scenarios" -ForegroundColor Yellow
    $ScenarioScript = @'
from advanced_trading_agent.roundtable.contradiction_detector import ContradictionDetector
from advanced_trading_agent.roundtable.vote_aggregator import aggregate_with_neutral_check


def stance(agent, pressure, confidence=1.0, **extra):
    row = {
        "agent": agent,
        "pressure": pressure,
        "confidence": confidence,
        "reasoning": f"{agent} {pressure}",
    }
    row.update(extra)
    return row


case1 = aggregate_with_neutral_check(
    [
        stance("hedger", "upgrade"),
        stance(
            "industry_quality",
            "neutral",
            0.0,
            data_status="insufficient",
            data_dimensions_degraded=["申万 mapping 缺失"],
        ),
    ],
    {},
)
assert case1["decision"] == "NEUTRAL"

case2 = aggregate_with_neutral_check(
    [
        stance("policy", "upgrade"),
        stance(
            "etf_microstructure",
            "neutral",
            0.0,
            data_status="insufficient",
            data_dimensions_degraded=["ETF 流动性 < 5000万"],
        ),
    ],
    {},
)
assert case2["decision"] == "NEUTRAL"

four_up = [
    stance("hedger", "upgrade"),
    stance("policy", "upgrade"),
    stance("unlock", "upgrade"),
    stance("risk", "upgrade"),
]
case3 = aggregate_with_neutral_check(four_up, {"pre_roundtable_evidence": {"data_status": "ok"}})
assert case3["decision"] == "RECOMMEND"

split = [
    stance("hedger", "upgrade", 0.8),
    stance("policy", "downgrade", 0.8),
    stance("unlock", "upgrade", 0.7),
    stance("risk", "downgrade", 0.7),
]
case4 = aggregate_with_neutral_check(split, {})
records = ContradictionDetector().detect(roundtable_stances=split)
assert case4["decision"] == "WATCH"
assert {record.id for record in records} & {
    "p1_hedger_policy_extreme",
    "p3_unlocks_risk_divergence",
}
'@
    $ScenarioScript | & $PythonExe -
    if ($LASTEXITCODE -eq 0) {
        Write-Host "  ✓ Round 2 scenarios: NEUTRAL/NEUTRAL/RECOMMEND/WATCH" -ForegroundColor Green
        $pass++
    } else {
        Write-Host "  ✗ Round 2 decision scenarios failed" -ForegroundColor Red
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
