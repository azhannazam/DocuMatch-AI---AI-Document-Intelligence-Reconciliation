# Installs everything needed for native development. Safe to run again.
#   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')

if (-not (Test-Path $VenvPython)) {
    $created = $false
    foreach ($version in '3.11', '3.12', '3.13') {
        & py "-$version" -c 'pass'
        if ($LASTEXITCODE -eq 0) {
            Invoke-Checked "Create virtual environment (Python $version)" { & py "-$version" -m venv (Join-Path $BackendDir '.venv') }
            $created = $true
            break
        }
    }
    if (-not $created) { throw 'Python 3.11 or newer is required: winget install Python.Python.3.11' }
}

$envFile = Join-Path $RepoRoot '.env'
if (-not (Test-Path $envFile)) { Copy-Item (Join-Path $RepoRoot '.env.example') $envFile }

Push-Location $BackendDir
try {
    Invoke-Checked 'Install backend' { & $VenvPython -m pip install --disable-pip-version-check -q -e '.[dev]' }
    Invoke-Checked 'Apply database migrations' { & $VenvPython -m alembic upgrade head }
} finally { Pop-Location }

Push-Location $FrontendDir
try { Invoke-Checked 'Install frontend' { & npm.cmd ci --no-audit --no-fund } } finally { Pop-Location }

Write-Host "`nReady. Start the app with: powershell -ExecutionPolicy Bypass -File scripts\dev.ps1" -ForegroundColor Green
