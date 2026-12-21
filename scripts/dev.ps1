# Runs backend and frontend together. Ctrl+C stops both.
#   scripts\dev.ps1          this computer only
#   scripts\dev.ps1 -Lan     also reachable from phones on the same Wi-Fi
#   scripts\dev.ps1 -Reload  restart the backend when its code changes
param([switch]$Lan, [switch]$Reload)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')

if (-not (Test-Path $VenvPython) -or -not (Test-Path (Join-Path $FrontendDir 'node_modules'))) {
    throw 'Run scripts\setup.ps1 first.'
}

$backendPort = Get-Setting 'BACKEND_PORT' '8000'
$frontendPort = Get-Setting 'FRONTEND_PORT' '3000'
$bindHost = Get-Setting 'HOST' '127.0.0.1'
if ($Lan) { $bindHost = '0.0.0.0' }

foreach ($port in $backendPort, $frontendPort) {
    $listener = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
    if ($listener) { throw "Port $port is already in use by process $($listener[0].OwningProcess). Stop it or change the port in .env." }
}

Push-Location $BackendDir
try { Invoke-Checked 'Apply database migrations' { & $VenvPython -m alembic upgrade head } } finally { Pop-Location }

# The backend always stays on loopback; only the frontend is ever exposed to the network.
$backendArgs = @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', $backendPort)
if ($Reload) { $backendArgs += @('--reload', '--reload-dir', 'app') }
$processes = @()
$previousHost = $env:HOST
try {
    $processes += Start-Process $VenvPython -ArgumentList $backendArgs -WorkingDirectory $BackendDir -NoNewWindow -PassThru
    $env:HOST = $bindHost
    $processes += Start-Process 'node' -ArgumentList 'node_modules/vite/bin/vite.js' -WorkingDirectory $FrontendDir -NoNewWindow -PassThru

    Write-Host "`nDocuMatch AI: http://localhost:$frontendPort" -ForegroundColor Green
    if ($bindHost -eq '0.0.0.0') {
        # Only adapters with a gateway lead to a real network; this skips virtual ones.
        $configs = Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' }
        foreach ($config in $configs) {
            Write-Host "From a phone on '$($config.NetProfile.Name)': http://$($config.IPv4Address[0].IPAddress):$frontendPort" -ForegroundColor Green
            if ($config.NetProfile.NetworkCategory -eq 'Public') {
                Write-Warning 'This network is marked Public, so the firewall rule for private networks will not apply. See docs\phone-access.md.'
            }
        }
        Write-Warning 'Traffic is unencrypted. Use this only on a network you trust.'
    }
    Write-Host "Press Ctrl+C to stop.`n"

    while (-not ($processes | Where-Object { $_.HasExited })) { Start-Sleep -Milliseconds 500 }
    Write-Warning 'One of the two servers stopped; shutting down the other. See the output above.'
} finally {
    $env:HOST = $previousHost
    foreach ($process in $processes) {
        if (-not $process.HasExited) { & taskkill.exe /PID $process.Id /T /F | Out-Null }
    }
}
