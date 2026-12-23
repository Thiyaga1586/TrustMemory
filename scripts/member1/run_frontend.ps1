# Start the Member 1 React/Vite frontend (dev server on http://localhost:5173).
# /api and /health are proxied to the backend (VITE_API_TARGET or http://localhost:8000).
[CmdletBinding()]
param(
    [switch]$BuildOnly
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$frontend = Join-Path $RepoRoot "frontend"
Set-Location $frontend

if (-not (Test-Path (Join-Path $frontend "node_modules"))) {
    Write-Host "node_modules missing; running npm install ..."
    & npm install --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw "npm install failed." }
}

if ($BuildOnly) {
    & npm run build
    exit $LASTEXITCODE
}

Write-Host "Starting Vite dev server on http://localhost:5173 (backend expected on http://localhost:8000)"
& npm run dev
