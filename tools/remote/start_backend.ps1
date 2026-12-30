# Start the local backend with the public-exposure API token loaded.
# Usage: powershell -File tools\remote\start_backend.ps1
$env:MONEYMORE_API_TOKEN = (Get-Content "$PSScriptRoot\..\..\backend\data\tunnel_api_token.txt" -Raw).Trim()
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
