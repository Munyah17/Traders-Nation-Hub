# MoneyMore watchdog: keeps the MT5 terminal, backend, and tunnel alive.
# install_autostart.ps1 schedules this every 5 minutes; safe to run manually.
$log = "$PSScriptRoot\watchdog.log"

function Log($msg) {
    Add-Content -Path $log -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $msg"
}

if ((Test-Path $log) -and (Get-Item $log).Length -gt 512KB) {
    Set-Content $log (Get-Content $log -Tail 200)
}

# MT5 terminal: the hands. The EA and trading die without it.
$mt5 = "C:\Program Files\MetaTrader 5\terminal64.exe"
if (-not (Get-Process terminal64 -ErrorAction SilentlyContinue)) {
    if (Test-Path $mt5) {
        Start-Process $mt5
        Log "terminal64 was not running; restarted"
    } else {
        Log "terminal64 not found at $mt5"
    }
}

# Backend: the brain. Serves the API/dashboard and runs the decision loop.
$backendUp = $false
try {
    $backendUp = [bool](Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction Stop)
} catch { $backendUp = $false }
if (-not $backendUp) {
    $root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    Start-Process powershell.exe -WorkingDirectory $root `
        -ArgumentList "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSScriptRoot\start_backend.ps1`""
    Log "backend was not listening on 8000; restarted"
}

# Tunnel: the front door for phone access.
if (-not (Get-Process frpc -ErrorAction SilentlyContinue)) {
    Start-Process "$PSScriptRoot\frpc.exe" -WorkingDirectory $PSScriptRoot `
        -ArgumentList "-c `"$PSScriptRoot\frpc.toml`""
    Log "frpc was not running; restarted"
}
