# One-command startup and safe desktop QA for Database Automation Pro.
# Usage (from the repo root):
#   powershell -ExecutionPolicy Bypass -File .\desktop_qa\Run-DesktopQa.ps1
# Does not print passwords. Does not stop processes it did not start.

param(
    [switch]$SkipGui,
    [switch]$SkipE2E
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = Join-Path $Root "venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    $Python = "python"
}
$PythonW = Join-Path $Root "venv\Scripts\pythonw.exe"

$Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$RunDir = Join-Path $Root "var\qa\$Stamp"
New-Item -ItemType Directory -Force -Path (Join-Path $RunDir "screenshots") | Out-Null
$env:QA_RUN_DIR = $RunDir
$env:PYTHONPATH = $Root

$StartedApi = $null
$StartedGui = $null

function Write-Runner([string]$Message) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-ddTHH:mm:ss"), $Message
    Add-Content -Path (Join-Path $RunDir "runner.log") -Value $line -Encoding utf8
    Write-Host $line
}

function Invoke-Qa([string]$ScriptName) {
    & $Python (Join-Path $Root "desktop_qa\python\$ScriptName")
    if ($LASTEXITCODE -ne 0) {
        Write-Runner "step $ScriptName exited $LASTEXITCODE"
    }
    return $LASTEXITCODE
}

Write-Runner "QA run $Stamp"
$raw = & $Python (Join-Path $Root "desktop_qa\python\start_services.py")
$jsonLine = @($raw | Where-Object { $_ -match '^\{' } | Select-Object -Last 1)
if (-not $jsonLine) {
    throw "Could not read service status from start_services.py"
}
$status = $jsonLine | ConvertFrom-Json
Write-Runner "API port $($status.api_port) running=$($status.api_running); GUI running=$($status.gui_running)"

if (-not $status.api_running) {
    $apiOut = Join-Path $RunDir "api.out.log"
    $apiErr = Join-Path $RunDir "api.err.log"
    $StartedApi = Start-Process -FilePath $Python -WorkingDirectory $Root -PassThru -WindowStyle Hidden `
        -ArgumentList @("-m", "uvicorn", "api.main:app", "--host", "127.0.0.1", "--port", "$($status.api_port)") `
        -RedirectStandardOutput $apiOut -RedirectStandardError $apiErr
    $healthy = $false
    foreach ($try in 1..30) {
        try {
            $health = Invoke-WebRequest -Uri "http://127.0.0.1:$($status.api_port)/health" -UseBasicParsing -TimeoutSec 2
            if ($health.StatusCode -eq 200) { $healthy = $true; break }
        } catch {
            Start-Sleep -Seconds 1
        }
    }
    if ($healthy) {
        Write-Runner "started API pid=$($StartedApi.Id)"
    } else {
        Write-Runner "API did not become healthy"
    }
} else {
    try {
        Invoke-WebRequest -Uri "http://127.0.0.1:$($status.api_port)/health" -UseBasicParsing -TimeoutSec 5 | Out-Null
        Write-Runner "reused API on port $($status.api_port)"
    } catch {
        Write-Runner "port $($status.api_port) is open but /health failed"
    }
}

if (-not $SkipGui -and -not $status.gui_running) {
    $launcher = $Python
    if (Test-Path $PythonW) { $launcher = $PythonW }
    $StartedGui = Start-Process -FilePath $launcher -WorkingDirectory $Root -PassThru -ArgumentList @("run_app.py")
    Write-Runner "started desktop pid=$($StartedGui.Id)"
    Start-Sleep -Seconds 3
} elseif ($status.gui_running) {
    Write-Runner "reused open Database Automation Pro window"
}

if (-not $SkipGui) {
    Invoke-Qa "gui_automation.py" | Out-Null
} else {
    Write-Runner "GUI step skipped by switch"
}

Invoke-Qa "health_check.py" | Out-Null

if (-not $SkipE2E) {
    Invoke-Qa "e2e_workflow.py" | Out-Null
} else {
    Write-Runner "E2E step skipped by switch"
}

$report = & $Python (Join-Path $Root "desktop_qa\python\write_report.py")
Write-Runner "report $report"
Write-Host ""
Write-Host "Finished. Processes that were already running were left running."
if ($StartedApi) { Write-Host "API started by this run: pid $($StartedApi.Id) port $($status.api_port)" }
if ($StartedGui) { Write-Host "Desktop started by this run: pid $($StartedGui.Id)" }
Write-Host "Report: $report"
