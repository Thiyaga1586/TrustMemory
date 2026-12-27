# Start the Member 1 FastAPI backend with the project virtual environment.
# Loads KEY=VALUE pairs from <repo>\.env when present (existing process env wins).
[CmdletBinding()]
param(
    [int]$Port = 8000,
    [string]$HostAddress = "127.0.0.1",
    [switch]$Reload
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $RepoRoot

$dotenv = Join-Path $RepoRoot ".env"
if (Test-Path $dotenv) {
    Write-Host "Loading environment from $dotenv"
    foreach ($line in Get-Content $dotenv) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#")) { continue }
        $idx = $trimmed.IndexOf("=")
        if ($idx -lt 1) { continue }
        $name = $trimmed.Substring(0, $idx).Trim()
        $value = $trimmed.Substring($idx + 1).Trim().Trim('"').Trim("'")
        if (-not [Environment]::GetEnvironmentVariable($name, "Process")) {
            [Environment]::SetEnvironmentVariable($name, $value, "Process")
        }
    }
} else {
    Write-Host "No .env file found; using built-in defaults (FAKE provider, FAKE Member 2/3 adapters)."
}

$env:PYTHONPATH = $RepoRoot
$venvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) { throw ".venv not found. Run .\scripts\member1\setup.ps1 first." }

$providerLabel = if ($env:LLM_PROVIDER) { $env:LLM_PROVIDER } else { "default(fake)" }
$dependencyLabel = if ($env:DEPENDENCY_MODE) { $env:DEPENDENCY_MODE } else { "default(fake)" }
Write-Host "Provider: $providerLabel | Dependency mode: $dependencyLabel"
Write-Host "API docs: http://${HostAddress}:$Port/docs"

$uvicornArgs = @("-m", "uvicorn", "backend.app.main:app", "--host", $HostAddress, "--port", "$Port")
if ($Reload) { $uvicornArgs += "--reload" }
& $venvPython @uvicornArgs
