# Registers logon scheduled tasks so the frp tunnel and the backend start automatically.
# Run once: powershell -File tools\remote\install_autostart.ps1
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
