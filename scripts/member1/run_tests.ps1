# Run the Member 1 backend test suite. No live provider credentials are needed:
# every test uses the deterministic fake provider and fake Member 2/3 adapters.
# Extra arguments are forwarded to pytest, e.g.  .\run_tests.ps1 -PytestArgs "backend/tests/agents","-q"
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PytestArgs
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $RepoRoot
$env:PYTHONPATH = $RepoRoot

$venvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) { throw ".venv not found. Run .\scripts\member1\setup.ps1 first." }

$targets = @("backend/tests")
if ($PytestArgs -and $PytestArgs.Count -gt 0) {
    $targets = @($PytestArgs)
} else {
    $targets += "-q"
}

& $venvPython -m pytest @targets
exit $LASTEXITCODE
