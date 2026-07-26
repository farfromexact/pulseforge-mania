$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $projectRoot

function Assert-NativeSuccess {
    param(
        [Parameter(Mandatory = $true)][string]$Step,
        [Parameter(Mandatory = $true)][int]$ExitCode
    )
    if ($ExitCode -ne 0) {
        throw "$Step failed with exit code $ExitCode."
    }
}

$pythonExe = Join-Path $projectRoot ".venv\Scripts\python.exe"
$frontendIndex = Join-Path $projectRoot "frontend\dist\index.html"

if (-not (Test-Path -LiteralPath $pythonExe)) {
    & (Join-Path $projectRoot "setup.ps1")
}

if (-not (Test-Path -LiteralPath $frontendIndex)) {
    Write-Host "Building the frontend..."
    Push-Location (Join-Path $projectRoot "frontend")
    try {
        if (Test-Path -LiteralPath "package-lock.json") {
            npm ci
        } else {
            npm install
        }
        Assert-NativeSuccess "Installing frontend dependencies" $LASTEXITCODE
        npm run build
        Assert-NativeSuccess "Building the frontend" $LASTEXITCODE
    } finally {
        Pop-Location
    }
}

$appUrl = "http://127.0.0.1:8765"
Write-Host ""
Write-Host "PulseForge Mania is starting at $appUrl"
Write-Host "Keep this window open while using the app. Press Ctrl+C to stop."

$healthJob = Start-Job -ScriptBlock {
    param($url)
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        try {
            Invoke-WebRequest -UseBasicParsing -Uri "$url/api/health" -TimeoutSec 1 | Out-Null
            Start-Process $url
            return
        } catch {
            Start-Sleep -Milliseconds 250
        }
    }
} -ArgumentList $appUrl

$serverExitCode = 1
try {
    & $pythonExe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8765
    $serverExitCode = $LASTEXITCODE
} finally {
    Stop-Job -Job $healthJob -ErrorAction SilentlyContinue
    Remove-Job -Job $healthJob -Force -ErrorAction SilentlyContinue
}

exit $serverExitCode
