# Registers a logon scheduled task so the frp tunnel starts automatically.
# Run once: powershell -File tools\remote\install_autostart.ps1
$exe = "$PSScriptRoot\frpc.exe"
$cfg = "$PSScriptRoot\frpc.toml"
$action = New-ScheduledTaskAction -Execute $exe -Argument "-c `"$cfg`""
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName 'MoneyMoreTunnel' -Action $action -Trigger $trigger -Settings $settings -Force | Select-Object TaskName, State
