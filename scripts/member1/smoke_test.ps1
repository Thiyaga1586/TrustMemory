# End-to-end smoke test against a live local uvicorn process.
# Starts the backend on a temporary port using the default FAKE configuration,
# exercises every endpoint (agents, tasks, all 3 modes, error envelopes) and stops
# the server again. Does not need any provider credentials or the internet.
[CmdletBinding()]
param(
    [int]$Port = 8010,
    [int]$StartupTimeoutSeconds = 30
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $RepoRoot

$venvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) { throw ".venv not found. Run .\scripts\member1\setup.ps1 first." }

$fixtures = Join-Path $RepoRoot "backend\app\contracts\fixtures\valid"
$base = "http://127.0.0.1:$Port"
$stdoutLog = Join-Path $env:TEMP "trustmemory_member1_smoke_$Port.out.log"
$stderrLog = Join-Path $env:TEMP "trustmemory_member1_smoke_$Port.err.log"
$failures = New-Object System.Collections.Generic.List[string]

function Assert-True([bool]$Condition, [string]$Message) {
    if ($Condition) {
        Write-Host "  [PASS] $Message"
    } else {
        Write-Host "  [FAIL] $Message"
        $failures.Add($Message)
    }
}

function Read-Fixture([string]$Name) {
    return (Get-Content (Join-Path $fixtures $Name) -Raw | ConvertFrom-Json)
}

function Send-Json([string]$Method, [string]$Path, $Body = $null) {
    $uri = "$base$Path"
    $params = @{
        Method          = $Method
        Uri             = $uri
        UseBasicParsing = $true
        TimeoutSec      = 20
    }
    if ($null -ne $Body) {
        $params["ContentType"] = "application/json"
        $params["Body"] = ($Body | ConvertTo-Json -Depth 30 -Compress)
    }
    try {
        $response = Invoke-WebRequest @params
        return [pscustomobject]@{
            Status  = [int]$response.StatusCode
            Headers = $response.Headers
            Body    = ($response.Content | ConvertFrom-Json)
            Raw     = $response.Content
        }
    } catch {
        $webResponse = $_.Exception.Response
        if ($null -eq $webResponse) { throw }
        if ($webResponse.GetType().FullName -eq "System.Net.Http.HttpResponseMessage") {
            # PowerShell 7+ HttpClient response
            $raw = $webResponse.Content.ReadAsStringAsync().GetAwaiter().GetResult()
            $headers = @{}
            foreach ($h in $webResponse.Headers) { $headers[$h.Key] = ($h.Value -join ",") }
            return [pscustomobject]@{
                Status  = [int]$webResponse.StatusCode
                Headers = $headers
                Body    = ($raw | ConvertFrom-Json)
                Raw     = $raw
            }
        }
        $raw = $_.ErrorDetails.Message
        if (-not $raw) {
            $stream = $webResponse.GetResponseStream()
            if ($stream.CanSeek) { $stream.Position = 0 }
            $reader = New-Object System.IO.StreamReader($stream)
            try { $raw = $reader.ReadToEnd() } finally { $reader.Dispose() }
        }
        $headers = @{}
        foreach ($key in $webResponse.Headers.AllKeys) { $headers[$key] = $webResponse.Headers[$key] }
        return [pscustomobject]@{
            Status  = [int]$webResponse.StatusCode
            Headers = $headers
            Body    = ($raw | ConvertFrom-Json)
            Raw     = $raw
        }
    }
}

$previousPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = $RepoRoot
# Force a clean default configuration so a developer's .env cannot change the smoke run.
$saved = @{}
foreach ($name in @("APP_ENV", "DEPENDENCY_MODE", "LLM_PROVIDER", "ALLOW_SIMULATED_DEPENDENCIES", "AGENT_FAKE_PROVIDER")) {
    $saved[$name] = [Environment]::GetEnvironmentVariable($name, "Process")
    [Environment]::SetEnvironmentVariable($name, $null, "Process")
}

