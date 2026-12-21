# Runs the same checks as CI. Add -E2E for the browser tests.
param([switch]$E2E)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')

Push-Location $BackendDir
try {
    Invoke-Checked 'Backend lint' { & $VenvPython -m ruff check . ../tests/backend ../scripts }
    Invoke-Checked 'Backend format' { & $VenvPython -m ruff format --check . ../tests/backend ../scripts }
    Invoke-Checked 'Backend types' { & $VenvPython -m mypy }
    Invoke-Checked 'Backend tests' { & $VenvPython -m pytest --cov=app --cov-fail-under=80 -q }
} finally { Pop-Location }

Push-Location $FrontendDir
try {
    foreach ($task in 'lint', 'format:check', 'typecheck', 'test', 'build') {
        Invoke-Checked "Frontend $task" { & npm.cmd run $task }
    }
} finally { Pop-Location }

if ($E2E) {
    Push-Location (Join-Path $RepoRoot 'tests\e2e')
    try {
        if (-not (Test-Path 'node_modules')) {
            Invoke-Checked 'Install E2E tools' { & npm.cmd ci --no-audit --no-fund }
        }
        Invoke-Checked 'Install browser' { & node node_modules/@playwright/test/cli.js install chromium }
        Invoke-Checked 'E2E tests' { & npm.cmd test }
    } finally { Pop-Location }
}
Write-Host "`nAll checks passed." -ForegroundColor Green
