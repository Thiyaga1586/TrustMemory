# Member 1 local development setup (Windows PowerShell).
# Creates the Python virtual environment, installs backend dev dependencies and
# installs the frontend npm dependencies. Safe to re-run.
[CmdletBinding()]
param(
    [switch]$SkipFrontend
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $RepoRoot
Write-Host "TrustMemory repo: $RepoRoot"

$venvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "Creating .venv ..."
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        & py -3.13 -m venv .venv
    } else {
        & python -m venv .venv
    }
    if ($LASTEXITCODE -ne 0) { throw "Failed to create virtual environment." }
} else {
    Write-Host "Reusing existing .venv"
}

& $venvPython -m pip install --upgrade pip --quiet
& $venvPython -m pip install -e ".[dev]"
if ($LASTEXITCODE -ne 0) { throw "Backend dependency installation failed." }

if (-not $SkipFrontend) {
    $npm = Get-Command npm -ErrorAction SilentlyContinue
    if (-not $npm) {
        Write-Warning "npm was not found on PATH; skipping frontend install."
    } else {
        Push-Location (Join-Path $RepoRoot "frontend")
        try {
            & npm install --no-audit --no-fund
            if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed." }
        } finally {
            Pop-Location
        }
    }
}

Write-Host ""
Write-Host "Setup complete. Next:"
Write-Host "  .\scripts\member1\run_tests.ps1"
Write-Host "  .\scripts\member1\run_backend.ps1"
Write-Host "  .\scripts\member1\run_frontend.ps1"
