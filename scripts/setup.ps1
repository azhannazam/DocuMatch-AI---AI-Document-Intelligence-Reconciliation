# Installs everything needed for native development. Safe to run again.
#   scripts\setup.ps1             everything, including PaddleOCR (about 1 GB)
#   scripts\setup.ps1 -SkipOcr    without PaddleOCR; scans are then read with Tesseract only
param([switch]$SkipOcr)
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
    $extras = if ($SkipOcr) { '.[dev]' } else { '.[dev,ocr]' }
    Invoke-Checked 'Install backend' { & $VenvPython -m pip install --disable-pip-version-check -q -e $extras }
    if (-not $SkipOcr) { Invoke-Checked 'Download OCR models' { & $VenvPython ..\scripts\download_models.py } }
    Invoke-Checked 'Apply database migrations' { & $VenvPython -m alembic upgrade head }
} finally { Pop-Location }

Push-Location $FrontendDir
try { Invoke-Checked 'Install frontend' { & npm.cmd ci --no-audit --no-fund } } finally { Pop-Location }

Write-Host "`nChecking this computer:"
& $VenvPython (Join-Path $PSScriptRoot 'check_env.py')
Write-Host "`nReady. Start the app with: powershell -ExecutionPolicy Bypass -File scripts\dev.ps1" -ForegroundColor Green
