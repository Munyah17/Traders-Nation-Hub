# Registers logon scheduled tasks so the frp tunnel, the backend, and the
# watchdog start automatically; also stops Windows from sleeping the laptop.
# Run once, preferably from an elevated PowerShell (power settings need admin):
#   powershell -File tools\remote\install_autostart.ps1
$exe = "$PSScriptRoot\frpc.exe"
$cfg = "$PSScriptRoot\frpc.toml"
$action = New-ScheduledTaskAction -Execute $exe -Argument "-c `"$cfg`""
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName 'MoneyMoreTunnel' -Action $action -Trigger $trigger -Settings $settings -Force | Select-Object TaskName, State

# Backend: serves the dashboard + API that the tunnel exposes. The script loads
# MONEYMORE_API_TOKEN from backend/data/tunnel_api_token.txt itself.
$backendScript = "$PSScriptRoot\start_backend.ps1"
$backendAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$backendScript`""
Register-ScheduledTask -TaskName 'MoneyMoreBackend' -Action $backendAction -Trigger $trigger -Settings $settings -Force | Select-Object TaskName, State

# Watchdog: every 5 minutes restarts the terminal, backend, or tunnel if any
# of them died — covers crashes mid-session, not just reboots.
$watchdogScript = "$PSScriptRoot\watchdog.ps1"
$watchdogAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$watchdogScript`""
$watchdogTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$watchdogSettings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -StartWhenAvailable
Register-ScheduledTask -TaskName 'MoneyMoreWatchdog' -Action $watchdogAction -Trigger $watchdogTrigger -Settings $watchdogSettings -Force | Select-Object TaskName, State

# Keep the laptop awake on AC power: no sleep, no hibernate, lid close does
# nothing. Display may still turn off — that does not affect trading.
# These calls need an elevated shell; failures are reported, not fatal.
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin) {
    powercfg /change standby-timeout-ac 0
    powercfg /change hibernate-timeout-ac 0
    powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0
    powercfg /setactive SCHEME_CURRENT
    powercfg /hibernate off
    Write-Host "Power settings applied: never sleeps on AC, lid close = do nothing."
} else {
    Write-Host "Not elevated - skipped power settings. Re-run as Administrator to disable sleep/hibernate/lid-close."
}