$server = $null
try {
    Write-Host "Starting uvicorn on $base ..."
    $server = Start-Process -FilePath $venvPython `
        -ArgumentList @("-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", "$Port", "--log-level", "warning") `
        -WorkingDirectory $RepoRoot -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $stdoutLog -RedirectStandardError $stderrLog

    $healthy = $false
    for ($i = 0; $i -lt $StartupTimeoutSeconds; $i++) {
        Start-Sleep -Seconds 1
        if ($server.HasExited) { break }
        try {
            $probe = Send-Json "GET" "/health"
            if ($probe.Status -eq 200) { $healthy = $true; break }
        } catch { }
    }
    if (-not $healthy) {
        $errText = if (Test-Path $stderrLog) { Get-Content $stderrLog -Raw } else { "" }
        throw "Backend did not become healthy within $StartupTimeoutSeconds seconds.`n$errText"
    }

    Write-Host "`nDiagnostics"
    $health = Send-Json "GET" "/health"
    Assert-True ($health.Status -eq 200) "GET /health -> 200"
    Assert-True ($health.Body.provider_mode -eq "FAKE" -and $health.Body.simulated_dependencies -eq $true) "health reports FAKE provider and simulated dependencies"
    Assert-True ($health.Body.status -eq "ok") "health status ok"
    $deps = Send-Json "GET" "/api/v1/dependencies"
    Assert-True ($deps.Status -eq 200 -and $deps.Body.dependencies.Count -eq 4) "GET /api/v1/dependencies -> 4 adapters"
    Assert-True ((@($deps.Body.dependencies | ForEach-Object { $_.implementation }) -join ",") -eq "FakeProvider,FakeMemoryAdapter,FakeVerifierClient,FakeActionExecutor") "dependency implementation names"
    Assert-True ($deps.Body.simulated -eq $true) "dependencies endpoint reports simulated=true"
    Assert-True ($deps.Body.settings.llm_api_key_configured -eq $false) "no API key is configured or exposed"

    Write-Host "`nAgents"
    $agents = Send-Json "GET" "/api/v1/agents"
    Assert-True ($agents.Status -eq 200 -and $agents.Body.count -eq 3) "GET /api/v1/agents -> 3 agents"
    $gamma = Send-Json "GET" "/api/v1/agents/agent_gamma"
    Assert-True ($gamma.Status -eq 200 -and $gamma.Body.permitted_action_ids.Count -eq 0 -and $gamma.Body.maximum_tool_steps -eq 0) "Gamma is review-only with zero actions/steps"
    $missing = Send-Json "GET" "/api/v1/agents/agent_missing"
    Assert-True ($missing.Status -eq 404 -and $missing.Body.error.code -eq "AGENT_NOT_FOUND") "unknown agent -> 404 AGENT_NOT_FOUND"
    Assert-True ($missing.Headers["X-Correlation-ID"] -eq $missing.Body.correlation_id) "error envelope carries matching X-Correlation-ID"

    Write-Host "`nMode 1 - verify lesson"
    $m1 = Send-Json "POST" "/api/v1/modes/verify-lesson" (Read-Fixture "mode1_request.json")
    Assert-True ($m1.Status -eq 200 -and $m1.Body.status -eq "COMPLETED" -and $m1.Body.lifecycle_status -eq "VERIFIED") "Mode 1 fixture -> COMPLETED / VERIFIED"
    Assert-True ($m1.Body.simulated -eq $true -and $m1.Body.verification_applied -eq $true) "Mode 1 is labelled simulated and verification_applied"
    Assert-True ($m1.Body.candidate.authority -eq "MEMBER_2_MEMORY_SERVICE") "lifecycle authority is collective memory, not the agent"
    $m1Bad = Read-Fixture "mode1_request.json"
    $m1Bad.lesson_draft.action.fixture_id = "fixture_wrong_001"
    $m1Bad.idempotency_key = "idem_smoke_mode1_rejected_001"
    $m1Bad.request_id = "req_smoke_mode1_rejected_001"
    $m1BadResult = Send-Json "POST" "/api/v1/modes/verify-lesson" $m1Bad
    Assert-True ($m1BadResult.Status -eq 200 -and $m1BadResult.Body.status -eq "FAILED" -and $m1BadResult.Body.failure.code -eq "ACTION_REJECTED") "Mode 1 wrong fixture -> HTTP 200 FAILED / ACTION_REJECTED"

    Write-Host "`nMode 2 - solve and verify"
    $m2 = Send-Json "POST" "/api/v1/modes/solve-and-verify" (Read-Fixture "mode2_request.json")
    Assert-True ($m2.Status -eq 200 -and $m2.Body.status -eq "COMPLETED" -and $m2.Body.lifecycle_status -eq "VERIFIED") "Mode 2 fixture -> COMPLETED / VERIFIED"
    Assert-True ($m2.Body.agent_run.status -eq "COMPLETED" -and $m2.Body.experience.visibility -eq "PRIVATE") "Mode 2 run completed and experience is PRIVATE"
    Assert-True ($m2.Body.candidate.lifecycle_status -eq "VERIFIED" -and $m2.Body.verification_applied -eq $true) "candidate lifecycle was applied from the verifier report"
    $m2Gamma = Read-Fixture "mode2_request.json"
    $m2Gamma.agent_id = "agent_gamma"
    $m2Gamma.request_id = "req_smoke_gamma_001"
    $gammaRun = Send-Json "POST" "/api/v1/modes/solve-and-verify" $m2Gamma
    Assert-True ($gammaRun.Status -eq 403 -and $gammaRun.Body.error.code -eq "ACTION_NOT_PERMITTED") "Gamma in Mode 2 -> 403 ACTION_NOT_PERMITTED"

    Write-Host "`nMode 3 - runbook verify"
    $m3 = Send-Json "POST" "/api/v1/modes/runbook-verify" (Read-Fixture "mode3_request.json")
    Assert-True ($m3.Status -eq 200 -and $m3.Body.status -eq "COMPLETED" -and $m3.Body.lifecycle_status -eq "VERIFIED") "Mode 3 fixture -> COMPLETED / VERIFIED"
    Assert-True ($m3.Body.gamma_review -ne $null -and $m3.Body.agent_run.tool_results.Count -eq 0) "Gamma review present with zero tool actions"
    Assert-True ($m3.Body.runbook_comparisons.Count -gt 0) "runbook comparisons are returned as evidence"
    $m3Bad = Read-Fixture "mode3_request.json"
    $m3Bad.runbook.source = "USER_UPLOAD"
    $m3Bad.request_id = "req_smoke_mode3_bad_001"
    $badRunbook = Send-Json "POST" "/api/v1/modes/runbook-verify" $m3Bad
    Assert-True ($badRunbook.Status -eq 422 -and $badRunbook.Body.error.code -eq "VALIDATION_ERROR") "non-curated runbook source -> 422 VALIDATION_ERROR"

    Write-Host "`nTasks"
    $run = Send-Json "POST" "/api/v1/tasks/run" (Read-Fixture "run_request.json")
    Assert-True ($run.Status -eq 200 -and $run.Body.status -eq "COMPLETED" -and $run.Body.verification_status -eq "VERIFIED") "POST /api/v1/tasks/run -> COMPLETED / VERIFIED"
    $runId = $run.Body.run_id
    $fetched = Send-Json "GET" "/api/v1/tasks/$runId"
    Assert-True ($fetched.Status -eq 200 -and $fetched.Body.run_id -eq $runId) "GET /api/v1/tasks/{run_id} returns the stored run"
    $noRun = Send-Json "GET" "/api/v1/tasks/run_missing_smoke"
    Assert-True ($noRun.Status -eq 404 -and $noRun.Body.error.code -eq "RUN_NOT_FOUND") "unknown run -> 404 RUN_NOT_FOUND"
    $null = Send-Json "POST" "/api/v1/agents/agent_beta/disable" @{}
    $disabledRun = Send-Json "POST" "/api/v1/tasks/run" (Read-Fixture "run_request.json")
    Assert-True ($disabledRun.Status -eq 403 -and $disabledRun.Body.error.code -eq "AGENT_DISABLED") "disabled agent -> 403 AGENT_DISABLED"
    $null = Send-Json "POST" "/api/v1/agents/agent_beta/enable" @{}
    $reEnabled = Send-Json "POST" "/api/v1/tasks/run" (Read-Fixture "run_request.json")
    Assert-True ($reEnabled.Status -eq 200 -and $reEnabled.Body.status -eq "COMPLETED") "re-enabled agent runs again"

    Write-Host "`nError envelopes"
    $unknown = Send-Json "GET" "/api/v1/nope"
    Assert-True ($unknown.Status -eq 404 -and $unknown.Body.error.code -eq "INVALID_REQUEST") "unknown route -> 404 INVALID_REQUEST"
    $wrongMethod = Send-Json "POST" "/health" @{}
    Assert-True ($wrongMethod.Status -eq 405 -and $wrongMethod.Body.error.code -eq "INVALID_REQUEST") "wrong method -> 405 INVALID_REQUEST"
    $invalid = Send-Json "POST" "/api/v1/tasks/run" @{ agent_id = "agent_beta" }
    Assert-True ($invalid.Status -eq 422 -and $invalid.Body.error.code -eq "VALIDATION_ERROR") "missing fields -> 422 VALIDATION_ERROR"
} finally {
    if ($null -ne $server -and -not $server.HasExited) {
        Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 300
    }
    foreach ($name in $saved.Keys) {
        [Environment]::SetEnvironmentVariable($name, $saved[$name], "Process")
    }
    $env:PYTHONPATH = $previousPythonPath
}

Write-Host ""
if ($failures.Count -gt 0) {
    Write-Host "SMOKE TEST FAILED: $($failures.Count) assertion(s) failed:" -ForegroundColor Red
    $failures | ForEach-Object { Write-Host "  - $_" }
    if (Test-Path $stderrLog) {
        Write-Host "--- backend stderr (tail) ---"
        Get-Content $stderrLog -Tail 30
    }
    exit 1
}

Write-Host "SMOKE TEST PASSED against $base (FAKE provider + FAKE Member 2/3 adapters)." -ForegroundColor Green
exit 0
