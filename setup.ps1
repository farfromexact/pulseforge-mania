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
if (-not (Test-Path -LiteralPath $pythonExe)) {
    Write-Host "Creating the local Python environment..."
    python -m venv (Join-Path $projectRoot ".venv")
    Assert-NativeSuccess "Creating the Python environment" $LASTEXITCODE
}

Write-Host "Installing Python dependencies..."
& $pythonExe -m pip install --upgrade pip
Assert-NativeSuccess "Upgrading pip" $LASTEXITCODE
& $pythonExe -m pip install -e ".[dev]"
Assert-NativeSuccess "Installing Python dependencies" $LASTEXITCODE

Write-Host "Installing frontend dependencies..."
Push-Location (Join-Path $projectRoot "frontend")
try {
    if (Test-Path -LiteralPath "package-lock.json") {
        npm ci
        Assert-NativeSuccess "Installing frontend dependencies" $LASTEXITCODE
    } else {
        npm install
        Assert-NativeSuccess "Installing frontend dependencies" $LASTEXITCODE
    }
    npm run build
    Assert-NativeSuccess "Building the frontend" $LASTEXITCODE
} finally {
    Pop-Location
}

$validatorProject = Join-Path $projectRoot "tools\osu-validator\PulseForge.OsuValidator.csproj"
$localDotnet = Join-Path $projectRoot ".tools\dotnet\dotnet.exe"
$validatorDotnet = $null
if (Test-Path -LiteralPath $localDotnet) {
    $validatorDotnet = $localDotnet
} else {
    $dotnetCommand = Get-Command dotnet -ErrorAction SilentlyContinue
    if ($dotnetCommand) {
        $validatorDotnet = $dotnetCommand.Source
    }
}

if ($validatorDotnet -and (Test-Path -LiteralPath $validatorProject)) {
    Write-Host "Building the pinned official osu! validator..."
    & $validatorDotnet build $validatorProject --configuration Release --nologo
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "The optional official validator did not build. Internal validation remains available."
    }
} else {
    Write-Warning "No .NET 8 SDK was found. Star rating will stay unavailable; chart generation and export still work."
}

Write-Host ""
Write-Host "Setup complete. Double-click start.bat to launch PulseForge Mania."
