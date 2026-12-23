<#
  Starts SuuLink Voucher Wifi and a Cloudflare quick tunnel so the mobile app (/m/) works from anywhere.

    powershell -ExecutionPolicy Bypass -File scripts\start-remote.ps1

  - Generates a random JWT secret once (data\secret.key) so tokens cannot be forged.
  - Starts uvicorn in its own window (live router driver, meshvoucher.db).
  - Runs cloudflared here and prints the public https://....trycloudflare.com address.
  The quick-tunnel address changes every time this script starts. For a permanent address,
  use a named tunnel on your own domain (see README "Mobile app & remote access").
  -ServerOnly: start just the server (with the secret key). Use this when a permanent named tunnel
  already runs as a Windows service.
#>
param([switch]$ServerOnly)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "Something is already listening on port 8000. Stop that server first (it may be running without the secret key)." -ForegroundColor Yellow
    exit 1
}
if (-not $ServerOnly -and -not (Get-Command cloudflared -ErrorAction SilentlyContinue)) {
    Write-Host "cloudflared not found. Install it with: winget install --id Cloudflare.cloudflared" -ForegroundColor Yellow
    exit 1
}

$keyFile = Join-Path $root 'data\secret.key'
if (-not (Test-Path $keyFile)) {
    New-Item -ItemType Directory -Force (Split-Path $keyFile) | Out-Null
    $bytes = New-Object byte[] 48
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    [Convert]::ToBase64String($bytes) | Out-File -Encoding ascii -NoNewline $keyFile
    Write-Host "Created $keyFile (keep it private; everyone must sign in again if it changes)."
}

$env:MV_SECRET_KEY = (Get-Content $keyFile -Raw).Trim()
$env:MV_ROUTER_DRIVER = 'live'
$env:MV_DATABASE_URL = 'sqlite:///./meshvoucher.db'
# cloudflared connects from this machine, so 127.0.0.1 (the default) is the only trusted proxy.

Start-Process -FilePath (Join-Path $root '.venv\Scripts\python.exe') -WorkingDirectory $root `
    -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000', '--reload'

Write-Host "Waiting for the server..."
for ($i = 0; $i -lt 40; $i++) {
    try { Invoke-WebRequest http://127.0.0.1:8000/health -UseBasicParsing -TimeoutSec 2 | Out-Null; break } catch { Start-Sleep -Milliseconds 500 }
}

if ($ServerOnly) {
    Write-Host "Server is running on http://127.0.0.1:8000 (its own window). The tunnel service publishes it." -ForegroundColor Cyan
    exit 0
}

Write-Host ""
Write-Host "Starting Cloudflare tunnel. Open the https://<random>.trycloudflare.com address it prints, plus /m/ on your phone." -ForegroundColor Cyan
Write-Host "Press Ctrl+C to close the tunnel (the server window keeps running)." -ForegroundColor Cyan
Write-Host ""
cloudflared tunnel --no-autoupdate --url http://127.0.0.1:8000
