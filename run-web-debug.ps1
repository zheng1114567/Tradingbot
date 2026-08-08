$ErrorActionPreference = 'Stop'
$env:PYTHONIOENCODING = "utf-8"
Set-Location "C:\Users\Administrator\Desktop\trading agent\advanced_trading_agent"
# 2>$null 避免 PowerShell 5.1 把 stderr mojibake 当 ERROR 杀掉 background 进程
$Port = if ($env:ATA_WEB_PORT) { $env:ATA_WEB_PORT } else { '8766' }
& ".\.venv\Scripts\python.exe" -u -m advanced_trading_agent.web.console --host 127.0.0.1 --port $Port 2>$null |
    Out-File -Encoding UTF8 web-server-now.out
