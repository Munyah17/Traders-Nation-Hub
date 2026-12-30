# Start the frp tunnel client that exposes the local backend to the VPS.
# Usage: powershell -File tools\remote\start_tunnel.ps1
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
& "$PSScriptRoot\frpc.exe" -c "$PSScriptRoot\frpc.toml"
